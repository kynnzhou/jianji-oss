# -*- coding: utf-8 -*-
"""MCP 技能扩展（io.modelcontextprotocol/skills，SEP-2640；2026-12-12）。

Round54 的技能包是一个 MCP 资源（skill://jianji/SKILL.md）——客户端得先知道它在，才会去读。
这个官方扩展补上「发现」这一步：服务器声明自己带技能，并回答两个方法——
  skills/list   列出技能（每个技能一条：SKILL.md 的地址、frontmatter、文件清单与摘要值）
  skills/get    按地址取一条
文件内容仍走普通的 resources/read。支持它的客户端（Claude Code 2.1.331 起）连上 /mcp 就能拿到
简记使用说明，不必再把 SKILL.md 手动装进各个客户端。不支持它的客户端不会调这两个方法，没有影响。

与 SDK 的关系：官方 Python SDK 到 2.3.0 都没把这部分随版本发布（mcp.server.skills 只在主干上），
这里按规范用 2.2.0 已有的通用扩展机制（Extension / MethodBinding，SEP-2133）自己挂。写法与主干上的
官方实现对齐——ttlMs / cacheScope 只在 2026-07-28 修订版上带——将来 SDK 发版可以直接换过去。

规范目前是 Beta，可能有不兼容改动；动这里之前先对一遍规范：
https://skills.extensions.modelcontextprotocol.io/specification/beta/skills
"""
import hashlib
import json
import logging
import re
from typing import Callable

import yaml
from mcp.server.extension import Extension, MethodBinding
from mcp.shared.exceptions import MCPError
from mcp_types import PaginatedRequestParams, RequestParams
from mcp_types.jsonrpc import INVALID_PARAMS
from mcp_types.version import MODERN_PROTOCOL_VERSIONS

__all__ = ["EXTENSION_ID", "METHOD_LIST", "METHOD_GET", "SKILL_URI", "SKILL_FILE_NAME", "JianjiSkills",
           "LegacyExtensionCapabilities", "SkillFormatError", "split_frontmatter", "build_entry",
           "cache_fields"]

_log = logging.getLogger("jianji.mcp")

EXTENSION_ID = "io.modelcontextprotocol/skills"
METHOD_LIST = "skills/list"
METHOD_GET = "skills/get"

# 技能说明的地址：与设置页可下载的 SKILL.md 是同一份文件（frontend/skills/jianji/SKILL.md）。
# 地址最后一段目录名必须等于 frontmatter 里的 name——这是规范对技能地址的要求。
SKILL_FILE_NAME = "SKILL.md"
SKILL_URI = "skill://jianji/" + SKILL_FILE_NAME

# 新鲜度提示（只有 2026-07-28 修订版的 results 才带）：0 = 立即过期，每次都重新取；
# private = 不跨账号复用缓存。技能说明人人相同，但说明会随版本变化，不缓存最省心也最不容易出错。
SKILL_TTL_MS = 0
SKILL_CACHE_SCOPE = "private"

_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_warned: set = set()


class SkillFormatError(ValueError):
    """SKILL.md 读不出合规范的技能条目（没有 frontmatter、YAML 读不出来、name / description 不合格）。"""


def split_frontmatter(text: str) -> tuple:
    """把 SKILL.md 拆成（frontmatter 字典，正文）。开头不是 `---` 包着的 frontmatter，或里面的 YAML
    读不出一个映射 → SkillFormatError。只认「整行就是 ---」的两条线。"""
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        raise SkillFormatError("开头不是 frontmatter（第一行应为 ---）")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise SkillFormatError("frontmatter 没有收尾的 ---")
    try:
        front = yaml.safe_load("\n".join(lines[1:end]))
    except yaml.YAMLError as e:
        raise SkillFormatError("frontmatter 不是合法的 YAML：%s" % str(e)[:120]) from e
    if not isinstance(front, dict):
        raise SkillFormatError("frontmatter 应是「键: 值」列表")
    return front, "\n".join(lines[end + 1:])


