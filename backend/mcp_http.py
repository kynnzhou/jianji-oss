# -*- coding: utf-8 -*-
"""远程 MCP（2026-11-30）：把官方 SDK 的 Streamable HTTP 应用挂到简记主服务的 /mcp。

MCP 客户端（Claude / Cursor / Cherry Studio 等）直接连 http(s)://<简记地址>/mcp，
不必在用户机器上起本地子进程（那条老路是 backend/mcp_server.py）。两种接入共用
backend/mcp_tools.py 的同一份工具实现，本模块只管「HTTP 这一层」：

- 挂法：SDK 应用作为 Route("/mcp") 的 endpoint 直接登记，**不能**用 Mount——
  Starlette 的 Mount 对挂载点本身（不带尾斜杠）会回 307 补斜杠，而 POST 的 307
  多数客户端不跟随。带尾斜杠的地址同样登记，并在进入 SDK 前归一化。
- 鉴权：个人令牌（Authorization: Bearer jk8_… 或 X-Access-Token），与开放 API 走同一
  校验函数；不读 cookie——/mcp 只认令牌，不存在「带着登录会话就放行」。
  校验在读请求体之前完成（McpTokenGuard），未带令牌的大请求体一个字节都不读。
- 只读令牌（Round54）：tools/list 不列出写工具（ReadOnlyTokenFilter）；真调用写工具会在
  执行前被拒。「是不是只读」的判定用主服务的同一个函数，不在这一层另判一遍。
- 无状态 + JSON：每个请求独立处理、回一个 JSON，不挂 SSE 长连接——经过任何反向代理、
  HTTPS 终止、负载均衡都不会卡住流；非 POST 直接 405。
- 关闭 DNS 重绑定防护：那是 SDK 给「本机 127.0.0.1 直连」准备的 Host 白名单；
  简记是局域网 / NAS 自托管，请求的 Host 本来就是 NAS 的地址。
- 生命周期：SDK 的会话管理器只在 lifespan 里启动，且一个实例只能启动一次——
  所以每次 lifespan 启动都新建一份；lifespan 没执行时 /mcp 回 503（不让人对着 500 猜）。
"""
import asyncio
import contextlib
import json
import logging

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.routing import Route

MCP_PATH = "/mcp"
STATE_KEY = "jianji_user"  # 鉴权层写入 scope['state']，工具经 Context 读出
_log = logging.getLogger("jianji.mcp")


async def _respond(send, status: int, payload: dict, *, challenge: bool = False, post_only: bool = False):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = [(b"content-type", b"application/json; charset=utf-8"),
               (b"content-length", str(len(body)).encode())]
    if challenge:
        headers.append((b"www-authenticate", b'Bearer realm="jianji"'))
    if post_only:
        headers.append((b"allow", b"POST"))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class McpTokenGuard:
    """纯 ASGI 鉴权层。用纯 ASGI 而不是 FastAPI 依赖：SDK 应用不是 APIRoute，进不了依赖系统；
    也正因如此可以做到「先验令牌、再放行读请求体」。"""

    def __init__(self, app, token_from_headers, user_from_token, is_ready):
        self.app = app
        self.token_from_headers = token_from_headers
        self.user_from_token = user_from_token
        self.is_ready = is_ready

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        try:
            token = self.token_from_headers(Headers(scope=scope))
            user = await run_in_threadpool(self.user_from_token, token)  # 查库放线程池，不卡事件循环
        except HTTPException as e:
            return await _respond(send, e.status_code, {"ok": False, "detail": str(e.detail)},
                                  challenge=e.status_code == 401)
        scope.setdefault("state", {})[STATE_KEY] = user
        if scope["method"] != "POST":
            # 无状态模式下没有服务端主动消息；SDK 对 GET 会挂一条 SSE 长连接，这里直接按规范回 405
            return await _respond(send, 405, {"ok": False, "detail": "MCP 端点只接受 POST"}, post_only=True)
        if not self.is_ready():
            _log.error("MCP 会话管理器未启动：应用的启动流程（lifespan）没有执行，/mcp 暂不可用")
            return await _respond(send, 503, {"ok": False, "detail": "MCP 服务未就绪：应用启动流程未执行"})
        if scope["path"] != MCP_PATH:
            scope = dict(scope, path=MCP_PATH)
        await self.app(scope, receive, send)


