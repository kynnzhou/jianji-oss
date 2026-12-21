# -*- coding: utf-8 -*-
"""简记 MCP 工具集——本地接入（stdio 子进程）与远程接入（服务内置 /mcp）共用的单一数据源。

工具只负责「模型看到的形态」：参数收窄（limit 上限）、字段裁剪、JSON 排版；
「请求怎么送到简记」交给 OpenApi 的两个实现（mcp_http.py 与 mcp_server.py 各选其一）：
  · InProcessApi：远程接入用。工具就在简记后端进程里跑，直接调用开放 API 的实现函数，
    身份是本次请求的令牌用户——权限与可见性规则和 HTTP 调用走的是同一份代码。
  · HttpApi：本地接入用（backend/mcp_server.py）。经 HTTP 调另一个进程里的简记，
    身份是环境变量 JIANJI_TOKEN 对应的用户。

令牌即用户身份：MCP 只能读写该用户自己的笔记，与服务端个人令牌权限完全一致；
设了「不参与 AI」的笔记读不到（开放 API 同一规则）。只读令牌（Round54）用不了写工具：
远程接入下连工具清单里都不列，强行调用也会被拒。

可用工具（18 个）：search_notes / list_notes / notes_by_notebook / list_notebooks / list_tags /
get_note（可传 section 按大纲节号精读）/ get_note_outline / list_note_versions（历史版本）/
list_attachments（列出笔记引用的附件）/ read_attachment（分片读取文本或 PDF 附件）/
create_note / update_note（可移动笔记本、整组改标签）/ replace_in_note（只改一段）/ tag_note
（增量加/删标签）/ append_to_note（末尾追加）/ delete_note（进回收站）/ restore_note（回收站恢复，
AI 误删可即时撤销）/ revert_note（回到上一版或指定版本，改错了可撤销）。

改笔记的三种力度，由轻到重：replace_in_note 只动匹配到的那一段 → append_to_note 只在末尾接 →
update_note 整篇覆盖。前两种不重写全文，别处同时写进来的内容不会被盖掉。

另有一份「简记使用说明」作为 MCP 资源提供（skill://jianji/SKILL.md）：内容是 frontend/skills/jianji/SKILL.md，
与设置页可下载的技能包是同一份文件；服务器说明（INSTRUCTIONS）指向它。
"""
import functools
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.context import Context
from mcp.server.mcpserver.exceptions import ResourceNotFoundError, ToolError
from mcp.types import ToolAnnotations
from starlette.exceptions import HTTPException

from mcp_skills import SKILL_URI, JianjiSkills, LegacyExtensionCapabilities

_log = logging.getLogger("jianji.mcp")
_TOOL_DOCS: dict[str, str] = {}


def describe_tools() -> list[dict]:
    """返回全部 MCP 工具的元数据（名称、是否写工具、中文说明），供管理端开关列表单源消费。"""
    return [
        {"name": n, "isWrite": n in WRITE_TOOLS, "description": _TOOL_DOCS.get(n, "")}
        for n in TOOL_NAMES
    ]

TOOL_NAMES = (
    "search_notes", "list_notes", "notes_by_notebook", "list_notebooks", "list_tags",
    "get_note", "get_note_outline", "list_note_versions", "list_attachments", "read_attachment",
    "create_note", "update_note",
    "replace_in_note", "tag_note", "append_to_note", "delete_note", "restore_note", "revert_note",
)

# 会改动笔记的工具。一个工具是不是「写工具」只由这张表决定：register 据此在执行前验令牌权限，
# 远程 MCP（mcp_http.py）据此对只读令牌隐藏。新增写工具必须登记在这里——守卫测试会用只读令牌
# 把每个工具都调一遍，没登记的写工具会在那里红。
WRITE_TOOLS = frozenset({
    "create_note", "update_note", "replace_in_note", "tag_note",
    "append_to_note", "delete_note", "restore_note", "revert_note",
})

