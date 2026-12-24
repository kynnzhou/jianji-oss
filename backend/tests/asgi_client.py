# -*- coding: utf-8 -*-
"""零依赖 ASGI 测试客户端（替代 starlette.testclient.TestClient）。

背景：starlette 1.x 的 TestClient 要求 httpx2，而本项目 requirements 只装
fastapi / uvicorn / pyyaml —— 2026-08-22 审计时发现整套测试因此完全跑不起来
（RuntimeError: ... requires the httpx2 package）。为了不给一个轻量内部工具
引入仅测试用的依赖树，这里用标准库直接驱动 ASGI 应用。

接口与 TestClient 的常用部分保持兼容：
    AsgiClient(app).post("/api/x", json={...}, headers={...})
    AsgiClient(app).get("/api/x", params={...}, headers={...})
    .request(method, path, ...) / .get / .post / .put / .delete
默认 Host 是 127.0.0.1:8008、来源是 127.0.0.1；headers 里带 host 即替换 Host，client=("IP", 端口) 指定来源地址。
返回对象提供 .status_code / .json() / .text / .content / .headers
"""
import asyncio
import json as _json
from urllib.parse import urlencode


class Response:
    def __init__(self, status_code: int, body: bytes, headers: list):
        self.status_code = status_code
        self._body = body or b""
        self.headers = {
            (k.decode() if isinstance(k, bytes) else k).lower():
            (v.decode() if isinstance(v, bytes) else v)
            for k, v in (headers or [])
        }

    @property
    def content(self) -> bytes:
        return self._body

    @property
    def text(self) -> str:
        return self._body.decode("utf-8", "replace")

    def json(self):
        return _json.loads(self._body or b"null")

    def __repr__(self):
        return f"<Response {self.status_code} {self.text[:60]!r}>"


class AsgiClient:
    def __init__(self, app):
        self.app = app

    def request(self, method: str, path: str, json=None, headers=None, params=None, data=None,
                hold_open: bool = False, lifespan: bool = False, client=None) -> Response:
        if params:
            path = f"{path}?{urlencode(params)}"
        # M1：本 harness 是「程序化客户端」——登录自动声明 mode=token，
        # 后端因此才在响应体回传会话 token（浏览器通道只有 HttpOnly cookie）。
        if path.startswith("/api/auth/login") and isinstance(json, dict) and "mode" not in json:
            json = dict(json, mode="token")
        # 阶段一：新增 data=（原始字节流）支持附件上传接口；json= 仍走 JSON 序列化
        if json is not None:
            raw = _json.dumps(json, ensure_ascii=False).encode("utf-8")
            default_ct = b"application/json"
        else:
            raw = data or b""
            default_ct = b"application/octet-stream"
        # 自定义 headers 里的 content-type 优先（Starlette 取第一个匹配头）：
        # 附件/音频等原始字节流测试需要显式指定 MIME
        custom_ct = next((str(v).encode() for k, v in (headers or {}).items()
                          if str(k).lower() == "content-type"), None)
        hdrs = [
            (b"content-type", custom_ct or default_ct),
            (b"content-length", str(len(raw)).encode()),
        ]
        # Host 默认 127.0.0.1:8008；调用方自带 host 头时以调用方的为准（Starlette 取第一个同名头）
        if not any(str(k).lower() == "host" for k in (headers or {})):
            hdrs.insert(0, (b"host", b"127.0.0.1:8008"))
        for k, v in (headers or {}).items():
            hdrs.append((str(k).lower().encode(), str(v).encode()))
        p, _, q = path.partition("?")
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.1"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": p,
            "raw_path": p.encode(),
            "query_string": q.encode(),
            "root_path": "",
            "headers": hdrs,
            "client": client or ("127.0.0.1", 12345),  # 需要模拟别的来源地址时传 client=("1.2.3.4", 端口)
            "server": ("127.0.0.1", 8008),
        }
        chunks, status, out_headers = [], {}, []

        _received = {"done": False}
        # hold_open：模拟「客户端全程在线」——首包体后不立即发 http.disconnect，
        # 直到响应发出最后一个 body(more_body=False) 才补 disconnect。
        # 批4 的异步流式桥每块都要过一次事件循环，若提前 disconnect，
        # starlette 会在第一块后取消流（同步生成器时代恰好躲过了这个竞态）。
        _finished = {"done": False}

        async def receive():
            # 首次返回请求体；之后返回 http.disconnect —— StreamingResponse（如 SSE）的
            # listen_for_disconnect 依赖它收尾，否则流式响应会永远挂起（阶段三实测踩坑）。
            if not _received["done"]:
                _received["done"] = True
                return {"type": "http.request", "body": raw, "more_body": False}
            if hold_open:
                waited = 0.0
                while not _finished["done"] and waited < 10.0:
                    await asyncio.sleep(0.02)
                    waited += 0.02
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                out_headers.extend(message.get("headers") or [])
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body") or b"")
                if not message.get("more_body"):
                    _finished["done"] = True

        if lifespan:
            asyncio.run(self._with_lifespan(scope, receive, send))
        else:
            asyncio.run(self.app(scope, receive, send))
        return Response(status.get("code", 500), b"".join(chunks), out_headers)

    async def _with_lifespan(self, scope, receive, send):
        """同一个事件循环里：应用启动流程（lifespan）→ 请求 → 启动流程收尾。
        给依赖启动流程的端点用——远程 MCP 的会话管理器只在 lifespan 里启动（见 mcp_http.attach）。
        按 ASGI lifespan 协议发消息，与 uvicorn 的做法一致；启动失败直接抛出，不吞。"""
        started, release, failure = asyncio.Event(), asyncio.Event(), []
        first = {"pending": True}

        async def lifespan_receive():
            if first["pending"]:
                first["pending"] = False
                return {"type": "lifespan.startup"}
            await release.wait()
            return {"type": "lifespan.shutdown"}

        async def lifespan_send(message):
            if message["type"] == "lifespan.startup.complete":
                started.set()
            elif message["type"] == "lifespan.startup.failed":
                failure.append(message.get("message", "startup failed"))
                started.set()
            # shutdown.complete / shutdown.failed：任务自己结束即收尾，异常经 await startup 抛出

        startup = asyncio.create_task(self.app(
            {"type": "lifespan", "asgi": scope["asgi"], "state": {}}, lifespan_receive, lifespan_send))
        await started.wait()
        if failure:
            raise RuntimeError(failure[0])
        try:
            await self.app(scope, receive, send)
        finally:
            release.set()
            await startup

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, **kw):
        return self.request("POST", path, **kw)

    def put(self, path, **kw):
        return self.request("PUT", path, **kw)

    def delete(self, path, **kw):
        return self.request("DELETE", path, **kw)