class _QuietStatelessTermination(logging.Filter):
    """SDK 无状态模式下，每个请求收尾都会打一行 INFO「Terminating session: None」——那是它
    每请求新建再销毁传输层的正常收尾，不是故障；自托管用户翻日志会被这行吓到。只静音
    这一条（整条消息精确匹配），SDK 的其余日志（含工具调用失败的原因）照常输出。"""

    def filter(self, record: logging.LogRecord) -> bool:
        return record.getMessage() != "Terminating session: None"


def _state_user(request) -> dict | None:
    """本次 HTTP 请求已验证的令牌用户：鉴权层（McpTokenGuard）写进了请求的 state。没有就回 None。"""
    return getattr(getattr(request, "state", None), STATE_KEY, None)


def _request_user(ctx) -> dict:
    """本次工具调用对应的用户：鉴权层已放进本次 HTTP 请求的 state。取不到只可能是接线错了——按未授权处理。"""
    request = getattr(getattr(ctx, "request_context", None), "request", None)
    user = _state_user(request) if request is not None else None
    if not user:
        raise LookupError("MCP 请求缺少已验证的用户身份")
    return user


def mcp_tool_block_reason(tool_name: str, user: dict | None, *, write_tools, is_readonly=None,
                          disabled_tools=None) -> str | None:
    """MCP 工具可见性与调用权限单一判定点（tools/list 与 tools/call 共用，避免两处口径漂移）。"""
    if not tool_name:
        return None
    if disabled_tools is not None and tool_name in (disabled_tools() or ()):
        return "该工具已被管理员停用"
    if is_readonly is not None and tool_name in write_tools and is_readonly(user):
        return "只读令牌不能调用写工具"
    return None


class McpToolPolicyFilter:
    """统一 MCP 工具策略中间件：对 tools/list 隐藏被停用/只读不可用的工具，并在 tools/call 执行前拦截。"""

    def __init__(self, write_tools, is_readonly=None, disabled_tools=None, state_key=STATE_KEY):
        self.write_tools = frozenset(write_tools)
        self.is_readonly = is_readonly
        self.disabled_tools = disabled_tools
        self.state_key = state_key

    def _reason(self, tool_name: str, user: dict | None) -> str | None:
        return mcp_tool_block_reason(
            tool_name, user,
            write_tools=self.write_tools,
            is_readonly=self.is_readonly,
            disabled_tools=self.disabled_tools,
        )

    async def __call__(self, ctx, call_next):
        user = _state_user(getattr(ctx, "request", None))
        if ctx.method == "tools/call":
            params = ctx.params if isinstance(ctx.params, dict) else {}
            name = params.get("name") or ""
            reason = self._reason(name, user)
            if reason:
                from mcp.types import CallToolResult, TextContent
                return CallToolResult(content=[TextContent(type="text", text=reason)], isError=True)
            return await call_next(ctx)
        result = await call_next(ctx)
        if ctx.method != "tools/list" or not isinstance(result, dict):
            return result
        tools = result.get("tools")
        if not isinstance(tools, list):
            return result
        # 工具项正常是字典（SDK 已序列化成回包形态）；万一以后换成模型对象，按属性取名
        return {**result, "tools": [t for t in tools
                                    if not self._reason(
                                        t.get("name") if isinstance(t, dict) else getattr(t, "name", None),
                                        user,
                                    )]}


class ReadOnlyTokenFilter(McpToolPolicyFilter):
    """兼容旧名：仅按只读令牌过滤写工具。"""

    def __init__(self, write_tools, is_readonly, state_key=STATE_KEY):
        super().__init__(write_tools, is_readonly=is_readonly, disabled_tools=None, state_key=state_key)