# 技能说明：同一份文件也是设置页的技能包（frontend/skills/jianji/SKILL.md）；
# 打成 zip 包时文件夹名 = 技能名（Claude 网页版 / 桌面版上传技能包的要求）。
# 地址 SKILL_URI 定义在 mcp_skills.py（MCP 技能扩展按它列出技能），这里只是引用。
SKILL_PATH = "/skills/jianji/SKILL.md"

INSTRUCTIONS = (
    "简记笔记库。令牌即用户身份：只能读写该用户自己的笔记。"
    "查找、阅读、修改、撤销的完整做法见资源 skill://jianji/SKILL.md。"
    "长笔记先用 get_note_outline 看目录，再用 get_note(section=N) 按节读，省 token。"
)

# 给客户端的权限提示：读工具标只读；改/建/恢复都先留历史版本、可在简记里回滚，不算破坏性更新；
# delete_note 不加注解——按 SDK 默认（破坏性更新）让客户端弹确认。
_READ_ONLY = {"annotations": ToolAnnotations(readOnlyHint=True)}
_REVERSIBLE_WRITE = {"annotations": ToolAnnotations(readOnlyHint=False, destructiveHint=False)}


class ApiError(Exception):
    """开放 API 拒绝了请求，或者根本没送到（status=0）。"""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


class OpenApi:
    """工具用到的开放 API 面。方法与 /api/open/v1/*、/api/search 的路由一一对应。"""

    def search(self, query: str, limit: int) -> dict:
        raise NotImplementedError

    def list_notes(self, limit: int, notebook_id: str = "") -> dict:
        raise NotImplementedError

    def notebooks(self) -> dict:
        raise NotImplementedError

    def tags(self) -> dict:
        raise NotImplementedError

    def note(self, note_id: str, section: int = 0) -> dict:
        raise NotImplementedError

    def outline(self, note_id: str) -> dict:
        raise NotImplementedError

    def versions(self, note_id: str) -> dict:
        raise NotImplementedError

    def note_attachments(self, note_id: str) -> dict:
        raise NotImplementedError

    def read_attachment(self, note_id: str, filename: str, offset: int = 0, max_chars: int = 8000) -> dict:
        raise NotImplementedError

    def create_note(self, title: str, content: str, tags: list) -> dict:
        raise NotImplementedError

    def update_note(self, note_id: str, fields: dict) -> dict:
        raise NotImplementedError

    def replace_in_note(self, note_id: str, old_text: str, new_text: str, replace_all: bool,
                        expected_updated_at: int | None = None) -> dict:
        raise NotImplementedError

    def append_to_note(self, note_id: str, text: str, expected_updated_at: int | None = None) -> dict:
        raise NotImplementedError

    def revert_note(self, note_id: str, revision_id=None, expected_updated_at: int | None = None) -> dict:
        raise NotImplementedError

    def delete_note(self, note_id: str, expected_updated_at: int | None = None) -> dict:
        raise NotImplementedError

    def restore_note(self, note_id: str) -> dict:
        raise NotImplementedError

    def require_write(self) -> None:
        """即将执行一个写工具：当前令牌没有写权限就抛 ApiError。
        默认不拦——本地接入经 HTTP 调开放 API，只读令牌由简记服务端在接口上拒绝（403）。"""

    def skill_text(self) -> str:
        """技能说明全文（SKILL.md）。"""
        raise NotImplementedError