def build_entry(skill_text: str, uri: str = SKILL_URI) -> dict | None:
    """由 SKILL.md 全文生成 skills/list 里的那一条。文件缺失、或格式不合规范 → None（= 没有技能可列）。

    resources 是这个技能的文件清单：简记的技能只有一个文件，就是 SKILL.md 自己。客户端会按清单里
    的 size 和 digest 核对 resources/read 读回来的内容——所以这里算摘要值用的必须是 resources/read
    返回的同一份文本（同一个字符串按 UTF-8 编码），差一个换行客户端都会判校验失败。"""
    if not skill_text or not skill_text.strip():
        return None
    try:
        front, _body = split_frontmatter(skill_text)
        name, description = front.get("name"), front.get("description")
        if not isinstance(name, str) or not _NAME_RE.fullmatch(name) or len(name) > 64:
            raise SkillFormatError("name 只能是小写字母 / 数字 / 连字符，最长 64 个字符")
        if name != uri[: -len("/" + SKILL_FILE_NAME)].rsplit("/", 1)[-1]:
            raise SkillFormatError("name 与技能地址里的目录名不一致")
        if not isinstance(description, str) or not 1 <= len(description) <= 1024:
            raise SkillFormatError("description 必填，最长 1024 个字符")
    except SkillFormatError as e:
        _warn_once("技能说明文件不合规范，MCP 技能扩展暂不列出它：%s" % e)
        return None
    raw = skill_text.encode("utf-8")
    # YAML 里的日期之类的值过不了 JSON：统一成 JSON 的基础类型再发出去
    front = json.loads(json.dumps(front, ensure_ascii=False, default=str))
    return {"uri": uri, "frontmatter": front,
            "resources": [{"uri": uri, "digest": "sha256:" + hashlib.sha256(raw).hexdigest(), "size": len(raw)}]}


def cache_fields(protocol_version: str) -> dict:
    """ttlMs / cacheScope 是 2026-07-28 修订版（SEP-2549）要求的新鲜度提示；老协议的回包里不带。"""
    if protocol_version in MODERN_PROTOCOL_VERSIONS:
        return {"ttlMs": SKILL_TTL_MS, "cacheScope": SKILL_CACHE_SCOPE}
    return {}


def _warn_once(message: str) -> None:
    """同一条告警一个进程只记一次：skills/list 每次连接都会被调，文件坏了不该刷屏。"""
    if message not in _warned:
        _warned.add(message)
        _log.warning(message)


class _ListParams(PaginatedRequestParams):
    """skills/list 的参数：只有可选的分页游标（简记的技能一页就列完，不翻页）。"""


class _GetParams(RequestParams):
    uri: str  # 要取的技能的 SKILL.md 地址


class JianjiSkills(Extension):
    """简记的技能扩展：把一份 SKILL.md 作为技能列出来、按地址取回。

    skill_text() 每次调用现读技能说明全文（远程接入读本机文件，本地接入经 HTTP 取）——
    与 resources/read 读的是同一份，两边永远一致。取不到（文件缺失、旧版服务端）就当没有技能。"""

    identifier = EXTENSION_ID

    def __init__(self, skill_text: Callable[[], str], uri: str = SKILL_URI):
        self._skill_text = skill_text
        self._uri = uri

    def settings(self) -> dict:
        return {}  # 不提供目录读取（resources/directory/read）：技能只有一个文件，用不上

    def methods(self):
        return [MethodBinding(METHOD_LIST, _ListParams, self._list),
                MethodBinding(METHOD_GET, _GetParams, self._get)]

    def _entry(self) -> dict | None:
        try:
            text = self._skill_text()
        except Exception as e:  # noqa: BLE001 - 读文件 / 取 HTTP 的任何失败都不该让 MCP 挂掉
            _warn_once("技能说明读取失败，MCP 技能扩展暂不列出它：%r" % (e,))
            return None
        return build_entry(text, self._uri)

    async def _list(self, ctx, params) -> dict:
        entry = self._entry()
        return {"skills": [entry] if entry else [], **cache_fields(ctx.protocol_version)}

    async def _get(self, ctx, params) -> dict:
        entry = self._entry()
        if entry is None or entry["uri"] != params.uri:
            # 规范：不认识的技能地址回 -32602（与 resources/read 读不存在的资源同一个错误码）
            raise MCPError(code=INVALID_PARAMS, message="没有这个技能：" + str(params.uri))
        return {"skill": entry, **cache_fields(ctx.protocol_version)}


class LegacyExtensionCapabilities:
    """把 extensions 能力声明补回老协议（握手流程）的 initialize 回包。

    SDK 2.2.0 发回包前会按协议版本的表裁剪字段，2025-11-25 的表里没有 capabilities.extensions——
    它就被丢掉了。而走握手流程的客户端（多数客户端的默认，含 Claude Code）只认 initialize 里的能力声明，
    看不到就不会来取技能：实测官方客户端用老协议连上来时「不支持技能扩展」，新协议（2026-07-28）才正常。
    官方 SDK 主干已经把 extensions 补进了 2025-11-25 的表（v2.3.0 还没有）。升到带这项改动的版本之前，
    在这里补回去；升上去之后回包里已经有这个字段，这里就什么都不做，可以删掉。
    中间件的约定：拿到的是裁剪之后的回包字典，原样放行，或返回改过的副本。"""

    def __init__(self, extensions: dict):
        self.extensions = dict(extensions or {})

    async def __call__(self, ctx, call_next):
        result = await call_next(ctx)
        if (ctx.method == "initialize" and self.extensions and isinstance(result, dict)
                and isinstance(result.get("capabilities"), dict)
                and "extensions" not in result["capabilities"]):
            return {**result, "capabilities": {**result["capabilities"], "extensions": dict(self.extensions)}}
        return result