def in_process_api_of(svc):
    """远程接入的 api_of：按 Context 里的本次 HTTP 请求取用户，直接调 svc（main 模块）的开放 API 实现。"""
    import mcp_tools  # 延后导入：SDK 没装时 mcp_http 仍可导入，attach() 才负责降级告警

    def api_of(ctx):
        try:
            user = _request_user(ctx)
        except LookupError as e:
            raise mcp_tools.ApiError(401, str(e)) from e
        return mcp_tools.InProcessApi(user, svc)
    return api_of


def attach(app, *, token_from_headers, user_from_token, api_of, version: str = "", is_readonly=None,
           disabled_tools=None, skill_text=None) -> bool:
    """把 /mcp 挂到主应用上。返回是否挂上——SDK 没装时只记一条告警，其余功能照常。

    is_readonly(user) → bool：主服务判定「这个令牌是不是只读」的函数（与开放接口同一个）。
    disabled_tools() → set[str]：管理员停用的 MCP 工具名集合（列表隐藏 + 调用拦截同一口径）。
    skill_text() → str：返回技能说明（SKILL.md）全文的函数；不传 = 没有技能说明资源可读。"""
    try:
        import mcp_tools
        from mcp.server.transport_security import TransportSecuritySettings
    except ImportError as e:
        _log.warning("未安装 MCP 官方 SDK（pip 包 mcp），远程接入 /mcp 不可用：%s", e)
        return False

    sdk_log = logging.getLogger("mcp.server.streamable_http")
    if not any(isinstance(f, _QuietStatelessTermination) for f in sdk_log.filters):
        sdk_log.addFilter(_QuietStatelessTermination())

    middleware = [McpToolPolicyFilter(mcp_tools.WRITE_TOOLS, is_readonly, disabled_tools)] if (is_readonly or disabled_tools) else []
    server = mcp_tools.build_server("jianji", api_of, version=version, middleware=middleware, skill_text=skill_text)
    live: dict = {"app": None, "loop": None}  # 本次启动周期内的 SDK 应用及其事件循环

    def is_ready() -> bool:
        # SDK 的任务组绑在启动它的那个事件循环上：换了个循环来请求同样按未就绪处理
        try:
            return live["app"] is not None and live["loop"] is asyncio.get_running_loop()
        except RuntimeError:  # 没有运行中的事件循环
            return False

    async def mcp_asgi(scope, receive, send):
        await live["app"](scope, receive, send)

    guard = McpTokenGuard(mcp_asgi, token_from_headers, user_from_token, is_ready)
    app.router.routes.append(Route(MCP_PATH, endpoint=guard, name="mcp"))
    app.router.routes.append(Route(MCP_PATH + "/", endpoint=guard, name="mcp_slash"))

    previous = app.router.lifespan_context

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        # Route 不转发 lifespan：SDK 应用的 lifespan（启停会话管理器）由主应用代为执行，
        # 并与主应用原有的 lifespan 串联（依次进入、逆序退出）。
        mcp_app = server.streamable_http_app(
            streamable_http_path=MCP_PATH,
            json_response=True,
            stateless_http=True,
            # SDK 默认给「本机 127.0.0.1 直连」开 DNS 重绑定防护（只放行 localhost 的 Host）；
            # 简记是局域网 / NAS 自托管，请求的 Host 本来就是 NAS 的地址，必须关掉。
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )
        async with previous(_app):
            async with mcp_app.router.lifespan_context(mcp_app):
                live["app"], live["loop"] = mcp_app, asyncio.get_running_loop()
                try:
                    yield
                finally:
                    live["app"], live["loop"] = None, None

    app.router.lifespan_context = lifespan
    return True


__all__ = ["MCP_PATH", "McpTokenGuard", "McpToolPolicyFilter", "ReadOnlyTokenFilter",
           "mcp_tool_block_reason", "attach", "in_process_api_of"]