class HttpApi(OpenApi):
    """经 HTTP 调用简记的开放 API（本地接入：MCP 子进程 → 简记主服务）。"""

    def __init__(self, base: str, token: str):
        self.base = base.rstrip("/")
        self.token = token

    def _call(self, method: str, path: str, body: dict = None) -> dict:
        if not self.token:
            raise ApiError(401, "未配置 JIANJI_TOKEN（在简记「用户管理 → 开放 API 令牌」创建后，"
                                "填进 MCP 配置的 env）")
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Content-Type": "application/json", "X-Access-Token": self.token},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode("utf-8")).get("detail", "")
            except Exception:
                detail = ""
            finally:
                e.close()  # 错误响应也是一条打开的连接：读完就关，不等垃圾回收
            raise ApiError(e.code, f"简记服务返回 {e.code}：{detail}") from e
        except OSError as e:  # URLError 的基类：连不上、超时
            raise ApiError(0, f"连不上简记服务（{self.base}）：{getattr(e, 'reason', e)}") from e

    @staticmethod
    def _note_path(note_id: str) -> str:
        """路径段一律 URL 编码：note_id 含 / ? # 时不会被拼成别的路径/查询串（审计 Low）。"""
        return "/api/open/v1/notes/" + urllib.parse.quote(str(note_id), safe="")

    def _call_text(self, path: str) -> str:
        """取一段纯文本（不是 JSON）——技能说明文件用。公开文件，不需要令牌。"""
        req = urllib.request.Request(self.base + path)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            e.close()
            raise ApiError(e.code, f"简记服务返回 {e.code}") from e
        except OSError as e:
            raise ApiError(0, f"连不上简记服务（{self.base}）：{getattr(e, 'reason', e)}") from e

    def search(self, query, limit):
        return self._call("GET", f"/api/search?q={urllib.parse.quote(query)}&limit={limit}")

    def list_notes(self, limit, notebook_id=""):
        return self._call("GET", f"/api/open/v1/notes?limit={limit}&notebook_id="
                                 + urllib.parse.quote(str(notebook_id), safe=""))

    def notebooks(self):
        return self._call("GET", "/api/open/v1/notebooks")

    def tags(self):
        return self._call("GET", "/api/open/v1/tags")

    def note(self, note_id, section=0):
        return self._call("GET", self._note_path(note_id) + (f"?section={int(section)}" if section else ""))

    def outline(self, note_id):
        return self._call("GET", self._note_path(note_id) + "/outline")

    def versions(self, note_id):
        return self._call("GET", self._note_path(note_id) + "/revisions")

    def note_attachments(self, note_id):
        return self._call("GET", self._note_path(note_id) + "/attachments")

    def read_attachment(self, note_id, filename, offset=0, max_chars=8000):
        qs = urllib.parse.urlencode({"offset": max(0, int(offset)), "max_chars": max(1, min(int(max_chars), 16000))})
        return self._call("GET", self._note_path(note_id) + "/attachments/"
                          + urllib.parse.quote(str(filename), safe="") + "/text?" + qs)

    def create_note(self, title, content, tags):
        return self._call("POST", "/api/open/v1/notes", {"title": title, "content": content, "tags": tags or []})

    def update_note(self, note_id, fields):
        return self._call("PUT", self._note_path(note_id), fields)

    def replace_in_note(self, note_id, old_text, new_text, replace_all=False, expected_updated_at=None):
        body = {"oldText": old_text, "newText": new_text, "replaceAll": bool(replace_all)}
        if expected_updated_at is not None:
            body["expectedUpdatedAt"] = expected_updated_at
        return self._call("POST", self._note_path(note_id) + "/replace", body)

    def append_to_note(self, note_id, text, expected_updated_at=None):
        body = {"text": text}
        if expected_updated_at is not None:
            body["expectedUpdatedAt"] = expected_updated_at
        return self._call("POST", self._note_path(note_id) + "/append", body)

    def revert_note(self, note_id, revision_id=None, expected_updated_at=None):
        body = {"revisionId": revision_id}
        if expected_updated_at is not None:
            body["expectedUpdatedAt"] = expected_updated_at
        return self._call("POST", self._note_path(note_id) + "/revert", body)

    def delete_note(self, note_id, expected_updated_at=None):
        suffix = f"?expected_updated_at={int(expected_updated_at)}" if expected_updated_at is not None else ""
        return self._call("DELETE", self._note_path(note_id) + suffix)

    def restore_note(self, note_id):
        return self._call("POST", self._note_path(note_id) + "/restore")

    def skill_text(self):
        """向简记服务取技能说明文件（公开文件，不需要令牌）。"""
        return self._call_text(SKILL_PATH)


class InProcessApi(OpenApi):
    """在简记主服务进程内直接调用开放 API 的实现函数（远程接入 /mcp）。

    svc 是 main 模块：调用的就是挂在那几个 /api/open/v1/* 路由上的同一批函数，
    归属校验、可见性、版本快照、webhook 都不会与 HTTP 调用分叉。"""

    def __init__(self, user: dict, svc):
        self.user = user
        self.svc = svc

    def _run(self, fn, *args, **kwargs) -> dict:
        try:
            return fn(*args, user=self.user, **kwargs)
        except HTTPException as e:  # 路由的 404/400 原样转成工具能读到的错误
            raise ApiError(e.status_code, str(e.detail)) from e

    def search(self, query, limit):
        return self._run(self.svc.search_notes, q=query, limit=limit)

    def list_notes(self, limit, notebook_id=""):
        return self._run(self.svc.open_list, limit, notebook_id)

    def notebooks(self):
        return self._run(self.svc.open_notebooks)

    def tags(self):
        return self._run(self.svc.open_tags)

    def note(self, note_id, section=0):
        return self._run(self.svc.open_get, note_id, section)

    def outline(self, note_id):
        return self._run(self.svc.open_note_outline, note_id)

    def versions(self, note_id):
        return self._run(self.svc.open_revisions, note_id)

    def note_attachments(self, note_id):
        return self._run(self.svc.open_note_attachments, note_id)

    def read_attachment(self, note_id, filename, offset=0, max_chars=8000):
        return self._run(self.svc.open_read_attachment, note_id, filename, offset=offset, max_chars=max_chars)

    def create_note(self, title, content, tags):
        return self._run(self.svc.open_create, self.svc.OpenNoteCreate(title=title, content=content, tags=tags or []))

    def update_note(self, note_id, fields):
        return self._run(self.svc.open_update, note_id, self.svc.OpenNoteUpdate(**fields))

    def replace_in_note(self, note_id, old_text, new_text, replace_all=False, expected_updated_at=None):
        kw = {"expectedUpdatedAt": expected_updated_at} if expected_updated_at is not None else {}
        return self._run(self.svc.open_replace, note_id,
                         self.svc.OpenNoteReplace(oldText=old_text, newText=new_text,
                                                  replaceAll=bool(replace_all), **kw))

    def append_to_note(self, note_id, text, expected_updated_at=None):
        kw = {"expectedUpdatedAt": expected_updated_at} if expected_updated_at is not None else {}
        return self._run(self.svc.open_append, note_id, self.svc.OpenNoteAppend(text=text, **kw))

    def revert_note(self, note_id, revision_id=None, expected_updated_at=None):
        kw = {"expectedUpdatedAt": expected_updated_at} if expected_updated_at is not None else {}
        return self._run(self.svc.open_revert, note_id,
                         self.svc.OpenNoteRevert(revisionId=revision_id, **kw))

    def delete_note(self, note_id, expected_updated_at=None):
        return self._run(self.svc.open_delete, note_id, expected_updated_at=expected_updated_at)

    def restore_note(self, note_id):
        return self._run(self.svc.open_restore, note_id)

    def require_write(self) -> None:
        """远程接入在进程内直调开放 API 的实现函数，不经过 _user_from_pat——只读令牌在这里验，
        判定与开放接口同一个函数（main._require_pat_write）。"""
        try:
            self.svc._require_pat_write(self.user)
        except HTTPException as e:
            raise ApiError(e.status_code, str(e.detail)) from e


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1)


def _tool_error(fn):
    """ApiError → ToolError：把后端原话（如「笔记不存在」）交给模型去纠正，
    而不是被 SDK 当成意外崩溃、只回一句笼统的执行失败。"""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ApiError as e:
            if e.status == 409:
                raise ToolError("笔记版本冲突（409），本次未保存。请用 get_note 重新读取全文，合并修改后再提交。") from e
            raise ToolError(e.detail) from e

    return wrapper


def _ctx_of(args, kwargs):
    """工具函数的 Context 参数：SDK 按关键字传入（ctx=...）；测试直接调用时可能按位置传，或不传。"""
    if "ctx" in kwargs:
        return kwargs["ctx"]
    return args[-1] if args and isinstance(args[-1], Context) else None


def _write_guard(fn, api_of):
    """写工具执行前先验令牌权限。验在最前面：只读令牌连一次读都不会发生。
    api_of 由注册时的闭包带住——同时存在多个 server（本地接入、远程接入、测试）各用各的通道。"""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        api_of(_ctx_of(args, kwargs)).require_write()
        return fn(*args, **kwargs)

    return wrapper


def register_tools(server: MCPServer, api_of: Callable[[Context | None], OpenApi]) -> dict:
    """把 16 个工具注册到 server，返回 {工具名: 已注册的函数}（测试直调用）。

    api_of：本次调用走哪条 OpenApi 通道——远程接入按 Context 里的 HTTP 请求取用户，
    本地接入忽略 Context、用环境变量建 HttpApi。两种接入由此共用下面这一份实现。

    名字在 WRITE_TOOLS 里的工具，执行前先让通道验令牌权限（require_write）；
    注册出来的函数与原函数签名一致，按位置、按关键字都能直接调用。"""
    tools = {}

    def register(**options):
        def deco(fn):
            body = _write_guard(fn, api_of) if fn.__name__ in WRITE_TOOLS else fn
            registered = _tool_error(body)
            server.add_tool(registered, name=fn.__name__, **options)
            tools[fn.__name__] = registered
            first_line = (fn.__doc__ or "").strip().splitlines()[0] if fn.__doc__ else ""
            _TOOL_DOCS[fn.__name__] = first_line
            return fn
        return deco

    @register(**_READ_ONLY)
    def search_notes(query: str, limit: int = 10, ctx: Context | None = None) -> str:
        """全文搜索简记笔记（中文友好），返回命中的标题与片段。"""
        d = api_of(ctx).search(query, max(1, min(limit, 50)))
        hits = [{"id": h["id"], "title": h["title"], "snippet": h["snippet"]} for h in d.get("hits", [])]
        return _dumps(hits)

    @register(**_READ_ONLY)
    def list_notes(limit: int = 20, ctx: Context | None = None) -> str:
        """列出最近的笔记（标题 + 时间）。"""
        d = api_of(ctx).list_notes(max(1, min(limit, 100)))
        items = [{"id": n["id"], "title": n["title"], "updatedAt": n["updatedAt"]} for n in d.get("items", [])]
        return _dumps(items)

    @register(**_READ_ONLY)
    def notes_by_notebook(notebook_id: str, limit: int = 20, ctx: Context | None = None) -> str:
        """列出指定笔记本里的笔记（先用 list_notebooks 查 notebook_id）。"""
        d = api_of(ctx).list_notes(max(1, min(limit, 100)), notebook_id)
        items = [{"id": n["id"], "title": n["title"], "tags": n.get("tags") or [],
                  "updatedAt": n["updatedAt"]} for n in d.get("items", [])]
        return _dumps(items)

    @register(**_READ_ONLY)
    def list_notebooks(ctx: Context | None = None) -> str:
        """列出笔记本（名称 + 各自笔记数）。"""
        d = api_of(ctx).notebooks()
        items = [{"id": n["id"], "name": n["name"], "noteCount": n["noteCount"]} for n in d.get("items", [])]
        return _dumps(items)

    @register(**_READ_ONLY)
    def list_tags(ctx: Context | None = None) -> str:
        """列出全部标签及各自笔记数（按热度降序）。"""
        d = api_of(ctx).tags()
        items = [{"tag": t["tag"], "count": t["count"]} for t in d.get("items", [])]
        return _dumps(items)

    @register(**_READ_ONLY)
    def get_note(note_id: str, section: int | None = None, ctx: Context | None = None) -> str:
        """读取一篇笔记。默认全文；传 section（1 起的大纲节号）只读第 N 节（长笔记先
        用 get_note_outline 看目录再按节读，省 token）。整篇更新前先读全文，保留 updatedAt。"""
        n = api_of(ctx).note(note_id, section or 0).get("note", {})
        return _dumps({"id": n.get("id"), "title": n.get("title"), "updatedAt": n.get("updatedAt"),
                       "heading": n.get("heading"), "section": n.get("section"),
                       "totalChars": n.get("totalChars"),
                       "content": n.get("content"), "tags": n.get("tags")})

    @register(**_READ_ONLY)
    def get_note_outline(note_id: str, ctx: Context | None = None) -> str:
        """读取笔记的标题大纲（节号/级别/标题/各节字数 + 开头 300 字预览）。
        长笔记推荐先调本工具看目录，再用 get_note(section=N) 精读目标节。"""
        d = api_of(ctx).outline(note_id)
        return _dumps({k: d.get(k) for k in ("id", "title", "totalChars", "outline", "head")})

    @register(**_READ_ONLY)
    def list_note_versions(note_id: str, limit: int = 10, ctx: Context | None = None) -> str:
        """列出笔记的历史版本（从新到旧：版本号、当时的标题、字数、保存时间、来源）。
        想知道有哪些版本可以恢复时用，配合 revert_note 回到其中一版。"""
        items = api_of(ctx).versions(note_id).get("items", [])
        return _dumps([{"id": v["id"], "title": str(v.get("title") or "")[:60], "charLen": v.get("charLen"),
                        "createdAt": v.get("createdAt"), "source": v.get("sourceText") or v.get("source")}
                       for v in items[:max(1, min(limit, 50))]])

    @register(**_READ_ONLY)
    def list_attachments(note_id: str, ctx: Context | None = None) -> str:
        """列出某篇笔记引用的附件清单（文件名、大小、MIME、是否可读文本/PDF 与访问地址）。"""
        d = api_of(ctx).note_attachments(note_id)
        return _dumps({"noteId": d.get("noteId"), "items": d.get("items", [])})

    @register(**_READ_ONLY)
    def read_attachment(note_id: str, filename: str, offset: int = 0, max_chars: int = 8000,
                        ctx: Context | None = None) -> str:
        """分片读取笔记中某个文本或 PDF 附件的内容（支持 offset/max_chars 翻页；图片与二进制仅返回说明）。"""
        d = api_of(ctx).read_attachment(note_id, filename, max(0, int(offset)), max(1, min(int(max_chars), 16000)))
        return _dumps({k: d.get(k) for k in ("filename", "mime", "totalChars", "offset", "returnedChars",
                                             "truncated", "nextOffset", "content")})

    @register(**_REVERSIBLE_WRITE)
    def create_note(title: str, content: str = "", tags: list[str] | None = None,
                    ctx: Context | None = None) -> str:
        """新建一篇笔记（Markdown 正文），返回新笔记 id。"""
        d = api_of(ctx).create_note(title, content, tags)
        return json.dumps({"id": d["note"]["id"], "title": d["note"].get("title")}, ensure_ascii=False)

    @register(**_REVERSIBLE_WRITE)
    def update_note(note_id: str, content: str | None = None, title: str | None = None,
                    notebook_id: str | None = None, tags: list[str] | None = None,
                    ctx: Context | None = None, *, expected_updated_at: int | None = None) -> str:
        """更新笔记（只传需要改的字段；改前会自动保存历史版本，可在简记里回滚）。
        只改一段用 replace_in_note，文末追加用 append_to_note。整篇覆盖前先用 get_note 读全文，
        将返回的 updatedAt 原样传给 expected_updated_at（可选，省略不校验）。冲突时重新读取并合并后再提交。
        传 notebook_id（先用 list_notebooks 查）可把笔记移动到指定笔记本；
        传 tags 则整组替换标签（增量改标签请用 tag_note）。"""
        body = {}
        if content is not None:
            body["content"] = content
        if title is not None:
            body["title"] = title
        if notebook_id is not None:
            body["notebookId"] = notebook_id
        if tags is not None:
            body["tags"] = tags
        if expected_updated_at is not None:
            body["expectedUpdatedAt"] = expected_updated_at
        d = api_of(ctx).update_note(note_id, body)
        return json.dumps({"id": d["note"]["id"], "notebookId": d["note"].get("notebookId"),
                           "updatedAt": d["note"].get("updatedAt")}, ensure_ascii=False)

    @register(**_REVERSIBLE_WRITE)
    def replace_in_note(note_id: str, old_text: str, new_text: str, replace_all: bool = False,
                        ctx: Context | None = None, *, expected_updated_at: int | None = None) -> str:
        """只改笔记里的一段：把 old_text 原文换成 new_text，其余内容一字不动（不重写全文，
        不会盖掉别处刚写进来的内容）。old_text 必须与笔记里的文字一字不差（含空格、标点）；
        默认只在它恰好出现一处时才改——找不到或出现多处都不改并说明原因，此时用 get_note
        读最新内容，取更长、更独特的一段重试。确实每一处都要改就传 replace_all=true。
        可传 expected_updated_at 校验版本（可选，冲突回 409）。new_text 可以是空串（删掉这一段）。
        改前自动存历史版本，改错了用 revert_note 撤销。"""
        d = api_of(ctx).replace_in_note(note_id, old_text, new_text, replace_all, expected_updated_at)
        return json.dumps({"id": d["note"]["id"], "replaced": d.get("replaced"),
                           "updatedAt": d["note"].get("updatedAt")}, ensure_ascii=False)

    @register(**_REVERSIBLE_WRITE)
    def tag_note(note_id: str, add_tags: list[str] | None = None, remove_tags: list[str] | None = None,
                 ctx: Context | None = None, *, expected_updated_at: int | None = None) -> str:
        """给笔记增量加/删标签（不动其他标签）。先 get_note 看现有标签再决定增删；
        可传 expected_updated_at 校验版本（可选，冲突回 409）。"""
        api = api_of(ctx)
        cur = api.note(note_id).get("note", {}).get("tags") or []
        tags = [t for t in cur if t not in (remove_tags or [])] + [t for t in (add_tags or []) if t]
        tags = list(dict.fromkeys(tags))  # 去重保序
        body = {"tags": tags}
        if expected_updated_at is not None:
            body["expectedUpdatedAt"] = expected_updated_at
        d = api.update_note(note_id, body)
        return json.dumps({"id": d["note"]["id"], "tags": tags}, ensure_ascii=False)

    @register(**_REVERSIBLE_WRITE)
    def append_to_note(note_id: str, text: str, ctx: Context | None = None, *,
                       expected_updated_at: int | None = None) -> str:
        """在笔记末尾追加一段文字（自动空一行分隔；速记式收集，不动已有内容）。
        可传 expected_updated_at 校验版本（可选，冲突回 409）。改前自动存历史版本，追加错了用 revert_note 撤销。"""
        d = api_of(ctx).append_to_note(note_id, text, expected_updated_at)
        return json.dumps({"id": d["note"]["id"], "updatedAt": d["note"].get("updatedAt")}, ensure_ascii=False)

    @register()
    def delete_note(note_id: str, ctx: Context | None = None, *,
                    expected_updated_at: int | None = None) -> str:
        """删除笔记（移入简记回收站，30 天内可在应用里恢复）。可传 expected_updated_at 校验版本（可选，冲突回 409）。"""
        return _dumps(api_of(ctx).delete_note(note_id, expected_updated_at))

    @register(**_REVERSIBLE_WRITE)
    def restore_note(note_id: str, ctx: Context | None = None) -> str:
        """从回收站恢复一篇笔记（原笔记本已删则自动归入第一个笔记本）。与 delete_note 对称。"""
        n = api_of(ctx).restore_note(note_id).get("note", {})
        return json.dumps({"id": n.get("id"), "title": n.get("title"),
                           "notebookId": n.get("notebookId")}, ensure_ascii=False)

    @register(**_REVERSIBLE_WRITE)
    def revert_note(note_id: str, revision_id: int | None = None, ctx: Context | None = None, *,
                    expected_updated_at: int | None = None) -> str:
        """把笔记恢复到一个历史版本。不传 revision_id = 回到上一版（上一次保存之前的样子），
        改错了直接调用即可撤销；传版本号（先用 list_note_versions 查）则回到指定的一版。
        可传 expected_updated_at 校验版本（可选，冲突回 409）。恢复前会把当前内容也存一版，所以恢复本身还能再撤销。"""
        d = api_of(ctx).revert_note(note_id, revision_id, expected_updated_at)
        n, rev = d["note"], d.get("restored") or {}
        return json.dumps({"id": n.get("id"), "title": n.get("title"),
                           "restoredRevisionId": rev.get("id"), "restoredAt": rev.get("createdAt")},
                          ensure_ascii=False)

    return tools


def http_skill_text(api_of: Callable[[Context | None], OpenApi]) -> Callable[[], str]:
    """本地接入怎么拿技能说明：每次经 HTTP 向简记取同一个文件（本地接入的 api_of 不看 Context）。
    连不上、或连的是没有这份文件的旧版服务端 → 当没有（空串），不让一份说明文件拖垮 MCP。"""
    def read() -> str:
        try:
            return api_of(None).skill_text()
        except ApiError:
            return ""
    return read


def build_server(name: str, api_of: Callable[[Context | None], OpenApi], version: str = "",
                 middleware=None, skill_text: Callable[[], str] | None = None) -> MCPServer:
    """skill_text：返回技能说明全文的函数（远程接入读本机文件，本地接入经 HTTP 取）。
    静态资源拿不到 Context，所以不能走 api_of(ctx)——由接入方在搭建时直接给。
    传了 skill_text 就同时挂上 MCP 技能扩展（mcp_skills.py）：支持它的客户端连上即知道有这份技能。
    没传就不声明——规范要求声明了这个扩展就必须回答 skills/list 与 skills/get。"""
    extensions = [JianjiSkills(skill_text)] if skill_text else []

    def new_server(exts):
        # 技能扩展的能力声明要能被走老协议（握手流程）的客户端看到——见 LegacyExtensionCapabilities
        middleware_ = [*(middleware or []), LegacyExtensionCapabilities(
            {e.identifier: e.settings() for e in exts})] if exts else middleware
        return MCPServer(name, instructions=INSTRUCTIONS, version=version, middleware=middleware_,
                         extensions=exts)

    try:
        server = new_server(extensions)
    except Exception as e:  # noqa: BLE001 - 技能扩展是锦上添花：它挂不上不该让整个 MCP 起不来
        _log.warning("MCP 技能扩展挂载失败，/mcp 照常提供但不声明技能：%r", (e,))
        server = new_server([])
    register_tools(server, api_of)

    @server.resource(SKILL_URI, name="jianji-skill", title="简记使用说明", mime_type="text/markdown",
                     description="在简记里查找、阅读、记录、修改笔记的做法与注意事项（与设置页的技能包是同一份）")
    def jianji_skill() -> str:
        """技能说明：与设置页可下载的 SKILL.md 是同一份文件。"""
        text = (skill_text or (lambda: ""))()
        if not text:
            raise ResourceNotFoundError("技能说明文件缺失（frontend/skills/jianji/SKILL.md）")
        return text

    return server
