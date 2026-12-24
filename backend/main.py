"""简记数据后端（FastAPI：SQLite 存储）

数据层（backend/data.db，首次启动自动建表）：
- users / notebooks / notes / sessions
- 密码哈希由后端计算（PBKDF2-HMAC-SHA256，自描述格式）；密保找回体系 2026-09-20 移除

API（除标注外均需请求头 X-Auth-Token，无效/缺失 → 401 JSON {detail}）：
- GET  /api/health                       健康检查（无鉴权）
- GET  /api/access/hint                  本次访问的加密状态 https / lan / plain（无鉴权，登录页也用）
- GET  /api/auth/policy                  注册方式与「这次注册要不要验证码」（无鉴权，登录页用；Round68）
- GET  /api/auth/captcha                 取一张图片验证码（无鉴权，有频率限制；Round68）
- GET  /api/access/guide                 「访问加密」指引要的实例信息：部署形态 + 管理员名字
- GET  /api/access/addresses             「手机上用」卡片要的局域网地址候选（本机地址打开设置时用）
- POST /api/auth/register                注册（users 为空时允许且 role=admin；否则需 admin token，
                                         或有效的邀请链接；Round68 起管理台可切「需管理员审核 / 自由注册」，
                                         这两档要带验证码，审核档只留申请、由管理员通过后建号）
- POST /api/auth/login                   登录 → {token, user, users, notes}
- POST /api/auth/logout                  登出（删除 token）
- GET  /api/me                           当前用户
- GET  /api/users                        用户列表（admin 全部 / 普通用户仅自己）
- PUT  /api/users/<id>                   修改用户（admin 可改他人；普通用户仅自己，且不能改 role）
- POST /api/auth/change-pass             改密码（需 oldPassHash 匹配）
- DELETE /api/users/<id>                 删除用户（仅 admin；不能删自己/管理员；连带清理该用户数据）
- GET  /api/notes                        笔记全量读取（写入走 POST /api/notes/sync 增量保存；
                                         PUT /api/notes 全量覆盖端点 2026-09-20 移除，POST /api/bootstrap
                                         一次性迁移同日下线）

阶段一新增（2026-09-11，除附件下载外均需 X-Auth-Token）：
- GET  /api/search                       服务端全文搜索（FTS5+中文 bigram；FTS 不可用降级 LIKE）
                                         鉴权：X-Auth-Token 会话 **或** 个人令牌皆可
                                         （令牌写法：X-Access-Token 头，或 Authorization: Bearer；
                                         2026-09-20 修复：MCP search_notes 走令牌调用本端点，原先只认会话必 401）
- GET  /api/trash                        回收站列表（软删笔记，保留 30 天）
- POST /api/trash/<id>/restore           从回收站恢复（笔记本已删则自动归入第一个笔记本）
- DELETE /api/trash/<id>                 彻底删除（连带版本历史）
- POST /api/trash/empty                  清空回收站
- GET  /api/notes/<id>/revisions         版本历史列表（每次保存自动留一版，每篇最多 20 版）
- GET  /api/notes/<id>/revisions/<rid>   某一版本全文
- POST /api/notes/<id>/revisions/<rid>/restore  回滚到某版本（回滚前当前内容也会先存一版）
- POST /api/attachments/<filename>       附件上传（原始字节流，白名单扩展名+图片魔数校验，10MB 上限）
- GET  /api/attachments/usage            附件用量与未引用统计（2026-09-20 阶段1）
- DEL  /api/attachments/unreferenced     清理未被任何笔记引用的附件（含回收站软删笔记的引用保护）
- GET  /attachments/<月份>/<文件>        附件下载（2026-12-22 起须登录且归本人：cookie 或 X-Auth-Token；未登录 401、非本人 404；nosniff）
- GET  /api/public/notes/<token>/attachments/<月份>/<文件>  分享页专用图片地址（分享有效且图片写在该篇正文里才给；带密码的分享须带短效签名 p=<过期>.<签名>）
- GET/PUT /api/ai/config                 AI 服务配置（Key 存服务端；查看脱敏，修改仅 admin；含每用户日限额）
- POST /api/ai/chat                      AI 问答（服务端 FTS 检索 + DeepSeek SSE 流式代理）
- GET/PUT /api/ai/prefs                  保存时 AI 助手偏好（阶段2：自动摘要/标签模式）+ 今日用量

阶段2 新增（2026-09-20，均需 X-Auth-Token 除标注外）：
- GET  /api/notes/<id>/related           相关笔记（按标题 FTS 检索，排除自身，最多 5 篇）
- GET  /api/export/all                   全量导出 zip（笔记 .md 带 frontmatter + 附件）
- GET  /api/open/v1/notebooks            开放 API：笔记本列表（PAT）
- GET  /api/open/v1/tags                 开放 API：标签聚合（PAT）
- POST /mcp                              远程 MCP（Streamable HTTP，官方 SDK 进程内；仅认个人令牌
                                         Authorization: Bearer / X-Access-Token，不读 cookie；见 mcp_http.py）
- AI 频控：每用户每日 chat/assist/自动助手共用计数，上限 config.yaml ai.daily_limit_per_user（0=不限，admin 可经 AI 设置修改），超限 429

"""
import asyncio
import atexit
import base64
import concurrent.futures
import datetime
import hashlib
import heapq
import hmac
import io
import itertools
import json
import logging
import contextlib
import os
import re
import secrets
import queue
import socket
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path
from typing import Optional

import yaml
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.dependencies.utils import get_dependant, solve_dependencies
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt

LOGGER = logging.getLogger("jianji")  # 上游异常等排障信息：进日志，不出 detail（审计 R4 #12）
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from argon2.profiles import RFC_9106_LOW_MEMORY
from importers import ImportFormatError, SAFE_ASSET_EXTS, parse_import, parse_import_path, preview_bundle
import note_edit
import note_guard
from note_guard import tags_of as _tags_of
import server_guard
import textguard
import ai_tasks
import instance_backup_api
import attachment_access
import access_hint
import captcha
import deploy_kind
import registration

# ENEX/DOCX 的 XML 解析防实体攻击（billion laughs）依赖 Python 3.11+ 的 expat 默认加固，
# 不声明兼容下限——低于 3.11 直接拒启（审计 R4：全仓此前无任何版本守卫）。
if sys.version_info < (3, 11):
    raise SystemExit(f"简记后端需要 Python 3.11 及以上（当前 {sys.version.split()[0]}）")

# ==================== 运行目录模型（EXE 打包 P1 冻结适配） ====================
# 开发态：一切就在源码树里（backend/ 与 ../frontend），行为与历史完全一致。
# 冻结态（PyInstaller onedir）：只读资源随 _MEIPASS 走，数据（库/配置/附件/备份/日志）
# 一律落 exe 同目录——升级覆盖程序不动数据，卸载可选保留数据。
FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
RES_DIR = Path(getattr(sys, "_MEIPASS", "")) if FROZEN else APP_DIR

# 默认路径保持 Windows/source 版的历史行为；容器和 NAS 部署可把配置、数据库与
# 运行数据挂载到只在宿主机持久化的目录。三个变量彼此独立，避免为了迁移 config
# 而被迫移动数据库，或把只读程序目录误当作数据盘。
RUNTIME_DIR = Path(os.environ.get("JIANJI_RUNTIME_DIR") or APP_DIR)
DATA_DIR = Path(os.environ.get("JIANJI_DATA_DIR") or (RUNTIME_DIR / "data"))


def _load_app_version() -> str:
    """VERSION is the sole product-version source in dev and packaged builds."""
    candidates = (RES_DIR / "VERSION", APP_DIR / "VERSION", APP_DIR.parent / "VERSION")
    for path in candidates:
        try:
            value = path.read_text(encoding="utf-8").strip()
            if re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?", value):
                return value
        except OSError:
            continue
    return "0.0.0-dev"


APP_VERSION = _load_app_version()
# 结构版本号：init_db 开头会拒「库版本高于程序」（防旧程序写新库），结尾按
# schema_version 差异决定是否补迁移前冷备。审计 R5-L8：这个值此前恒为 1、从未递增，
# 那条护栏形同装饰。1.0.12 之后的结构变更（sessions.token_hash 等）记为 2；
# 3 = 1.0.39：Round51 的 content_source / ai_excluded 两列，连同此前积压未升号的全部结构变更。
# 4 = Round68：注册申请表 registration_requests 与注册 / 取验证码的频率记录表 throttle_attempts。
# ⚠️ 规则：以后每次新增列/表都要 +1，否则护栏继续是纸面的。
# 版本一升，旧版本程序就打不开升级后的库（这是本护栏的目的）：跨版本升级会在动结构之前
# 留一份升级前快照，退回旧版本时把它盖回去（docs/release.md「回滚」）。
DB_SCHEMA_VERSION = 4

CONFIG_PATH = Path(os.environ.get("JIANJI_CONFIG_PATH") or (RUNTIME_DIR / "config.yaml"))
# 默认 <RUNTIME_DIR>/data.db；NOTES_APP_DB 继续兼容既有测试与部署脚本。
DB_PATH = Path(os.environ.get("NOTES_APP_DB") or (RUNTIME_DIR / "data.db"))


def load_config():
    cfg = {}
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
    # 旧版 docs/https.md 的示例把 trusted_proxy / public_host 误写在 server: 块下（代码只读顶层键），
    # 照抄过的部署一直靠「本机来源默认可信」兜底。2026-11 起本机不再默认可信，这里兼容读一次
    # 嵌套写法，免得这些部署升级后来源全变成本机、cookie 丢 Secure 标记。
    server_blk = cfg.get("server") if isinstance(cfg.get("server"), dict) else {}
    return {
        "port": int(os.environ.get("JIANJI_PORT") or cfg.get("port", 8008)),
        # 监听地址：默认 0.0.0.0（装完即局域网可用）；改 127.0.0.1 只本机
        "host": str(os.environ.get("JIANJI_HOST") or cfg.get("host") or "0.0.0.0").strip(),
        # 反代机 IP（可填多个，逗号分隔；IPv6 可带或不带方括号）：只有这些直连来源
        # 可采信 X-Forwarded-For/Proto。留空 = 谁都不信（直连部署的正确默认）；
        # 本机有反代（Caddy/nginx 与简记同机）就填 127.0.0.1。见 docs/https.md
        "trusted_proxy": str(cfg.get("trusted_proxy") or server_blk.get("trusted_proxy") or "").strip(),
        # 个人 AI 服务（用户自带 Key）是否允许填本机回环地址。默认 false——该功能面向
        # 全体用户，放行回环等于允许任何登录用户让服务器替他访问本机上的其他服务
        # （安全专项自查 #5）。局域网内的模型服务不受影响；链路本地/云元数据地址永不放行。
        "ai_personal_allow_private": bool(cfg.get("ai_personal_allow_private", False)),
        # 公网域名（用于 CORS 白名单）；留空则只放行本机与局域网
        "public_host": str(cfg.get("public_host") or server_blk.get("public_host") or "").strip(),
        # 局域网网段前缀（CORS 与登录限速的「可信来源」判定）
        "lan_prefix": str(cfg.get("lan_prefix") or "192.168.").strip(),
        # PBKDF2-HMAC-SHA256 迭代次数（2026-08-22 起口令由后端哈希）
        "pbkdf2_iterations": int(cfg.get("pbkdf2_iterations") or 600000),
        # 阶段一（2026-09-11）：AI 服务端统一配置（Key 只存服务端，用户浏览器不再保管）
        "ai": cfg.get("ai") if isinstance(cfg.get("ai"), dict) else {},
        # 附件存储目录（默认 <APP_DIR>/data/attachments）
        "attachments_dir": str(cfg.get("attachments_dir") or (DATA_DIR / "attachments")),
        # 每用户附件总量上限；0 表示不限。单文件仍受 10MB 上限约束。
        "attachments_quota_mb": max(0, int(cfg.get("attachments_quota_mb", 1024))),
        # 管理员停用的 MCP 工具名列表（空 = 全部启用；tools/list 隐藏 + tools/call 拦截）
        "mcp_disabled_tools": [str(x) for x in (cfg.get("mcp_disabled_tools") or []) if isinstance(x, str) and x.strip()],
        # 注册方式（Round68）：invite 仅邀请（默认，老行为）/ approve 需管理员审核 / open 自由注册。
        # 管理控制台切换时写回本项；认不出的值一律按最严的「仅邀请」处理。
        "registration_mode": registration.normalize_mode(cfg.get("registration_mode")),
    }


def _write_top_level_scalar(key: str, value: str) -> None:
    """Update one top-level YAML scalar while preserving all other settings/comments."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        raise ValueError("invalid config key")
    src = CONFIG_PATH.read_text(encoding="utf-8").splitlines() if CONFIG_PATH.exists() else []
    replacement = f"{key}: {value}"
    out: list[str] = []
    replaced = False
    for line in src:
        if re.match(rf"^{re.escape(key)}\s*:", line):
            if replaced:
                continue
            comment = ""
            marker = line.find(" #")
            if marker >= 0:
                comment = line[marker:]
            out.append(replacement + comment)
            replaced = True
        else:
            out.append(line)
    if not replaced:
        while out and not out[-1].strip():
            out.pop()
        if out:
            out.append("")
        out.append(replacement)
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
    tmp_path.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.replace(tmp_path, CONFIG_PATH)


def _set_listen_host(value: str) -> None:
    if value not in ("127.0.0.1", "0.0.0.0"):
        raise ValueError("listen host must be 127.0.0.1 or 0.0.0.0")
    _write_top_level_scalar("host", value)


CFG = load_config()

# ---------- 会话与登录限速参数（2026-08-22 审计后新增） ----------
SESSION_TTL_MS = 30 * 24 * 3600 * 1000     # 会话 30 天**闲置**过期（M1 起滑动续期：每次使用即重置倒计时）
SESSION_COOKIE = "jianji_session"           # M1：HttpOnly 会话 cookie（浏览器通道不再持有 token）
SESSION_MAX_PER_USER = 10                   # 每用户并发会话上限（登录时 LRU 淘汰更旧的，SiYuan 思路）
SESSION_TOUCH_MS = 5 * 60 * 1000            # last_used 节流写（Outline 同款：防写放大）


def _is_https(request: Request) -> bool:
    # 公网经 Caddy 终结 TLS 走 X-Forwarded-Proto；局域网直连是 http。决定 cookie Secure 位。
    # XFP 只在直连 peer 可信（本机/反代机）时才作数——防外部伪造头把会话 cookie 打成
    # Secure 后在 http 环境失效（或反向降级）。
    peer = (request.client.host if request.client else "") or ""
    if _xff_trusted(peer):
        xfp = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        if xfp == "https":
            return True
    else:
        _warn_if_unregistered_proxy(peer, request)
    return request.url.scheme == "https"


def _set_session_cookie(response: Response, token: str, request: Request) -> None:
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_TTL_MS // 1000,
                        httponly=True, samesite="lax", path="/", secure=_is_https(request))


def _clear_session_cookie(response: Response) -> None:
    response.set_cookie(SESSION_COOKIE, "", max_age=0, httponly=True, samesite="lax", path="/")
LOCK_WINDOW_MS = 10 * 60 * 1000            # 失败计数窗口 10 分钟
LOCK_MAX_PUBLIC = 5                        # 公网来源阈值（与 WMS 看板一致）
LOCK_MAX_TRUSTED = 20                      # 本机/局域网阈值（放宽，避免自己手输错被锁在外面）
LOCK_MAX_PER_IP = 30                        # B1：单 IP 跨账号失败总闸（防分布式换用户名爆破）
_SETUP_CODE_FILE = RUNTIME_DIR / "setup.code"
# 非空库、未登录且没带邀请链接时的注册拒绝文案（说清下一步，不说「未登录」）
INVITE_ONLY_DETAIL = "这台服务器只接受邀请注册：请找管理员要邀请链接，打开链接后再设置用户名和密码"
# Round68：给程序读的错误码放响应头，响应体仍是 {detail: "中文"}——老客户端只读 detail，照旧显示中文；
# 新网页与安卓按这个头分支（「申请已提交、等审核」不能当成失败）。取值见 registration / captcha。
ERR_CODE_HEADER = "X-Jianji-Error-Code"


def coded_error(status: int, code: str, detail: str, headers: dict | None = None) -> HTTPException:
    extra = dict(headers or {})
    extra[ERR_CODE_HEADER] = code
    return HTTPException(status_code=status, detail=detail, headers=extra)


def _throttle_guard(conn, kind: str, ip: str, request: Request) -> None:
    """注册 / 取验证码的频率闸（Round68）：先看这个来源在窗口内是不是已经到上限，没到就记一笔再看一次
    （并发批同时挤进来时，后到的会在「记一笔之后」被拦下——同登录失败锁定的「记录与裁决」顺序）。
    记录先落盘再往下走：之后的注册流程要在同一个连接上 BEGIN IMMEDIATE，不能留着未提交的写。"""
    def _judge(remain: int) -> None:
        if remain > 0:
            raise coded_error(429, "rate_limited", f"操作太频繁，请 {registration.minutes_ceiling(remain)} 分钟后再试",
                              {"Retry-After": str(max(1, remain // 1000))})

    trusted = is_trusted_ip(ip)
    _judge(registration.throttle_state(conn, kind, ip, trusted, now_ms()))
    registration.record_throttle(conn, kind, ip, now_ms())
    conn.commit()
    # 记账后再判一次（并发批同时挤进来时，超出额度的那几条在这里被拦下）。
    # 这一笔自己算在额度内，所以放宽一次：刚好到达上限的那次放行，下一条才拦。
    _judge(registration.throttle_state(conn, kind, ip, trusted, now_ms(), slack=1))


def _pending_setup_code() -> str:
    """首个管理员注册的部署口令（B1，**可选加固 opt-in**）：
    仅当运维预置 backend/setup.code 文件时启用——公网实例可在部署期写入一个随机口令，
    首个管理员注册必须匹配、成功后删除该文件，堵住「部署后到主人注册前」的抢注竞态。
    文件不存在 → 不启用（家用/局域网默认路径，也保证测试与既有部署零影响）。"""
    try:
        if _SETUP_CODE_FILE.exists():
            return _SETUP_CODE_FILE.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    return ""
PBKDF2_ITERATIONS = CFG["pbkdf2_iterations"]  # OWASP 现行推荐 600k；本机实测单次约 159ms

# ---------- 阶段一（2026-09-11）：AI 代理与附件 ----------
AI_CFG = dict(CFG["ai"])   # 可变副本：admin 保存时原地更新（不必重启进程）
AI_CFG_LOCK = threading.Lock()  # ai_config_put 保存段互斥（原地改 + 读改写 config.yaml 均非原子）
ATTACH_DIR = Path(CFG["attachments_dir"])
FTS_AVAILABLE = True  # init_db 里按实际编译能力回写；False 时搜索降级 LIKE 子串

# 2026-10-11 审计：/docs /redoc /openapi.json 未鉴权即暴露全量 API 面（含更新通道、
# 开放 API、内部端点清单），前端/MCP/测试均不依赖——一并关闭（守卫 test_api.TestDocsSurfaceDisabled）。
app = FastAPI(title="简记数据后端", version=APP_VERSION,
              docs_url=None, redoc_url=None, openapi_url=None)


@contextlib.asynccontextmanager
async def _app_lifespan(_app: FastAPI):
    _reset_sse_shutdown()
    try:
        yield
    finally:
        _signal_sse_shutdown()


app.router.lifespan_context = _app_lifespan

# 安全专项自查 #9（2026-11-24）：未登录请求必须在读取请求体**之前**被拒绝。
# FastAPI 的请求处理是「先把整个请求体读完并解析成 JSON，再解鉴权依赖」——未登录的人
# 也能让服务端把 30MB JSON 完整解析一遍（实测 25MB ≈ 120ms 事件循环阻塞），多路并发
# 就能占满事件循环。这里给全部 API 路由换上「鉴权先行」路由类：路由带会话/令牌依赖、
# 且请求体不可忽略时，先只凭 cookie 与请求头把鉴权依赖解一遍，未登录直接 401，
# 请求体一个字节都不读。小请求体（≤32KB）解析代价可忽略，照旧走原流程（零额外开销）。
#
# 鉴权依赖名单（规则 12 收口点）：新增一种「凭请求头/cookie 判身份」的依赖时必须登记，
# 守卫 test_api.TestZZZZZZZC_SecurityFix2026_11 会比对全部路由实际用到的鉴权依赖。
_PREAUTH_DEPENDENCY_NAMES = ("get_current_user", "_user_from_pat", "get_user_session_or_pat")
_AUTH_BEFORE_BODY_LIMIT = 32 * 1024
_PREAUTH_DEPENDANTS: dict[str, object] = {}


def _body_may_be_costly(request: Request) -> bool:
    """请求体是否大到值得先鉴权：声明长度超阈值，或长度未知（chunked 流）的写请求。"""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return False
    length = request.headers.get("content-length")
    if length is None:
        return True
    try:
        return int(length) > _AUTH_BEFORE_BODY_LIMIT
    except ValueError:
        return True


def _preauth_dependant(name: str, path: str):
    """按名缓存鉴权探针：探针函数本身什么都不做，只声明一个鉴权依赖——借 FastAPI 的
    依赖系统按原样（Header 转换、默认值等规则零重复）把它解一遍。"""
    if name not in _PREAUTH_DEPENDANTS:
        auth = globals()[name]

        def probe(user: dict = Depends(auth)) -> dict:
            return user

        _PREAUTH_DEPENDANTS[name] = get_dependant(path=path, call=probe)
    return _PREAUTH_DEPENDANTS[name]


class _AuthBeforeBodyRoute(APIRoute):
    """鉴权先于请求体解析的路由类（说明见 _PREAUTH_DEPENDENCY_NAMES 上方）。
    注意：父类 __init__ 内部就会调 get_route_handler()，所以鉴权依赖名只能在这里现算。"""

    def get_route_handler(self):
        original = super().get_route_handler()
        name = next(
            (getattr(d.call, "__name__", "") for d in self.dependant.dependencies
             if getattr(d.call, "__name__", "") in _PREAUTH_DEPENDENCY_NAMES), None)

        async def auth_before_body(request: Request):
            if name is not None and _body_may_be_costly(request):
                try:
                    await solve_dependencies(
                        request=request, dependant=_preauth_dependant(name, request.url.path),
                        body=None, async_exit_stack=contextlib.AsyncExitStack(),
                        embed_body_fields=False)
                except HTTPException:
                    raise  # 未登录/会话失效：请求体尚未读取，就此拒绝
                except Exception as e:
                    # 预鉴权自身出错不拦请求：放行到原流程，由原流程的鉴权与异常处理定夺
                    _quiet_log(f"鉴权先行预检异常（已回落常规流程）{request.url.path}：{e!r}")
            return await original(request)

        return auth_before_body


app.router.route_class = _AuthBeforeBodyRoute

# 第十三轮·M1b：单服务合并——静态页与 API 同进程同端口（:8008），
# 跨源不复存在，CORS 中间件整体退役（原 ALLOWED_ORIGIN_REGEX 白名单随之作废）。


_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


@app.middleware("http")
async def _csrf_mw(request: Request, call_next):
    # M1：cookie 会话 + CSRF 双保险。SameSite=Lax 已挡绝大多数跨站 POST；再要求
    # 「带会话 cookie 的写操作必须携带 X-Jianji-CSRF: 1」——跨站表单/fetch 无法自定义头
    # （同源前端 api.js 恒带）。头鉴权（X-Auth-Token/X-Access-Token）不受影响：
    # 自定义头本身就不可被跨站表单伪造。
    # 刻意不把 Authorization: Bearer 列为豁免：有的反向代理会给**所有**请求注入该头，
    # 据此跳过校验等于关掉这层保险。开放 API 的 Bearer 客户端不带 cookie，走不到这里；
    # 远程 MCP（/mcp）不在 /api/ 下且只认令牌、不读 cookie。
    if (request.method in _UNSAFE_METHODS and request.url.path.startswith("/api/")
            and not (request.headers.get("X-Auth-Token") or request.headers.get("X-Access-Token"))
            and request.cookies.get(SESSION_COOKIE)):
        if request.headers.get("X-Jianji-CSRF") != "1":
            return JSONResponse(status_code=403, content={"ok": False, "detail": "CSRF 校验失败"})
    return await call_next(request)


# 第十三轮·批1 安全热修：API 请求体上限（P1 内存 DoS——附件端点先 await body() 全量进
# 内存再查 10MB，JSON 端点原本完全无上限）。30MB 覆盖附件 10MB/语音 25MB 的真实上限。
BODY_LIMIT_BYTES = 30 * 1024 * 1024


class BodyLimitASGI:
    """纯 ASGI 中间件（不用 BaseHTTPMiddleware：它无法包装 receive 做流式计数）。
    - 带 Content-Length 且超限 → 413；
    - 无 Content-Length（chunked 长流，事前无从判长）→ 转发时累计字节，超限即切断
      （回 http.disconnect 让上游放弃读体）。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] != "http" or scope["method"] not in _UNSAFE_METHODS
                or not scope.get("path", "").startswith("/api/")
                or scope.get("path", "") in ("/api/import/preview", "/api/import/apply")):
            # 导入端点自带 100MB 流式上限，豁免通用 30MB。
            return await self.app(scope, receive, send)
        cl = next((v for k, v in scope["headers"] if k == b"content-length"), None)
        if cl is not None:
            try:
                n = int(cl)
            except ValueError:
                n = BODY_LIMIT_BYTES + 1  # 非法 CL 按超限处理
            if n > BODY_LIMIT_BYTES:
                return await _respond_413(send)
            return await self.app(scope, receive, send)
        seen = 0

        async def counting_receive():
            nonlocal seen
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > BODY_LIMIT_BYTES:
                    return {"type": "http.disconnect"}
            return msg

        return await self.app(scope, counting_receive, send)


async def _respond_413(send):
    body = b'{"ok":false,"detail":"request body too large"}'
    await send({"type": "http.response.start", "status": 413, "headers": [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


app.add_middleware(BodyLimitASGI)


@app.exception_handler(RequestValidationError)
async def _validation_error_handler(request: Request, exc: RequestValidationError):
    """Pydantic 422 默认返回英文详情并回显原始 input（审计 R4：违反全中文口径+轻度信息反射）。
    客户端只拿字段路径，完整错误进日志供排障。"""
    try:
        first = exc.errors()[0]["loc"]
        loc = ".".join(str(p) for p in first[1:]) or str(first[0])
    except Exception:
        loc = ""
    # R7 审计 D5-001：errors() 含 input 原值（如 {"pass":123456} 的数字形态口令），
    # 全量落 server.log 等于把口令写进日志。只记字段路径 + 错误类型，不记任何输入内容。
    brief = ";".join(
        "{}:{}".format(".".join(str(p) for p in e.get("loc", ())), e.get("type", ""))
        for e in exc.errors())
    LOGGER.info("422 参数校验失败 %s %s：%s", request.method, request.url.path, brief)
    return JSONResponse(status_code=422, content={
        "detail": "请求参数格式不正确" + (f"（字段：{loc}）" if loc else "")})


# CSP：只下发给 HTML 文档。样式保留 'unsafe-inline'（行内 style 属性大量使用）；
# 图片放行外链（笔记正文引用外部图片是既有功能）；M1b 后 API 同源，connect-src 只需 'self'。
_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob: https: http:; media-src 'self' blob:; "
        "connect-src 'self'; font-src 'self'; object-src 'none'; "
        "frame-ancestors 'self'; base-uri 'none'; form-action 'self'")


@app.middleware("http")
async def _cache_headers_mw(request: Request, call_next):
    # 语义自 frontend_server.py（M1b 合并后接管其职责）：
    #  - 页面/脚本 no-cache（必须回源问 304，防旧 index.html 引用已拆分文件）
    #  - API 响应 no-store（JSON 不缓存）
    #  - 附件例外：透传路由自带的 Cache-Control: immutable
    resp = await call_next(request)
    path = request.url.path
    if path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    elif not path.startswith("/attachments/"):
        resp.headers.setdefault("Cache-Control", "no-cache, must-revalidate")
        if "text/html" in (resp.headers.get("content-type") or ""):
            resp.headers["Content-Security-Policy"] = _CSP
    # 公开分享内容已有 HTML meta noindex；响应头再覆盖无 HTML 解析的爬虫和公开 JSON。
    if path == "/share.html" or path.startswith("/api/public/"):
        resp.headers.setdefault("X-Robots-Tag", "noindex, nofollow, noarchive")
    return resp


@app.middleware("http")
async def _security_headers_mw(request: Request, call_next):
    """基础安全响应头（审计 #25）。页面/静态面的 CSP 由 :8008 frontend_server 下发；
    API 全是 JSON 响应，补齐 XFO/Referrer-Policy 两个缺省头即可。"""
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")  # M1b：自 frontend_server 迁入，静态/API 全局生效
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return resp


# ==================== SQLite ====================

def now_ms() -> int:
    return int(time.time() * 1000)


# ---------- 全文检索（阶段一 2026-09-11） ----------
# 中文无空格分词，零依赖下 bigram（相邻双字）是召回与精度的平衡点；
# 与旧前端 chat.js 的 tokenizeText 同思路，FTS5 unicode61 按空格切 token。
def bigram_seg(text) -> str:
    s = str(text or "").lower()
    tokens = [m for m in re.findall(r"[a-z0-9]+", s) if len(m) > 1]
    zh = re.sub(r"[^\u4e00-\u9fa5]", "", s)
    tokens += [zh[i:i + 2] for i in range(len(zh) - 1)]
    return " ".join(tokens)


# 回收站保留天数 / 每篇笔记保留的版本数（阶段一 2026-09-11）
TRASH_TTL_MS = 30 * 24 * 3600 * 1000
REVISIONS_KEEP = 20


def purge_expired_trash(conn):
    """彻底删除回收站里超过 30 天的笔记（连带版本历史）。启动时跑一次即可：
    看门狗每 5 分钟拉起服务，频率足够；运行中到期的那批等下次重启清，无实际影响。"""
    cutoff = now_ms() - TRASH_TTL_MS
    expired = [r["id"] for r in conn.execute(
        "SELECT id FROM notes WHERE deleted_at IS NOT NULL AND deleted_at < ?", (cutoff,)
    ).fetchall()]
    if not expired:
        return 0
    conn.executemany("DELETE FROM note_revisions WHERE note_id = ?", [(i,) for i in expired])
    conn.executemany("DELETE FROM note_vectors WHERE note_id = ?", [(i,) for i in expired])
    # 双向链接一并清（与 _purge_one 对齐；漏清会留下永久孤儿 links 行——审计 #4）
    conn.executemany("DELETE FROM links WHERE note_id = ? OR target_note_id = ?", [(i, i) for i in expired])
    # 分享记录一并清（与 _purge_one 对齐）：笔记都没了，明文令牌不该继续留在库里
    conn.executemany("DELETE FROM shares WHERE note_id = ?", [(i,) for i in expired])
    conn.execute("DELETE FROM notes WHERE deleted_at IS NOT NULL AND deleted_at < ?", (cutoff,))
    conn.commit()
    return len(expired)


def _quiet_log(msg: str) -> None:
    """审计 R5 红线10 收口：「可以失败，不可以无痕」的统一写法。
    失败路径必须落 server.log；日志本身炸了才允许吞（否则又造一个新的静默）。"""
    try:
        LOGGER.warning(msg)
    except Exception:
        pass


def _boot_log(msg: str) -> None:
    """启动/崩溃留痕：windowed exe 没有控制台，DATA_DIR/server.log 是唯一现场。
    （定义必须在 init_db 之前——迁移留痕要用它，而 init_db 在模块导入期就跑。）"""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(DATA_DIR / "server.log", "a", encoding="utf-8") as f:
            f.write(f"[{datetime.datetime.now().isoformat(timespec='seconds')}] {msg}\n")
    except Exception:
        pass


def _schema_stamp(conn) -> int:
    """sqlite_master 的 schema_version：任何真实生效的 DDL 都会让它变大，
    IF NOT EXISTS 的空跑不会。用它做「本轮是否真的改了结构」的判据。"""
    try:
        return int(conn.execute("PRAGMA schema_version").fetchone()[0])
    except Exception:
        return -1


def _backup_before_migration(conn) -> bool:
    """结构升级（ALTER/重建索引）前做一次在线冷备。返回是否备成。
    备份失败不阻断启动 —— 升级本身只加列/加表，兼容旧数据；备份是额外的后悔药。
    ⚠️ 不能用调用方的 conn 直接 backup：conn 手里若压着未提交的写事务（init_db 的
    UPDATE 到 commit 之间），backup 与自家写锁互卡，生产实测整进程挂死在启动。
    先 commit 落账，再从独立只读连接备份；ro 连接带 5s busy 超时，最坏也只是没备成。"""
    try:
        conn.commit()
    except Exception as e:
        _quiet_log(f"迁移前 commit 失败：{e!r}")
    try:
        backup_dir = DATA_DIR / "backup"
        backup_dir.mkdir(parents=True, exist_ok=True)
        # 同一秒内再备一次（连续两条迁移各备一次）另起文件名：备份是唯一的后悔药，不盖前一份
        stem = "pre-migration-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        name, k = stem + ".db", 1
        while (backup_dir / name).exists():
            k += 1
            name = f"{stem}-{k}.db"
        src = sqlite3.connect(Path(DB_PATH).as_uri() + "?mode=ro", uri=True, timeout=5.0)
        dest = sqlite3.connect(str(backup_dir / name))
        with dest:
            src.backup(dest)
        src.close()
        dest.close()
        # 快照是回滚的唯一依据：备完立刻验一遍；坏文件当场删掉并如实报失败（不留一份「看起来在」的坏快照）
        chk = sqlite3.connect(str(backup_dir / name))
        try:
            verdict = chk.execute("PRAGMA quick_check").fetchone()[0]
        finally:
            chk.close()
        if verdict != "ok":
            (backup_dir / name).unlink(missing_ok=True)
            raise RuntimeError(f"快照完整性校验未通过：{verdict}")
        # 审计 R5 红线10：备份是「唯一的后悔药」，没备成必须留痕——旧实现双层 except
        # 全吞，迁移翻车时运维看到的是一个「看起来一切正常」的 server.log。
        _boot_log(f"[MIGRATE] 迁移前冷备完成（完整性校验通过）：{name}")
        return True
    except Exception as e:
        _quiet_log(f"[MIGRATE] 迁移前备份失败（主流程照常）：{e!r}")
        return False


def _matches_tag(raw, parent):
    return any(isinstance(t, str) and (t == parent or t.startswith(parent + "/"))
               for t in _tags_of(raw))


def get_db():
    """每次请求新开连接，用完必须 close。"""
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 10000")  # 并发写等待 10s，避免直接 database is locked
    conn.execute("PRAGMA foreign_keys = ON")
    # FTS5 触发器里会用到 bigram_seg（Python 函数），每个新连接都要注册一次
    conn.create_function("bigram_seg", 1, bigram_seg, deterministic=True)
    # 同一连接有未读完的查询时，SQLite 不允许再次注册同名函数。
    conn.create_function("matches_tag", 2, _matches_tag, deterministic=True)
    return conn


def _sha_secret(token: str) -> str:
    """凭据类字符串（会话令牌等）的库内存储形态：单向摘要，绝不存明文。
    定义必须早于 init_db——迁移段的历史行回填要用它。"""
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def _pat_cred_stamp(salt, pass_hash) -> str:
    """PAT 绑定的凭据指纹（2026-09-30 审计 B6）：本人改密或被管理员重置后此值必变，
    旧 X-Access-Token 随即失效，补上「会话杀得掉、PAT 杀不掉」的吊销盲区。取盐与 PBKDF2
    哈希的单向摘要，不回推口令也不落口令形态。必须定义在 init_db 之前——迁移段的存量回填要用它。"""
    return hashlib.sha256(f"{salt or ''}|{pass_hash or ''}".encode("utf-8")).hexdigest()[:32]


def init_db():
    conn = get_db()
    try:
        # WAL：2026-08-22 审计前是默认的 delete 模式，并发写容易 database is locked。
        # WAL 下读不阻塞写、写不阻塞读，且与后面的在线 .backup 备份兼容。持久属性，设一次即生效。
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
        except sqlite3.Error:
            pass  # 个别文件系统不支持 WAL，退回默认模式也能跑
        # 审计 R5-L7：改表迁移的冷备此前靠逐条手写 `_backup_before_migration(conn)`，
        # 只有 4 条挂了、其余 16 条 ALTER/CREATE 全裸奔。这里以 schema_version 差异为
        # 判据在 init 收尾统一补一次冷备：本轮真有 DDL 生效才备，IF NOT EXISTS 空跑不误报。
        _schema_before = _schema_stamp(conn)
        existing_tables = {str(r["name"]) for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()}
        if "notes" in existing_tables and not {"import_fingerprints", "app_meta"}.issubset(existing_tables):
            _backup_before_migration(conn)
        # Round52（结构版本 3）：库里的结构版本低于本程序 → 本轮会跨版本升级。在动任何结构之前先留一份
        # 完整的升级前快照：旧版本程序拒绝打开「版本号更高」的库，退回旧版本时靠的正是这份快照。
        # 收尾那次冷备来不及——盖版本号的 UPDATE（下方）先于各条 ALTER，收尾时库里的版本号已是新的。
        # 快照没留成（磁盘满等）时收尾照旧再试一次，至少保住数据这层后悔药。
        _upgrade_snapshot_ok = False
        if "app_meta" in existing_tables:
            _old = conn.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()
            try:
                _old_ver = int(_old["value"]) if _old else None
            except (TypeError, ValueError):
                _old_ver = None  # 损坏的版本号由下方的检查报「拒绝继续启动」，这里不重复处理
            if _old_ver is not None and _old_ver < DB_SCHEMA_VERSION:
                _upgrade_snapshot_ok = _backup_before_migration(conn)
                if _upgrade_snapshot_ok:
                    _boot_log(f"[MIGRATE] 结构版本 {_old_ver} → {DB_SCHEMA_VERSION}：升级前快照已留存")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                name TEXT UNIQUE,
                role TEXT,
                obsidian INTEGER,
                salt TEXT,
                pass_hash TEXT,
                security_question TEXT,
                security_answer_hash TEXT,
                created_at INTEGER,
                cred_version INTEGER DEFAULT 1,
                last_login_at INTEGER,
                status TEXT DEFAULT 'active',
                created_by TEXT
            );
            CREATE TABLE IF NOT EXISTS notebooks (
                id TEXT PRIMARY KEY,
                user_id TEXT,
                name TEXT,
                created_at INTEGER,
                ai_excluded INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS notes (
                id TEXT PRIMARY KEY,
                user_id TEXT,
                notebook_id TEXT,
                title TEXT,
                content TEXT,
                tags TEXT,
                title_edited INTEGER,
                obsidian_path TEXT,
                created_at INTEGER,
                updated_at INTEGER,
                deleted_at INTEGER
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id TEXT,
                created_at INTEGER,
                cred_version INTEGER DEFAULT 1,
                user_agent TEXT,
                ip TEXT,
                last_used_at INTEGER,
                sid TEXT
            );
            -- 登录失败计数（2026-08-22 新增）：持久化到库里，服务重启不会把锁定状态清空
            CREATE TABLE IF NOT EXISTS login_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT,
                client_ip TEXT,
                ok INTEGER,
                created_at INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_notes_user ON notes(user_id);
            CREATE INDEX IF NOT EXISTS idx_notebooks_user ON notebooks(user_id);
            CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
            CREATE INDEX IF NOT EXISTS idx_sessions_created ON sessions(created_at);
            CREATE INDEX IF NOT EXISTS idx_login_attempts ON login_attempts(name, created_at);
            -- 版本历史 / 附件（阶段一 2026-09-11）
            CREATE TABLE IF NOT EXISTS note_revisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                note_id TEXT,
                user_id TEXT,
                title TEXT,
                content TEXT,
                tags TEXT,
                created_at INTEGER
            );
            CREATE TABLE IF NOT EXISTS attachments (
                id TEXT PRIMARY KEY,
                user_id TEXT,
                filename TEXT,
                path TEXT,
                size INTEGER,
                mime TEXT,
                created_at INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_revisions_note ON note_revisions(note_id, id);
            CREATE INDEX IF NOT EXISTS idx_attachments_user ON attachments(user_id);
            -- 双向链接 / 分享（阶段二 2026-09-11）
            CREATE TABLE IF NOT EXISTS links (
                note_id TEXT,
                target_note_id TEXT,
                target_title TEXT,
                user_id TEXT
            );
            CREATE TABLE IF NOT EXISTS shares (
                token TEXT PRIMARY KEY,
                note_id TEXT,
                user_id TEXT,
                created_at INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_links_note ON links(note_id);
            CREATE INDEX IF NOT EXISTS idx_links_target ON links(target_note_id);
            CREATE INDEX IF NOT EXISTS idx_shares_note_user ON shares(note_id, user_id);
            -- AI 会话持久化 / PAT / Webhook（阶段三 2026-09-11）
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                user_id TEXT,
                title TEXT,
                created_at INTEGER,
                updated_at INTEGER
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT,
                user_id TEXT,
                role TEXT,
                content TEXT,
                sources TEXT,
                created_at INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_conversations_user ON conversations(user_id, updated_at);
            CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);
            CREATE TABLE IF NOT EXISTS personal_tokens (
                id TEXT PRIMARY KEY,
                user_id TEXT,
                name TEXT,
                token_hash TEXT UNIQUE,
                created_at INTEGER,
                last_used_at INTEGER,
                pass_stamp TEXT,
                scope TEXT,
                expires_at INTEGER,
                notebook_id TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS open_write_log (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                token_id TEXT DEFAULT '',
                token_name TEXT DEFAULT '',
                action TEXT NOT NULL,
                note_id TEXT NOT NULL,
                note_title TEXT DEFAULT '',
                notebook_id TEXT DEFAULT '',
                before_json TEXT DEFAULT '',
                after_updated_at INTEGER,
                undone_at INTEGER,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_open_write_log_user ON open_write_log(user_id, created_at DESC);
            CREATE TABLE IF NOT EXISTS webhooks (
                user_id TEXT PRIMARY KEY,
                url TEXT,
                secret TEXT,
                updated_at INTEGER
            );
            -- 阶段2（2026-09-20）：AI 每用户每日频控计数 + 保存时 AI 助手偏好
            -- M2：审计日志 + 邀请链接
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts INTEGER, actor_id TEXT, actor_name TEXT, action TEXT,
                target_type TEXT, target_id TEXT, detail TEXT, ip TEXT
            );
            CREATE TABLE IF NOT EXISTS invitations (
                id TEXT PRIMARY KEY,
                token TEXT UNIQUE,
                name TEXT,
                role TEXT DEFAULT 'user',
                created_by TEXT,
                created_at INTEGER,
                expires_at INTEGER,
                used_at INTEGER,
                used_by TEXT
            );
            CREATE TABLE IF NOT EXISTS ai_usage (
                user_id TEXT,
                day TEXT,
                count INTEGER,
                PRIMARY KEY (user_id, day)
            );
            CREATE TABLE IF NOT EXISTS ai_prefs (
                user_id TEXT PRIMARY KEY,
                auto_summary INTEGER DEFAULT 0,
                auto_tag_mode TEXT DEFAULT 'suggest',
                daily_limit INTEGER
            );
            -- 导入幂等记录：内容指纹与实际笔记绑定。批量导入中断后重试时，
            -- 已完成文件不会因附件 URL 已替换而再次写入。
            CREATE TABLE IF NOT EXISTS import_fingerprints (
                user_id TEXT,
                fingerprint TEXT,
                note_id TEXT,
                source TEXT,
                created_at INTEGER,
                PRIMARY KEY (user_id, fingerprint)
            );
            CREATE INDEX IF NOT EXISTS idx_import_fingerprints_note
                ON import_fingerprints(note_id);
            CREATE TABLE IF NOT EXISTS app_meta (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )

        schema_row = conn.execute(
            "SELECT value FROM app_meta WHERE key='schema_version'"
        ).fetchone()
        if schema_row:
            try:
                existing_schema = int(schema_row["value"])
            except (TypeError, ValueError) as exc:
                raise RuntimeError("数据库结构版本损坏，拒绝继续启动") from exc
            if existing_schema > DB_SCHEMA_VERSION:
                raise RuntimeError(
                    f"数据库结构版本 {existing_schema} 高于程序支持的 {DB_SCHEMA_VERSION}，拒绝降级启动"
                )
        conn.execute(
            "INSERT INTO app_meta(key,value) VALUES('schema_version',?)"
            " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(DB_SCHEMA_VERSION),),
        )

        # ---- 阶段一升级（2026-09-11）：旧库无感迁移 ----
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(notes)").fetchall()}
        if "deleted_at" not in cols:
            _backup_before_migration(conn)  # 动结构前先在线备份（失败不阻断启动）
            conn.execute("ALTER TABLE notes ADD COLUMN deleted_at INTEGER")
        # 阶段2：AI 自动摘要的落点（元数据列，不参与增量保存的 upsert，不会被覆盖）
        if "ai_summary" not in cols:
            _backup_before_migration(conn)
            conn.execute("ALTER TABLE notes ADD COLUMN ai_summary TEXT")
        # Round44：按用户 AI 每日上限覆盖（ai_prefs.daily_limit：NULL=跟随全局，0=不限，N=N 次）
        pcols = {r["name"] for r in conn.execute("PRAGMA table_info(ai_prefs)").fetchall()}
        if "daily_limit" not in pcols:
            conn.execute("ALTER TABLE ai_prefs ADD COLUMN daily_limit INTEGER")
        # Round45：每用户个人对话上游（自带 Key）。chat_mode='custom' 且 base_url/model
        # 就绪时，问答/动手/改写/摘要/周报/转写整理/模型列表走个人上游；语音/OCR/语义
        # 检索仍用管理员全局配置（共享服务）。取用收口见 _personal_chat_cfg/_chat_cfg_for。
        for _c in ("chat_mode TEXT", "chat_base_url TEXT", "chat_api_key TEXT", "chat_model TEXT"):
            if _c.split()[0] not in pcols:
                conn.execute(f"ALTER TABLE ai_prefs ADD COLUMN {_c}")
        # Round48：个人对话上游协议（openai/anthropic，NULL=跟随 openai 默认）
        if "chat_protocol" not in pcols:
            conn.execute("ALTER TABLE ai_prefs ADD COLUMN chat_protocol TEXT")
        # 第二批功能（2026-09-20）：置顶（元数据列，同上不被 upsert 覆盖）
        if "pinned" not in cols:
            conn.execute("ALTER TABLE notes ADD COLUMN pinned INTEGER")
        # Round51：历史版本「来自哪里」——笔记上记「最近一次写正文的来源」（content_source），
        # 留版本时照抄进 note_revisions.source。NULL = 升级前的旧版本 / 没带客户端标记的
        # 旧客户端，界面如实显示「来源未记录」，不猜。
        # ai_excluded：「不参与 AI」开关（元数据列，同 pinned：不随 upsert 覆盖、不进版本快照）。
        for _c in ("content_source TEXT", "ai_excluded INTEGER NOT NULL DEFAULT 0"):
            if _c.split()[0] not in cols:
                conn.execute(f"ALTER TABLE notes ADD COLUMN {_c}")
        _rev_cols = {r["name"] for r in conn.execute("PRAGMA table_info(note_revisions)").fetchall()}
        if "source" not in _rev_cols:
            conn.execute("ALTER TABLE note_revisions ADD COLUMN source TEXT")
        # Round51：个人 AI 指令（给 AI 的长期要求，只作用于本账号）
        if "custom_instructions" not in pcols:
            conn.execute("ALTER TABLE ai_prefs ADD COLUMN custom_instructions TEXT")
        # 模板片段（第二批：用户级，供编辑器一键插入与每日笔记默认模板）
        conn.execute(
            "CREATE TABLE IF NOT EXISTS templates ("
            " id TEXT PRIMARY KEY, user_id TEXT, name TEXT, content TEXT,"
            " created_at INTEGER, updated_at INTEGER)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_templates_user ON templates(user_id, updated_at)")
        # 第三批：链接预览缓存（OG 元数据，7 天过期重抓）
        conn.execute(
            "CREATE TABLE IF NOT EXISTS link_previews ("
            " url TEXT PRIMARY KEY, title TEXT, description TEXT, image TEXT, fetched_at INTEGER)"
        )
        # 第三批：附件 OCR 文本（上传后后台用视觉模型抽取，进全文搜索）
        acols = {r["name"] for r in conn.execute("PRAGMA table_info(attachments)").fetchall()}
        if "ocr_text" not in acols:
            conn.execute("ALTER TABLE attachments ADD COLUMN ocr_text TEXT")
        # 第四轮优化：obsidian_path 死值清零（同步桥移除后无写入方；幂等，首启后恒 0 行）
        conn.execute("UPDATE notes SET obsidian_path = NULL WHERE obsidian_path IS NOT NULL")
        # 审计 R5-L9：updated_at 为 NULL 的历史行（早期 PUT /api/notes 时代遗留，列可空）
        # 在 sync 的守卫 `notes.updated_at <= excluded.updated_at` 下恒为假 → 那篇笔记
        # 永久判陈旧、无法同步，前端还会整批回脏无限重试。回填一次即自愈（幂等）。
        conn.execute("UPDATE notes SET updated_at = COALESCE(created_at, ?)"
                     " WHERE updated_at IS NULL", (now_ms(),))
        # 第四轮优化：补齐高频查询索引（双链重建按 title、回收站/导出按 notebook+deleted）
        conn.execute("CREATE INDEX IF NOT EXISTS idx_notes_user_title ON notes(user_id, title)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_notes_user_nb ON notes(user_id, notebook_id, deleted_at)")
        # 效率批（2026-09-20）：分享链接有效期（NULL = 永久，兼容存量链接行为不变）
        # 第十三轮·B1：credential_version（改密/禁用一把吊销全部会话）——老库补列并回填 1
        ucols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "cred_version" not in ucols:
            _backup_before_migration(conn)
            conn.execute("ALTER TABLE users ADD COLUMN cred_version INTEGER DEFAULT 1")
        seccols = {r["name"] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
        if "cred_version" not in seccols:
            conn.execute("ALTER TABLE sessions ADD COLUMN cred_version INTEGER DEFAULT 1")
        # 2026-09-30 审计 B6：PAT 曾是吊销盲区——改密 bump cred_version 能杀会话，
        # 却杀不掉攻击者手里的旧 X-Access-Token。这里绑的是**凭据本身**而不是会话版本号：
        # cred_version 也会被「禁用用户」递增，用它绑会让「禁用吊销→重新启用恢复」这条既有
        # 语义变成永久吊销。老库补列后按当前凭据回填，存量令牌不被这次改动误杀。
        patcols = {r["name"] for r in conn.execute("PRAGMA table_info(personal_tokens)").fetchall()}
        if "pass_stamp" not in patcols:
            conn.execute("ALTER TABLE personal_tokens ADD COLUMN pass_stamp TEXT")
            for _u in conn.execute("SELECT id, salt, pass_hash FROM users").fetchall():
                conn.execute("UPDATE personal_tokens SET pass_stamp = ? WHERE user_id = ? AND pass_stamp IS NULL",
                             (_pat_cred_stamp(_u["salt"], _u["pass_hash"]), _u["id"]))
        # Round54：令牌权限。NULL / 'full' = 可读写；'readonly' = 只读。存量令牌不动，按可读写算。
        if "scope" not in patcols:
            conn.execute("ALTER TABLE personal_tokens ADD COLUMN scope TEXT")
        # Round63：令牌有效期（毫秒时间戳；NULL = 长期有效，存量令牌保持不变）。
        if "expires_at" not in patcols:
            conn.execute("ALTER TABLE personal_tokens ADD COLUMN expires_at INTEGER")
        # Round64：令牌笔记本范围授权（空串 = 全部笔记本；非空 = 仅限该笔记本读写）。
        if "notebook_id" not in patcols:
            _backup_before_migration(conn)
            conn.execute("ALTER TABLE personal_tokens ADD COLUMN notebook_id TEXT DEFAULT ''")
        # Round63：笔记本级「不参与 AI」开关（0 = 正常参与，1 = 整本不参与 AI / 开放接口 / 向量）。
        nbcols = {r["name"] for r in conn.execute("PRAGMA table_info(notebooks)").fetchall()}
        if "ai_excluded" not in nbcols:
            _backup_before_migration(conn)
            conn.execute("ALTER TABLE notebooks ADD COLUMN ai_excluded INTEGER DEFAULT 0")
        for _col, _ddl in (("user_agent", "TEXT"), ("ip", "TEXT"), ("last_used_at", "INTEGER"),
                           # 审计 R5-F8：会话令牌改为「只存 SHA-256 摘要」。备份文件会离机
                           # 同步到 NAS，库里留明文令牌等于「谁拿到备份谁就能冒充全部活跃会话」
                           # ——PAT 已经哈希化，sessions 是最后一块同类残留。
                           ("token_hash", "TEXT")):
            if _col not in seccols:
                conn.execute("ALTER TABLE sessions ADD COLUMN " + _col + " " + _ddl)
        # R7 审计 D6-001：回填与唯一索引改按「数据状态」判据重跑，不挂在「本次刚补列」上——
        # ALTER 是 DDL 即时落盘，回填 UPDATE 属其后的 DML 事务；老库升级若在两步之间崩溃，
        # 旧判据（列不存在才跑）下次启动恒假 → 回填永久跳过：存量会话 token_hash 恒 NULL
        # 全体 401、唯一索引永不创建。现在：凡有 NULL 行就按原 token 重填（逐行幂等——
        # 回填与改写占位 token 在同一条 UPDATE 里原子完成，残行必仍是原 token）；索引等
        # 零残留后创建。
        # ⚠️ 代价如实说明：升级后那一次重启会让所有已登录会话需要重新登录一次——
        # 库里不再有可提取的凭据，这条安全收益就是要付的价钱。
        _sec_cols_now = {r["name"] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
        if "token_hash" in _sec_cols_now:
            for _r in conn.execute("SELECT token FROM sessions WHERE token_hash IS NULL").fetchall():
                conn.execute("UPDATE sessions SET token_hash = ?, token = ? WHERE token = ?",
                             (_sha_secret(_r["token"]), secrets.token_hex(16), _r["token"]))
            _hash_nulls = conn.execute(
                "SELECT COUNT(*) AS c FROM sessions WHERE token_hash IS NULL").fetchone()["c"]
            if _hash_nulls == 0:
                conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sessions_token_hash ON sessions(token_hash)")
        if "last_login_at" not in ucols:
            conn.execute("ALTER TABLE users ADD COLUMN last_login_at INTEGER")
        if "status" not in ucols:
            conn.execute("ALTER TABLE users ADD COLUMN status TEXT DEFAULT 'active'")
        if "created_by" not in ucols:
            conn.execute("ALTER TABLE users ADD COLUMN created_by TEXT")
        if "ai_enabled" not in ucols:
            # Round36：按用户 AI 授权（1=开通默认；管理员恒放行）。与日限额正交：
            # 开关管「允许谁用」，限额管「能用多少」。
            conn.execute("ALTER TABLE users ADD COLUMN ai_enabled INTEGER DEFAULT 1")
        if "display_name" not in ucols:
            # Round41：登录名/显示名分离——登录名（name）是凭据一半（仅管理员可改），
            # display_name 是任何人可自由改的昵称层；NULL=未设置，读时回退登录名。
            conn.execute("ALTER TABLE users ADD COLUMN display_name TEXT")
        if "sid" not in seccols:
            conn.execute("ALTER TABLE sessions ADD COLUMN sid TEXT")
        for _r in conn.execute("SELECT token FROM sessions WHERE sid IS NULL OR sid = ''").fetchall():
            conn.execute("UPDATE sessions SET sid = ? WHERE token = ?", (uuid.uuid4().hex, _r["token"]))
        scols = {r["name"] for r in conn.execute("PRAGMA table_info(shares)").fetchall()}
        if "expires_at" not in scols:
            conn.execute("ALTER TABLE shares ADD COLUMN expires_at INTEGER")
        # 批2-B：分享访问密码（可选）+ 浏览量计数
        if "pass_hash" not in scols:
            conn.execute("ALTER TABLE shares ADD COLUMN pass_hash TEXT")
        if "salt" not in scols:
            conn.execute("ALTER TABLE shares ADD COLUMN salt TEXT")
        if "views" not in scols:
            conn.execute("ALTER TABLE shares ADD COLUMN views INTEGER NOT NULL DEFAULT 0")
        # R7 审计 D6-002：shares 的 (note_id, user_id) 补库级唯一约束——此前并发「生成
        # 分享链接」可为一篇笔记发出两个都有效的 token（应用层查重无事务兜底）。老库先
        # 去重（同键保留最早一条），再补唯一索引；仅在索引缺失时执行一次，之后空跑零写入。
        _has_uq_shares = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name='uq_shares_note_user'"
        ).fetchone()
        if not _has_uq_shares:
            conn.execute(
                "DELETE FROM shares WHERE rowid NOT IN"
                " (SELECT MIN(rowid) FROM shares GROUP BY note_id, user_id)"
            )
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_shares_note_user ON shares(note_id, user_id)")
        # 对话归档标志（Round65：0=正常，1=已归档；向后兼容既有会话）
        conv_cols = {r[1] for r in conn.execute("PRAGMA table_info(conversations)").fetchall()}
        if "archived" not in conv_cols:
            conn.execute("ALTER TABLE conversations ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
        # 效率批：AI 自动周报去重表——每个用户每个 ISO 周只生成一篇
        conn.execute(
            "CREATE TABLE IF NOT EXISTS weekly_reports ("
            " week TEXT, user_id TEXT, note_id TEXT, created_at INTEGER,"
            " PRIMARY KEY(week, user_id))"
        )
        # 第四批：笔记向量（混合语义检索；BLOB 存 float32，纯 Python 余弦线扫——
        # 个人规模（数千篇）单查 <100ms，不值得为 sqlite-vec 引原生扩展依赖）
        conn.execute(
            "CREATE TABLE IF NOT EXISTS note_vectors ("
            " note_id TEXT PRIMARY KEY, user_id TEXT, dim INTEGER, vec BLOB,"
            " model TEXT, updated_at INTEGER)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_note_vectors_user ON note_vectors(user_id)")
        # Round44：AI 动手模式操作日志——提案执行时的前状态快照（整批同 batch_id），
        # 供「撤销整批」一键还原；reverted_at 非空 = 该条已撤销。
        conn.execute(
            "CREATE TABLE IF NOT EXISTS agent_ops ("
            " id TEXT PRIMARY KEY, user_id TEXT NOT NULL, batch_id TEXT NOT NULL,"
            " op TEXT NOT NULL, args_json TEXT NOT NULL, before_json TEXT NOT NULL,"
            " created_at INTEGER NOT NULL, reverted_at INTEGER)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_agent_ops_batch ON agent_ops(user_id, batch_id)")
        # Round62：AI 定时任务与运行记录表（外键级联，幂等建表）
        ai_tasks.install_schema(conn)
        # Round68：注册申请 + 注册 / 取验证码的频率记录（幂等建表）
        registration.install_schema(conn)
        # FTS5 全文索引：索引同步全靠触发器（新增/修改/删除路径自动覆盖，调用方无需记得维护）。
        # notes 是 TEXT 主键的普通 rowid 表，触发器里用 new.rowid/old.rowid 对齐两边。
        fts_ok = True
        try:
            conn.executescript(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
                    title_seg, body_seg, tokenize='unicode61'
                );
                CREATE TRIGGER IF NOT EXISTS notes_fts_ai AFTER INSERT ON notes BEGIN
                    INSERT INTO notes_fts(rowid, title_seg, body_seg)
                    VALUES (new.rowid, bigram_seg(new.title), bigram_seg(new.content));
                END;
                CREATE TRIGGER IF NOT EXISTS notes_fts_ad AFTER DELETE ON notes BEGIN
                    DELETE FROM notes_fts WHERE rowid = old.rowid;
                END;
                CREATE TRIGGER IF NOT EXISTS notes_fts_au AFTER UPDATE ON notes BEGIN
                    DELETE FROM notes_fts WHERE rowid = old.rowid;
                    INSERT INTO notes_fts(rowid, title_seg, body_seg)
                    VALUES (new.rowid, bigram_seg(new.title), bigram_seg(new.content));
                END;
                """
            )
            # 触发器可能是后补的：两边行数对不上（历史行没进索引）→ 全量重建一次兜底
            n_notes = conn.execute("SELECT COUNT(*) AS c FROM notes").fetchone()["c"]
            n_fts = conn.execute("SELECT COUNT(*) AS c FROM notes_fts").fetchone()["c"]
            # 只比行数检不出「行数相等但 rowid 错位」（外部 VACUUM 可重排 rowid 表，
            # 搜索结果会静默错乱——审计 Low）：补一个按 rowid 对齐的缺口计数
            n_missing = conn.execute(
                "SELECT COUNT(*) AS c FROM notes n LEFT JOIN notes_fts f ON f.rowid = n.rowid"
                " WHERE f.rowid IS NULL"
            ).fetchone()["c"]
            if n_notes != n_fts or n_missing:
                conn.execute("DELETE FROM notes_fts")
                conn.execute(
                    "INSERT INTO notes_fts(rowid, title_seg, body_seg)"
                    " SELECT rowid, bigram_seg(title), bigram_seg(content) FROM notes"
                )
        except sqlite3.Error:
            fts_ok = False  # 个别 SQLite 编译不带 FTS5：搜索端点自动降级 LIKE 子串
        globals()["FTS_AVAILABLE"] = fts_ok
        conn.commit()
        # 审计 R5-L7 收尾判据：schema_version 变了说明本轮真有 DDL 生效（IF NOT EXISTS
        # 空跑不会动它），补一次冷备并留痕。取舍：这个备份点在本轮 ALTER 之后、启动数据清理
        # 之前，结构已是新版但数据一行未少。Round52 起跨版本升级的快照已在动结构前留过
        # （见 init_db 开头），这里只管「版本号没变但结构变了」的迁移，和前面没备成的补救。
        if _schema_stamp(conn) != _schema_before:
            if _upgrade_snapshot_ok:
                _boot_log("[MIGRATE] 跨版本结构升级生效（升级前快照已在动结构前留存）")
            else:
                _backup_before_migration(conn)
                _boot_log("[MIGRATE] 本轮结构升级生效，已补做一次迁移前冷备")
        # 启动即清理：过期会话 + 过老的失败记录（此前 sessions 只增不减）
        cutoff = now_ms() - SESSION_TTL_MS
        conn.execute("DELETE FROM sessions WHERE COALESCE(last_used_at, created_at, 0) < ?", (cutoff,))
        conn.execute("DELETE FROM login_attempts WHERE created_at < ?", (now_ms() - 7 * 24 * 3600 * 1000,))
        # Round68：进程重启后内存里的验证码已清空，过老的频率记录与到期申请顺手一并清掉
        _reg_purged = registration.purge(conn, now_ms())
        if any(_reg_purged.values()):
            _boot_log("[PURGE] 启动清理（注册申请 / 频率记录）：" + " ".join(f"{k}={v}" for k, v in _reg_purged.items() if v))
        conn.commit()
        # 回收站到期彻底删除（阶段一）：与上面同一次启动清理里顺带跑
        purge_expired_trash(conn)
    finally:
        conn.close()


init_db()


# ---- 效率批（2026-09-20）：数据版本号 + SSE 实时刷新 ----
# 任何笔记写操作 _touch() 一次；/api/events 用 Condition 让所有长连接立刻收到新版本号，
# 前端对比本地版本不一致才拉全量刷新（拉数据仍走既有 GET，事件通道里绝不含笔记内容）。
_DATA_LOCK = threading.Lock()
_DATA_COND = threading.Condition(_DATA_LOCK)
_DATA_VERSION = 1


def _touch():
    """笔记数据发生变化的端点在 commit 后调用：版本 +1 并唤醒所有 SSE 连接。
    返回本次递增后的版本号——调用方把它带回给发起写入的客户端，
    前端对齐 SSE 基线后即可静音自己的保存回声（否则 iPhone PWA 上回声触发的
    全量刷新会重建编辑器挤掉输入焦点，iOS 不允许非手势 focus 唤起键盘）。"""
    global _DATA_VERSION
    with _DATA_COND:
        _DATA_VERSION += 1
        _DATA_COND.notify_all()
        return _DATA_VERSION


def _data_version() -> int:
    with _DATA_LOCK:
        return _DATA_VERSION


_SHARE_FAIL = {}          # "token|ip" 与 "share|token"（不分来源的每令牌总闸） -> [失败次数, 首次失败 ms]
_SHARE_FAIL_MAX = 10
_SHARE_FAIL_TOKEN_MAX = 30
_SHARE_FAIL_WINDOW_MS = 10 * 60 * 1000


def purge_stale_rows(conn):
    """每小时清理不再参与业务判断的历史行与孤儿关系。"""
    now = now_ms()
    day_ms = 24 * 3600 * 1000
    conn.execute("DELETE FROM shares WHERE expires_at IS NOT NULL AND expires_at < ?", (now,))
    conn.execute("DELETE FROM shares WHERE note_id NOT IN (SELECT id FROM notes)")
    conn.execute("DELETE FROM login_attempts WHERE created_at < ?", (now - 7 * 24 * 3600 * 1000,))
    conn.execute("DELETE FROM sessions WHERE COALESCE(last_used_at, created_at, 0) < ?",
                 (now - SESSION_TTL_MS,))
    # 管理页仍可回看近期失效邀请；过期或已使用满 30 天后删除。
    conn.execute(
        "DELETE FROM invitations WHERE"
        " (used_at IS NOT NULL AND used_at < ?) OR"
        " (used_at IS NULL AND expires_at IS NOT NULL AND expires_at < ?)",
        (now - 30 * day_ms, now - 30 * day_ms),
    )
    # 每日额度只依赖今天；保留 90 天足够排查近期用量。
    ai_cutoff = (datetime.datetime.now() - datetime.timedelta(days=90)).strftime("%Y-%m-%d")
    conn.execute("DELETE FROM ai_usage WHERE day < ?", (ai_cutoff,))
    # 链接预览缓存与 LP_CACHE_MS（7 天）同期：超期行即无业务价值（命中时本来就会重抓）。
    # IFNULL 兜底历史上可能存在的 fetched_at 为 NULL 的行，避免永不清除（2026-09-28 审计 L7）。
    conn.execute("DELETE FROM link_previews WHERE IFNULL(fetched_at, 0) < ?",
                 (now - 7 * day_ms,))
    # Round68：到期的注册申请（没人处理的、被拒后过展示期的）与过老的注册频率记录
    registration.purge(conn, now)
    # 导入指纹、向量与周报索引只要目标笔记已彻底删除，就不再有业务价值。
    conn.execute("DELETE FROM import_fingerprints WHERE note_id NOT IN (SELECT id FROM notes)")
    conn.execute("DELETE FROM note_vectors WHERE note_id NOT IN (SELECT id FROM notes)")
    conn.execute("DELETE FROM weekly_reports WHERE note_id NOT IN (SELECT id FROM notes)")
    # 审计记录保留一年，避免长期运行后无限增长。
    conn.execute("DELETE FROM audit_log WHERE ts IS NOT NULL AND ts < ?", (now - 365 * day_ms,))
    # 审计 R5-M4 孤儿收口补全：「不加外键、靠定时自检收口」这一决策此前只在部分表兑现。
    # 删除链的窗口型孤儿（purge 与用户删除之间）与 delete_user 未覆盖的个人配置都在这儿兜底。
    orphan_counts = {}
    for _label, _sql in (
        ("note_revisions", "DELETE FROM note_revisions WHERE note_id NOT IN (SELECT id FROM notes)"),
        ("links", "DELETE FROM links WHERE note_id NOT IN (SELECT id FROM notes)"
                   " OR user_id NOT IN (SELECT id FROM users)"),
        ("templates", "DELETE FROM templates WHERE user_id NOT IN (SELECT id FROM users)"),
        ("ai_prefs", "DELETE FROM ai_prefs WHERE user_id NOT IN (SELECT id FROM users)"),
        ("conversations", "DELETE FROM conversations WHERE user_id NOT IN (SELECT id FROM users)"),
        ("messages", "DELETE FROM messages WHERE user_id NOT IN (SELECT id FROM users)"
                     " OR conversation_id NOT IN (SELECT id FROM conversations)"),
        ("weekly_reports", "DELETE FROM weekly_reports WHERE user_id NOT IN (SELECT id FROM users)"),
        ("agent_ops", "DELETE FROM agent_ops WHERE user_id NOT IN (SELECT id FROM users)"),
        ("open_write_log", "DELETE FROM open_write_log WHERE user_id NOT IN (SELECT id FROM users)"),
        ("ai_tasks", "DELETE FROM ai_tasks WHERE user_id NOT IN (SELECT id FROM users)"),
        ("ai_task_runs", "DELETE FROM ai_task_runs WHERE task_id NOT IN (SELECT id FROM ai_tasks)"),
    ):
        orphan_counts[_label] = conn.execute(_sql).rowcount
    # 分享口令失败计数是进程内字典，只被再次查询时惰性过期；不周期清扫会随爆破尝试单调增内存
    for _k in [k for k, v in list(_SHARE_FAIL.items()) if now_ms() - v[1] > _SHARE_FAIL_WINDOW_MS]:
        _SHARE_FAIL.pop(_k, None)
    # 红线10：清理结果必须对外可见。孤儿计数非零即落日志——非零意味着别处删除链漏了收口。
    _notable = {k: v for k, v in orphan_counts.items() if v}
    if _notable:
        _summary = " ".join(f"{k}={v}" for k, v in _notable.items())
        _boot_log("[PURGE] 孤儿收口清理：" + _summary)
        # P1-B 定案：不引入外键约束（SQLite 无 ALTER ADD CONSTRAINT，真加得连带 FTS 触发器
        # 重建整表，风险与「删除窗口瞬时孤儿」的收益不成比例），改由本自检每小时收口。
        # 结果必须「无需登录服务器看 server.log 就能看到」——写进 audit_log，管理台审计视图
        # 已有此入口（红线⑩：状态对外可见）。只在真有孤儿时记，零孤儿不打扰（无告警即正常）。
        audit(conn, {"id": "", "name": "系统自检"}, "db.orphan_purge", "database", "",
              "孤儿行已收口清理：" + _summary + "（非零=某删除链漏收口，见 tools 自检）")
    # 必须自己 commit：调用方（每小时线程）finally 里直接 close，未提交事务会被回滚——
    # 此前漏了这行，三条 DELETE 每小时全被白跑（审计 #2）
    conn.commit()
    return orphan_counts


def _start_periodic_purge():
    """每小时清一次过期回收站 + 只增不减排的行（2026-09-20 阶段1/第四轮）。

    原设计只在启动时清一次——注释当时的假设是「看门狗每 5 分钟拉起服务」，但实际
    看门狗只在服务**挂掉**时才拉起，uvicorn 常驻运行几个月不重启，期间到期的笔记
    会一直躺在库里。守护线程失败静默重试（下个小时再清），不影响主服务。"""
    def loop():
        while True:
            time.sleep(3600)
            try:
                conn = get_db()
                try:
                    n_trash = purge_expired_trash(conn)
                    purge_stale_rows(conn)
                    _boot_log(f"[PURGE] 定时清理完成：回收站到期 {n_trash} 篇")
                finally:
                    conn.close()
            except Exception as e:
                # 2026-09-30 审计 B12：这里曾是 `except: pass`，回收站清理连着失败几个月
                # 也毫无痕迹（备份/周报都有自己的 log，唯独它没有）。
                _boot_log(f"[PURGE] 定时清理失败：{e}")
    threading.Thread(target=loop, daemon=True, name="trash-purger").start()


_start_periodic_purge()


# ==================== 来源判定 / 登录限速 ====================

def _norm_host(host: str) -> str:
    """来源地址归一：去 IPv6 方括号、转小写、IPv4 映射地址（::ffff:a.b.c.d）还原成 IPv4
    ——监听双栈 '::' 时回环连接在 request.client.host 里正是 ::ffff:127.0.0.1 的形态。"""
    h = str(host or "").strip().lower().strip("[]")
    if h.startswith("::ffff:"):
        h = h[7:]
    return h


def _xff_trusted(peer: str) -> bool:
    """直连来源是否可采信 X-Forwarded-*：仅当管理员在 config.yaml 的 trusted_proxy 里
    **显式登记**了它（可填多个，逗号分隔；本机反代就填 127.0.0.1）。

    安全专项自查 #8（2026-11-24）：此前 127.0.0.1 / ::1 无条件可信。经本机隧道或端口
    转发（ssh -R、frp、netsh portproxy 等——它们原样透传请求头、不会覆盖 XFF）暴露到
    公网时，外部请求的直连来源恰好就是回环，攻击者每次猜密码自带一个伪造的
    X-Forwarded-For，就能无限轮换「来源 IP」，永远凑不满登录锁定。改成显式登记后，
    没有反代的部署（含经隧道暴露的）默认谁都不信；确有同机反代的部署填一行配置即恢复。"""
    p = _norm_host(peer)
    return bool(p) and p in {_norm_host(x) for x in str(CFG["trusted_proxy"]).split(",") if x.strip()}


_UNREGISTERED_PROXY_WARNED = False


def _warn_if_unregistered_proxy(peer: str, request: Request) -> None:
    """本机来源带着 X-Forwarded-* 却没在 trusted_proxy 里登记：多半是同机反向代理而管理员
    没配（或照抄了旧文档的嵌套写法）。功能照常，但来源都会记成本机、cookie 不带 Secure、
    登录锁定按「全体共用」算——在日志里提示一次，不改变任何判定。"""
    global _UNREGISTERED_PROXY_WARNED
    if _UNREGISTERED_PROXY_WARNED or _norm_host(peer) not in ("127.0.0.1", "::1"):
        return
    if request.headers.get("X-Forwarded-For") or request.headers.get("X-Forwarded-Proto"):
        _UNREGISTERED_PROXY_WARNED = True
        LOGGER.warning(
            "检测到来自本机的请求带有 X-Forwarded-For/Proto，但 config.yaml 的 trusted_proxy "
            "没有登记本机——若有反向代理与简记同机，请把 trusted_proxy 设为 \"127.0.0.1\""
            "（须是顶层键），否则所有经代理访问的用户都会被当成同一个来源。")


def client_ip(request: Request) -> str:
    """取真实客户端 IP。

    公网请求经 Caddy 反代进来，uvicorn 看到的 peer 永远是反代机 —— 若直接用它判定
    「可信来源」，公网爆破会被误判成局域网而拿到宽松阈值。因此：**仅当直连 peer 可信
    （已在 trusted_proxy 登记）时才采信 X-Forwarded-For**，避免 XFF 被外部伪造。
    """
    peer = (request.client.host if request.client else "") or ""
    if _xff_trusted(peer):
        # R6 审计 P2：取**末**元素。XFF 是追加链，首元素恰是客户端可任意伪造的那一跳；
        # 旧写法把限速键变成可轮换值——公网爆破者每次换一个伪造 IP 即可重置
        # (用户名, IP) 锁与单 IP 总闸，还能顺手把 is_trusted_ip 判成真拿宽松阈值。
        # 末元素是「可信直连 peer 追加/覆盖的那一跳」，peer 覆盖式写单元素时结果不变。
        xff = (request.headers.get("X-Forwarded-For") or "").split(",")[-1].strip()
        if _looks_like_ip(xff):  # 反代写了 unknown/垃圾值时回落直连来源，不拿脏值当限速键
            return xff
    else:
        _warn_if_unregistered_proxy(peer, request)
    return peer


def _looks_like_ip(value: str) -> bool:
    import ipaddress
    try:
        ipaddress.ip_address(str(value or "").strip().strip("[]"))
    except ValueError:
        return False
    return True


def is_trusted_ip(ip: str) -> bool:
    """本机或局域网 → 可信来源（登录失败阈值放宽）。"""
    return ip in ("127.0.0.1", "::1", "") or ip.startswith(CFG["lan_prefix"])


def lock_limit_for(ip: str) -> int:
    return LOCK_MAX_TRUSTED if is_trusted_ip(ip) else LOCK_MAX_PUBLIC


def _window_lock(conn, where_sql, args, limit):
    """通用窗口锁定：返回剩余锁定毫秒（0=未锁）。锚定窗口内最早一次失败，
    锁定期内续错不顺延窗口（审计 #21 修复保留）。"""
    since = now_ms() - LOCK_WINDOW_MS
    row = conn.execute(
        f"SELECT COUNT(*) AS c, MIN(created_at) AS first_at FROM login_attempts"
        f" WHERE {where_sql} AND ok = 0 AND created_at >= ?",
        (*args, since),
    ).fetchone()
    if not row or int(row["c"] or 0) < limit:
        return 0
    return max(0, int(row["first_at"] or 0) + LOCK_WINDOW_MS - now_ms())


def lock_state(conn, name: str, ip: str, limit: int) -> int:
    """B1：账号维度锁定改按 **(用户名, 来源IP)** 组合——旧「纯按用户名」可被
    攻击者对任意已知账号刷错密码把真主锁在门外（DoS，旧注释自认）。改组合后，
    攻击者从自己 IP 无法消耗受害者账号的锁定额度；另设**每 IP** 独立阈值，
    挡住单 IP 跨账号爆破。取两者剩余锁定的最大值。"""
    acct = _window_lock(conn, "name = ? AND client_ip = ?", (name, ip), limit)
    per_ip = _window_lock(conn, "client_ip = ?", (ip,), LOCK_MAX_PER_IP)
    return max(acct, per_ip)


def record_attempt(conn, name: str, ip: str, ok: bool):
    conn.execute(
        "INSERT INTO login_attempts (name, client_ip, ok, created_at) VALUES (?,?,?,?)",
        (name, ip, 1 if ok else 0, now_ms()),
    )
    if ok:
        # 登录成功清零该 (账号, IP) 组合的失败计数，避免「偶尔输错累积到锁定」
        conn.execute("DELETE FROM login_attempts WHERE name = ? AND client_ip = ? AND ok = 0", (name, ip))


# ==================== 行 → API 字典（DB 下划线 → 前端驼峰） ====================

def row_to_user(r) -> dict:
    """DB 行 → 下发给前端的用户对象。

    2026-08-22：**不再下发 salt / passHash / securityAnswerHash**。
    此前登录响应、/api/me、/api/users（admin 拿的是全部用户）都会带上这些字段，
    而前端一处都不用（口令与密保校验已全部在后端）。少下发就少一条泄漏路径。
    2026-09-20：密保问题字段随密保找回体系移除，一并停发。
    """
    return {
        "id": r["id"],
        "name": r["name"],
        "role": r["role"],
        "createdAt": r["created_at"],
        "status": ((r["status"] if "status" in r.keys() else None) or "active"),
        "lastLoginAt": (r["last_login_at"] if "last_login_at" in r.keys() else None),
        # Round41：显示名（可空；NULL=未设置，前端 displayNameOf 回退登录名）
        "displayName": (r["display_name"] if "display_name" in r.keys() else None),
        # Round36：按用户 AI 授权（管理员恒真——后端门在 is_admin 时短路放行）
        "aiEnabled": bool(r["ai_enabled"] if "ai_enabled" in r.keys() else 1) or r["role"] == "admin",
    }


def row_to_notebook(r) -> dict:
    return {
        "id": r["id"],
        "userId": r["user_id"],
        "name": r["name"],
        "createdAt": r["created_at"],
        "aiExcluded": bool(r["ai_excluded"]) if "ai_excluded" in r.keys() else False,
    }


def row_to_note(r) -> dict:
    tags = _tags_of(r["tags"])
    return {
        "id": r["id"],
        "userId": r["user_id"],
        "notebookId": r["notebook_id"],
        "title": r["title"],
        "content": r["content"],
        "tags": tags,
        "titleEdited": r["title_edited"],
        "createdAt": r["created_at"],
        "updatedAt": r["updated_at"],
        "aiSummary": r["ai_summary"] if "ai_summary" in r.keys() else "",
        "pinned": bool(r["pinned"]) if "pinned" in r.keys() else False,
        # Round51：不参与 AI / 最近一次写正文的来源（个别 SELECT 只取固定列，取不到就按默认值）
        "aiExcluded": bool(r["ai_excluded"]) if "ai_excluded" in r.keys() else False,
        "contentSource": r["content_source"] if "content_source" in r.keys() else None,
    }


# ---- 笔记正文来源（Round51：历史版本「来自哪里」）----
# 每一处写正文的地方都必须同时写 content_source（取值只许用下面的常量）。新增写入点若漏写，
# 会被 test_api.TestRound51HistorySource.test_zz_every_content_write_stamps_source 的源码扫描拦下。
# 名称只在这里定义一份：接口同时回 source（码）与 sourceText（给用户看的名称），各端不各译一遍。
NOTE_SRC_WEB = "web"            # 网页端
NOTE_SRC_ANDROID = "android"    # 安卓端
NOTE_SRC_IMPORT = "import"      # 导入中心
NOTE_SRC_AI = "ai"              # AI 助手（动手整理 / AI 新建 / 周报）
NOTE_SRC_API = "api"            # 外部应用（开放接口 / MCP / 快捷指令）
NOTE_SRC_ROLLBACK = "rollback"  # 回滚历史版本 / 撤销 AI 操作
NOTE_SOURCE_LABELS = {
    NOTE_SRC_WEB: "网页端", NOTE_SRC_ANDROID: "安卓端", NOTE_SRC_IMPORT: "导入",
    NOTE_SRC_AI: "AI 助手", NOTE_SRC_API: "外部应用", NOTE_SRC_ROLLBACK: "回滚",
}


def note_source_text(code) -> str:
    """来源码 → 给用户看的名称；未知/未记录回空串。"""
    return NOTE_SOURCE_LABELS.get(str(code or "").strip(), "")


# 同步请求的客户端标记 → 来源码。没带 / 不认识 = None（来源未记录，不猜）。
_SYNC_CLIENT_SOURCE = {"web": NOTE_SRC_WEB, "android": NOTE_SRC_ANDROID}


def _sync_client_source(client) -> str | None:
    return _SYNC_CLIENT_SOURCE.get(str(client or "").strip().lower())


# ==================== 鉴权（X-Auth-Token，数据 API 专用） ====================

def resolve_session(conn, token: str):
    """token → users 行；无效或已过期返回 None。

    2026-08-22 审计前 sessions 有 created_at 却从不校验 → token 永久有效。
    所有 token 查询都必须走这里，避免哪天又漏一处（收口成单一入口）。
    """
    if not token:
        return None
    now = now_ms()
    cutoff = now - SESSION_TTL_MS
    # M1 滑动续期：有效期锚点从 created_at 改为「最后使用时间」（闲置满 30 天才失效）
    row = conn.execute(
        "SELECT u.*, s.created_at AS session_created_at, s.last_used_at AS session_last_used_at"
        " FROM sessions s JOIN users u ON u.id = s.user_id"
        # 审计 R5-F8：按摘要查，库里不再出现可比对的明文会话令牌
        " WHERE s.token_hash = ? AND COALESCE(s.last_used_at, s.created_at) IS NOT NULL"
        "   AND COALESCE(s.last_used_at, s.created_at) >= ?"
        "   AND s.cred_version = u.cred_version",  # B1：改密/禁用 bump cred_version → 旧会话即刻失效
        (_sha_secret(token), cutoff),
    ).fetchone()
    if row is None:
        conn.execute("DELETE FROM sessions WHERE token_hash = ? AND COALESCE(last_used_at, created_at) < ?",
                     (_sha_secret(token), cutoff))
        conn.commit()
        return None
    if now - int(row["session_last_used_at"] or row["session_created_at"] or 0) > SESSION_TOUCH_MS:
        conn.execute("UPDATE sessions SET last_used_at = ? WHERE token_hash = ?", (now, _sha_secret(token)))
        conn.commit()
    return row


def get_current_user(request: Request, x_auth_token: str = Header(default="")) -> dict:
    # M1：浏览器走 HttpOnly 会话 cookie；X-Auth-Token 头保留给程序化通道（测试/CLI）。
    token = ((request.cookies.get(SESSION_COOKIE) or "") or x_auth_token or "").strip()
    if not token:
        raise HTTPException(status_code=401, detail="未登录或会话已失效")
    conn = get_db()
    try:
        row = resolve_session(conn, token)
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=401, detail="未登录或会话已失效")
    return row_to_user(row)


def _session_token_of(request: Request) -> str:
    """请求携带的登录会话令牌（cookie 或 X-Auth-Token 头）。怎么认「登录会话」只在这里定义一份。
    request 为 None 表示这次调用不带请求对象（远程 MCP 在进程内直调搜索）：没有登录会话，只有令牌身份。"""
    if request is None:
        return ""
    return ((request.cookies.get(SESSION_COOKIE) or "")
            or (request.headers.get("X-Auth-Token") or "")).strip()


def get_user_session_or_pat(request: Request) -> dict:
    """浏览器会话 cookie、X-Auth-Token 会话 **或** X-Access-Token PAT → 用户 dict。

    仅供 /api/search 使用：浏览器走登录会话，MCP server 的 search_notes 走 PAT
    （2026-09-20 修复：原先 /api/search 只认会话，PAT 必 401，MCP 进程直接崩）。
    cookie / 会话头存在时按会话校验、无效即 401（不悄悄降级到 PAT）；
    两者都没有才走 PAT。
    ⚠️ 不要推广到其他端点：PAT 的权限面刻意收在 /api/open/v1/* + 本端点，
    避免令牌泄漏等同会话劫持。（内部引用 _user_from_pat，定义在文件后段，调用期解析。）
    """
    session_token = _session_token_of(request)
    if session_token:
        conn = get_db()
        try:
            row = resolve_session(conn, session_token)
        finally:
            conn.close()
        if not row:
            raise HTTPException(status_code=401, detail="未登录或会话已失效")
        return row_to_user(row)
    return _user_from_pat(request)


def list_users(conn, viewer: dict) -> list:
    """admin 返回全部用户；普通用户仅返回自己。
    M3：noteCount 真值（GROUP BY 一把带走）——旧前端「他人恒 0」是假数据，控制台要可信。"""
    counts = {r["user_id"]: r["c"] for r in conn.execute(
        "SELECT user_id, COUNT(*) AS c FROM notes WHERE deleted_at IS NULL GROUP BY user_id").fetchall()}
    # Round44：按用户 AI 每日上限覆盖（仅显式设置过的人有值；NULL=跟随全局）
    pref_limits = {r["user_id"]: r["dl"] for r in conn.execute(
        "SELECT user_id, daily_limit AS dl FROM ai_prefs WHERE daily_limit IS NOT NULL").fetchall()}
    if is_admin(viewer):
        rows = conn.execute("SELECT * FROM users ORDER BY created_at").fetchall()
    else:
        rows = conn.execute("SELECT * FROM users WHERE id = ?", (viewer["id"],)).fetchall()
    out = []
    for r in rows:
        u = row_to_user(r)
        u["noteCount"] = counts.get(r["id"], 0)
        u["aiDailyLimit"] = pref_limits.get(r["id"])  # None=跟随全局；0=不限；N=N 次
        out.append(u)
    return out


def yaml_str(s) -> str:
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


# ==================== M2：权限收口 policy + 审计 audit ====================
# 角色两档（user/admin）；M4 随部门组扩展 viewer/dept_admin。
# 所有「能不能做」判定走 can/require 单一入口（红线 9），散点 role 判断一律收编。
ROLES = ("user", "admin")
_ADMIN_ONLY = {"user.list.all", "user.create", "user.rename.other", "user.reset_pass",
               "user.delete", "user.status", "user.role", "audit.read",
               "invitation.manage", "user.sessions.any",
               # 安全专项自查 #6（2026-11-24）：服务端代下载更新包 / 拉起安装程序
               "update.manage"}


def is_admin(user) -> bool:
    return (user or {}).get("role") == "admin"


def can(user, action: str) -> bool:
    if action in _ADMIN_ONLY:
        return is_admin(user)
    return True  # 非 admin 专属动作：端点内已有 self-or-admin 显式判断


def require(user, action: str) -> None:
    if not can(user, action):
        raise HTTPException(status_code=403, detail="权限不足")


def audit(conn, actor, action: str, target_type: str = "", target_id: str = "",
          detail: str = "", ip: str = "") -> None:
    """审计写入调用方的 conn（随其事务一起 commit）——管理动作与凭据动账必须可回溯。"""
    actor = actor or {}
    conn.execute(
        "INSERT INTO audit_log (ts, actor_id, actor_name, action, target_type, target_id, detail, ip)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (now_ms(), actor.get("id") or "", actor.get("name") or "", action,
         target_type, target_id, str(detail)[:500], ip or ""),
    )


def _active_admin_count(conn) -> int:
    return conn.execute(
        "SELECT COUNT(*) AS c FROM users WHERE role = 'admin' AND COALESCE(status,'active') = 'active'"
    ).fetchone()["c"]


# ==================== 认证 ====================

class RegisterRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    name: str
    password: str = Field(default="", alias="pass")  # 明文（后端算 argon2id）
    setupCode: str = ""     # B1：公网暴露实例首个管理员注册须带的部署口令
    inviteToken: str = ""   # M2：邀请链接令牌（有效邀请等同管理员授权）
    # Round68：自助注册（需审核 / 自由注册两档）才要的验证码与申请说明；邀请链接、管理员建号不用带
    captchaId: str = ""
    captchaAnswer: str = ""
    note: str = ""
    # 第十三轮·B1：旧 passHash/salt 通道已关闭——前端算哈希会绕过口令长度校验，属纯攻击面


class LoginRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    name: str
    password: str = Field(alias="pass")  # 明文密码（后端 argon2id 校验，历史格式透明升级）
    # M1：mode="token" 程序化通道（测试/CLI）才在响应体回传会话 token；
    # 浏览器默认只拿 HttpOnly cookie——JS 不再接触凭据，XSS 偷不到会话。
    mode: str = ""


class ChangePassRequest(BaseModel):
    oldPass: str = ""   # 明文原密码（后端按存储格式分派验证，含历史升级路径）
    newPass: str = ""   # 明文新密码（后端算 argon2id）
    # 第十三轮·B1：oldPassHash/newPassHash/newSalt 旧通道已关闭


# 2026-09-20 移除密保找回体系（set-security / forgot 端点及其 answer 哈希辅助）：
# 密保答案是第二个可爆破的弱凭证，而多用户场景 admin 重置已覆盖普通用户忘密；
# 单管理员忘密改用 backend/reset_password.py CLI（服务器本地执行）。
# users 表的 security_* 旧列保留不读不写（不做删列迁移），旧数据自然废弃。


@app.get("/api/health")
def health():
    conn = get_db()
    try:
        cnt = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        # v = 数据版本号（效率批）：前端 SSE 断线重连后据此判断是否需要刷新
        return {"ok": True, "hasUsers": cnt > 0, "v": _data_version(),
                "appVersion": APP_VERSION, "schemaVersion": DB_SCHEMA_VERSION}
    finally:
        conn.close()


@app.get("/api/auth/policy")
def auth_policy():
    """登录页要的注册方式（Round68；不要求登录）。回「现在哪一档」「库里有没有账号」「这次注册要不要验证码」
    ——空库时永远不要验证码：第一位注册者就是管理员本人。hasUsers 与 /api/health 是同一个已公开的事实。"""
    conn = get_db()
    try:
        has_users = _has_users(conn)
    finally:
        conn.close()
    return {"ok": True, **registration.public_policy(CFG.get("registration_mode"), has_users)}


@app.get("/api/auth/captcha")
def auth_captcha(request: Request):
    """取一张图片验证码（Round68；不要求登录）。有频率限制：出图要耗 CPU，且每张图都是一次猜测机会。"""
    conn = get_db()
    try:
        _throttle_guard(conn, registration.KIND_CAPTCHA, client_ip(request), request)
    finally:
        conn.close()
    return {"ok": True, **captcha.issue()}


@app.get("/api/access/hint")
def api_access_hint(request: Request):
    """明文 HTTP 从公网访问的判定依据（登录页就要用，所以不要求登录）。

    只反映这一次请求自身的三个事实（协议、访问地址、来源），不含任何实例信息；怎么提示由前端决定。
    state 三态：https 已加密 / plain 公网地址 + 未加密（要提醒）/ lan 未加密但不出内网。
    publicHost：访问地址像不像公网地址（公网域名或公网 IP）——「手机上用」卡片据此说明人在外面能不能连。
    判定规则与误报边界见 access_hint.py。
    """
    host = request.headers.get("host") or ""
    return {"ok": True, "state": access_hint.access_state(
        "https" if _is_https(request) else "http", host, client_ip(request)),
        "publicHost": access_hint.host_is_public(host)}


def _access_state_of(request: Request) -> str:
    """本次请求的访问状态——hint 与 guide 两个接口共用同一份判定。"""
    return access_hint.access_state(
        "https" if _is_https(request) else "http", request.headers.get("host") or "", client_ip(request))


@app.get("/api/access/guide")
def api_access_guide(request: Request, user: dict = Depends(get_current_user)):
    """「访问加密」指引弹窗要的实例信息（要登录，所以不放进无鉴权的 hint）：
    - serverPlatform / updateChannel：按安装方式给做法（飞牛商店版、Docker、Windows 各不相同）；
    - admins：管理员的显示名（没设置显示名就用登录名）——普通成员版指路「发给管理员」用，最多 5 个。
    """
    kind = deploy_kind.current()
    conn = get_db()
    try:
        admins = [(r["display_name"] if r["display_name"] else r["name"]) for r in conn.execute(
            "SELECT name, display_name FROM users WHERE role = 'admin' ORDER BY created_at LIMIT 5").fetchall()]
    finally:
        conn.close()
    return {"ok": True, "state": _access_state_of(request), "serverPlatform": kind,
            "updateChannel": deploy_kind.current_update_channel(kind), "admins": admins}


def local_ipv4_addresses() -> list:
    """这台机器上非回环的 IPv4 地址，默认出口网卡上的排第一。要套接字，所以和纯判断分开放
    （拼地址、排序在 access_hint.candidate_addresses）。

    出口地址：对一个外部地址 connect 一个 UDP 套接字再读本地端——不会真的发包，只是让系统选路。
    其余地址靠主机名解析补齐（多网卡、虚拟网卡会有好几个）。全程不出网；任何一步失败都只是少一个候选。
    """
    found = []

    def add(ip):
        if ip and ip not in found and ":" not in ip:
            found.append(ip)

    for target in ("223.5.5.5", "8.8.8.8", "192.168.255.255", "10.255.255.255"):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect((target, 9))
            add(sock.getsockname()[0])
            break
        except OSError:
            pass
        finally:
            sock.close()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add(info[4][0])
    except (OSError, UnicodeError):
        pass
    return found


@app.get("/api/access/addresses")
def api_access_addresses(request: Request, user: dict = Depends(get_current_user)):
    """「手机上用」卡片的局域网地址候选（要登录）。

    设置页是用本机地址（localhost / 127.0.0.1）打开时前端才会来问：手机连不上本机地址，
    要换成这台机器在局域网里的地址。端口取自当前访问地址，协议与判定加密状态用的是同一份逻辑。
    探测可能不准（多网卡、虚拟网卡、容器内部网络）——所以给的是候选列表，前端可切换、可手填。
    """
    host = request.headers.get("host") or ""
    port = access_hint.split_port(host)
    return {"ok": True, "addresses": access_hint.candidate_addresses(
        local_ipv4_addresses(), "https" if _is_https(request) else "http", port),
        "serverPlatform": deploy_kind.current()}


# ---------- R7 二期：应用内更新检查 ----------
import update_apply
import update_check
import update_download

update_apply.init_apply_dir(str(DATA_DIR))  # 密钥与状态文件落 DATA_DIR（与 updater 共享卷）
update_download.init_updates_dir(str(DATA_DIR))  # 下载落 DATA_DIR/updates/（模块级一次）


@app.get("/api/update/check")
def api_update_check(user: dict = Depends(get_current_user), force: bool = False):
    """拉公开仓更新清单。ed25519 验签在服务端（契约 §五：前端以后端下发结果为准）；
    结果带缓存（成功 1h / 失败 5min），force=true 绕过缓存（前端「检查更新」按钮）。"""
    result = update_check.check(APP_VERSION, force=bool(force))
    # Round66：一键更新是否可用（compose 注入 updater 服务才有）——前端据此切换按钮与手动命令卡
    result["applySupported"] = update_apply.configured()
    # Round30 清单外清理：仅在拿到**新鲜**验签清单时执行——cached 结果可能落后于
    # 刚下载的新包（1h 缓存窗口），拿它清理会误删用户刚就绪的文件
    if result.get("ok") and not result.get("cached"):
        update_download.cleanup_stale(result.get("files") or {})
    return result


# ---------- Round66：Docker 部署一键升级（危险操作在 updater 侧车，主容器不碰 docker.sock） ----------
@app.post("/api/update/apply")
def api_update_apply(user: dict = Depends(get_current_user)):
    """目标版本只取自已验签清单；仅管理员。触发后前端轮询 /api/health 等 appVersion 变化。"""
    require(user, "update.manage")
    result = update_apply.start(APP_VERSION)
    _audit_update_action(user, "update.apply", str(result.get("target") or result.get("state") or ""))
    return result


@app.get("/api/update/apply/status")
def api_update_apply_status(user: dict = Depends(get_current_user)):
    """一键升级进度（updater 写共享状态文件，新旧容器读同一份）。"""
    return update_apply.status()


# ---------- R7 三期：服务端代下载更新包（L2 半自动——三端共用 NAS 快通道） ----------
@app.post("/api/update/download")
def api_update_download(req: dict, user: dict = Depends(get_current_user)):
    """触发后台下载清单中指定端产物（key 白名单：windows_setup/fnos_fpk/android_apk/android_aab）。
    下载地址只来自已验签清单（update_download 层强制），SHA-256 落盘后校验。
    安全专项自查 #6：仅管理员——普通用户不该能替服务器发起下载、占用出口带宽与磁盘。"""
    require(user, "update.manage")
    key = str((req or {}).get("key") or "")
    if key not in ("windows_setup", "fnos_fpk", "android_apk", "android_aab"):
        raise HTTPException(status_code=400, detail="key 必须是清单产物名之一")
    _audit_update_action(user, "update.download", key)
    update_check.check(APP_VERSION)  # 确保清单已验签缓存（下载器内部会再取一次）
    return update_download.start(key, APP_VERSION)


def _audit_update_action(user: dict, action: str, detail: str) -> None:
    """系统级管理动作留痕（谁在何时让服务器下载/安装了什么、改了哪个全局开关）。写失败不拦主流程。"""
    conn = get_db()
    try:
        audit(conn, user, action, "system", APP_VERSION, detail)
        conn.commit()
    except Exception as e:
        _quiet_log(f"更新动作审计写入失败 {action}：{e!r}")
    finally:
        conn.close()


@app.get("/api/update/download/status")
def api_update_download_status(user: dict = Depends(get_current_user)):
    return update_download.status()


@app.get("/api/update/download/file")
def api_update_download_file(user: dict = Depends(get_current_user)):
    """流式下发已就绪的更新包（安卓/Web 从 NAS 快通道拉取）。未就绪 404。"""
    from fastapi.responses import FileResponse
    st = update_download.status()
    if st["state"] != "ready" or not st.get("file"):
        raise HTTPException(status_code=404, detail="更新包尚未就绪")
    path = Path(st["file"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="更新包文件缺失，请重新下载")
    return FileResponse(path, filename=path.name)


@app.post("/api/update/install")
def api_update_install(user: dict = Depends(get_current_user)):
    """Windows 一键安装（L2）：以静默参数拉起已就绪的 Setup。

    用户上下文（dev 实例/前台运行）→ Start-Process -Verb RunAs 弹一次 UAC，用户确认后
    全自动覆盖安装（Inno PrepareToInstall 先冷备+停服务，装完自动恢复）。
    服务上下文（LocalService，session 0）无法弹 UAC → 返回安装包路径让用户双击（指引可见）。
    """
    import update_download
    # 安全专项自查 #6：拉起安装程序会改动服务器上的程序本体——仅管理员
    require(user, "update.manage")
    st = update_download.status()
    if st.get("state") != "ready" or not st.get("file"):
        raise HTTPException(status_code=409, detail="更新包尚未就绪，请先下载")
    _audit_update_action(user, "update.install", Path(st["file"]).name)
    if not sys.platform.startswith("win"):
        raise HTTPException(status_code=400, detail="一键安装仅支持 Windows")
    setup_path = st["file"]
    detached = 0x00000008 | 0x08000000  # DETACHED_PROCESS + CREATE_NO_WINDOW
    try:
        import os as _os
        import subprocess as _subprocess
        _subprocess.Popen(
            ["powershell", "-NoProfile", "-Command",
             "Start-Process -FilePath $env:JIANJI_SETUP -ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART' -Verb RunAs"],
            env={**_os.environ, "JIANJI_SETUP": setup_path},
            creationflags=detached, close_fds=True)
        return {"ok": True, "msg": "已启动安装程序：请在弹出的授权窗口点「是」，之后全自动安装（数据保留、服务自动恢复）"}
    except Exception as exc:
        return {"ok": False,
                "msg": "当前以后台服务运行，无法弹出授权窗口——请手动运行已下载好的安装包",
                "file": setup_path}


_SSE_CLIENTS = {}  # user_id -> 活跃连接数（第四轮优化：每用户上限，防连接风暴）
_SERVER_STOPPING = threading.Event()
_SSE_STOP_LOCK = threading.Lock()
_SSE_STOP_WAITERS: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []


def _reset_sse_shutdown() -> None:
    """启动或测试收尾时重置停机标志。"""
    _SERVER_STOPPING.clear()
    with _SSE_STOP_LOCK:
        _SSE_STOP_WAITERS.clear()


def _signal_sse_shutdown() -> None:
    """通知所有活跃 SSE 长连接立即退出（容器 SIGTERM / 服务优雅停机）。"""
    _SERVER_STOPPING.set()
    with _SSE_STOP_LOCK:
        waiters = list(_SSE_STOP_WAITERS)
        _SSE_STOP_WAITERS.clear()
    for loop, ev in waiters:
        try:
            if not loop.is_closed():
                loop.call_soon_threadsafe(ev.set)
        except RuntimeError:
            pass


async def _sse_wait_or_stop(delay: float) -> bool:
    """在 SSE 循环里可中断地等待 delay 秒；返回 True 表示收到停机信号应立即结束流。"""
    if _SERVER_STOPPING.is_set():
        return True
    loop = asyncio.get_running_loop()
    ev = asyncio.Event()
    entry = (loop, ev)
    with _SSE_STOP_LOCK:
        if _SERVER_STOPPING.is_set():
            return True
        _SSE_STOP_WAITERS.append(entry)
    try:
        await asyncio.wait_for(ev.wait(), timeout=delay)
        return True
    except asyncio.TimeoutError:
        return _SERVER_STOPPING.is_set()
    finally:
        with _SSE_STOP_LOCK:
            try:
                _SSE_STOP_WAITERS.remove(entry)
            except ValueError:
                pass


def _sse_resolve_user(token: str):
    """SSE 建连鉴权：自开自关连接的同步函数，经 run_in_threadpool 调用。
    两层原因：① async 端点里直接跑 SQLite（无效 token 时还含 DELETE+commit）会把
    事件循环卡到 busy_timeout 10s（审计 #11）；② sqlite 连接不允许跨线程使用，
    不能把事件循环线程建的连接丢进工作线程。"""
    conn = get_db()
    try:
        return resolve_session(conn, token)
    finally:
        conn.close()


@app.get("/api/events")
async def sse_events(request: Request):
    """SSE 长连接（效率批）：跨设备实时刷新通知通道。

    鉴权只认 HttpOnly 会话 cookie（同源部署后 EventSource 自动携带）。通道只发整数版本号，
    不含任何笔记内容；客户端发现版本落后再走既有鉴权 GET 拉数据。
    2026-11 安全专项自查（低危）：早期的 `?token=` 查询串通道正式退役——令牌进 URL 会落进
    反代访问日志、浏览器历史与 Referer；现网客户端（efficiency.js）自 M1 起只用 cookie。

    第四轮优化：同步生成器每连接会**占死一个 anyio 线程池线程**（默认约 40 个），
    几十个标签页就能饿死全部同步端点。改为 async 协程每 2s 轮询版本号（协程挂起
    不占线程），并加每用户连接上限（超限 503，EventSource 收到非 200 停止自动
    重连，由前端 15s 看门狗兜底重试）。"""
    # M1：同源部署后 EventSource 自动带 cookie；查询串令牌通道已退役（见函数注释）
    token = (request.cookies.get(SESSION_COOKIE) or "").strip()
    if not token:
        raise HTTPException(status_code=401, detail="缺少会话凭据")
    user = await run_in_threadpool(_sse_resolve_user, token)
    if not user:
        raise HTTPException(status_code=401, detail="无效或已过期的会话")
    uid = user["id"]
    with _DATA_LOCK:
        if _SSE_CLIENTS.get(uid, 0) >= 3:
            raise HTTPException(status_code=503, detail="实时连接数已达上限（关闭多余标签页后自动恢复）")
        _SSE_CLIENTS[uid] = _SSE_CLIENTS.get(uid, 0) + 1

    async def gen():
        try:
            last = _data_version()
            yield f"data: {json.dumps({'v': last})}" + chr(10) * 2
            idle = 0.0  # 距上次心跳的秒数
            while not _SERVER_STOPPING.is_set():
                if await _sse_wait_or_stop(2):
                    break
                if await request.is_disconnected():
                    break
                v = _data_version()
                if v != last:
                    last = v
                    idle = 0.0
                    yield f"data: {json.dumps({'v': v})}" + chr(10) * 2
                else:
                    idle += 2
                    if idle >= 15:
                        idle = 0.0
                        yield ": ping" + chr(10) * 2
        finally:
            with _DATA_LOCK:
                n = _SSE_CLIENTS.get(uid, 1) - 1
                if n <= 0:
                    _SSE_CLIENTS.pop(uid, None)
                else:
                    _SSE_CLIENTS[uid] = n

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/auth/register")
def register(req: RegisterRequest, request: Request, x_auth_token: str = Header(default="")):
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="用户名不能为空")
    conn = get_db()
    try:
        # ---- Round68：拿写锁之前先把「谁在注册、要不要验证码」判清楚。----
        # 会话解析放在锁外：resolve_session 续期 / 清理过期会话时会自己 commit，放在
        # BEGIN IMMEDIATE 里面会把写锁提前放掉（2026-12-24 顺手修：此前管理员建号这条路的
        # 「读人数 → 建号」其实没锁住，只是非空库下后果轻微）。
        tok = ((request.cookies.get(SESSION_COOKIE) or "") or x_auth_token or "").strip()
        admin_row = resolve_session(conn, tok) if tok else None
        is_admin_call = admin_row is not None and is_admin(row_to_user(admin_row))
        mode = registration.normalize_mode(CFG.get("registration_mode"))
        ip = client_ip(request)
        captcha_ok = False
        if not is_admin_call:
            # 没有管理员会话的注册尝试一律计入频率（邀请链接、首位管理员注册也在内）
            _throttle_guard(conn, registration.KIND_REGISTER, ip, request)
            if (mode != "invite" and not tok and not req.inviteToken
                    and _has_users(conn)):
                # 自助注册（需审核 / 自由注册）必须带一张有效的验证码。旧版网页 / 安卓不带 →
                # 提示去刷新或更新，而不是报「验证码不正确」。
                if not req.captchaId:
                    raise coded_error(400, "captcha_required", "注册需要先输入验证码，请刷新页面或更新简记后再试")
                verdict = captcha.verify(req.captchaId, req.captchaAnswer)
                if verdict == "captcha_invalid":
                    raise coded_error(400, verdict, "验证码不正确，请换一张重试")
                if verdict:
                    raise coded_error(400, verdict, "验证码已过期，请重新输入")
                captcha_ok = True

        # 并发竞态修复（2026-09-28 审计）：「查空库 → 定角色 → 插入」是 check-then-act，
        # 空库上两个不同名并发注册可双双读到 cnt==0 各自成为 admin。BEGIN IMMEDIATE
        # 在读 COUNT 前先拿写锁，把整段锁成串行临界区（并发方在 busy_timeout 10s 内
        # 排队等待，随后读到的必是已提交状态）；异常路径 finally close 即回滚。
        conn.execute("BEGIN IMMEDIATE")
        cnt = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        # M2：有效邀请令牌等同管理员授权（邀请人即责任人）
        inviter = None
        if req.inviteToken:
            inviter = conn.execute("SELECT * FROM invitations WHERE token = ?", (req.inviteToken,)).fetchone()
            if not inviter or inviter["used_at"] or (inviter["expires_at"] or 0) < now_ms():
                raise HTTPException(status_code=400, detail="邀请链接无效或已过期")
        if cnt > 0 and not inviter:
            if tok:
                # 带了会话：非空库下建号必须是管理员
                if not admin_row:
                    raise HTTPException(status_code=401, detail="未登录或会话已失效")
                if not is_admin(row_to_user(admin_row)):
                    raise HTTPException(status_code=403, detail="仅管理员可注册新用户")
            elif mode == "invite":
                # 未登录且没带邀请链接：回 403 + 下一步指引，而不是「未登录或会话已失效」——
                # 想注册的人本来就没登录，看到那句只会更糊涂（网页注册入口 2026-12-24 起恒显示，
                # 已有用户的服务器上这条是他们的必经提示）
                raise HTTPException(status_code=403, detail=INVITE_ONLY_DETAIL,
                                    headers={ERR_CODE_HEADER: "invite_only"})
            elif not captcha_ok:
                # 极少见：进门前库还是空的，等拿到写锁已经有人抢先建了号——这一下按自助注册算，要验证码
                raise coded_error(400, "captcha_required", "注册需要先输入验证码，请刷新页面或更新简记后再试")
            # 其余情形 = 自助注册（需审核 / 自由注册）：频率与验证码已在拿写锁之前过闸
        dup = conn.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()
        # Round68：正被一份待审核申请占着的用户名同样算「已存在」，别人（含受邀人）不能抢注
        if dup or registration.name_reserved(conn, name, now_ms()):
            raise HTTPException(status_code=400, detail="用户名已存在")
        uid = uuid.uuid4().hex
        role = "admin" if cnt == 0 else "user"
        # B1：首个管理员注册——若运维预置了部署口令则必须匹配（opt-in，见 _pending_setup_code）
        if cnt == 0:
            pending = _pending_setup_code()
            if pending and (req.setupCode or "").strip() != pending:
                raise HTTPException(status_code=403, detail="首次注册需部署口令（见 backend/setup.code）")
        if not req.password:
            raise HTTPException(status_code=400, detail="必须提供明文口令 pass（旧 passHash 通道已关闭）")
        check_pass_len(req.password)
        self_signup = cnt > 0 and not inviter and admin_row is None
        if self_signup and mode == "approve":
            # 需管理员审核：不建号，只留一份申请。口令在这里就按正式账号的同款参数算好哈希，
            # 管理员通过时原样搬进 users——申请人用申请时设的密码登录。用户名随之占住（见上）。
            if registration.pending_count(conn, now_ms()) >= registration.PENDING_CAP:
                raise coded_error(429, "rate_limited", "当前申请较多，请稍后再试或联系管理员")
            new_salt, new_hash = new_pass_fields(req.password)
            rid = uuid.uuid4().hex
            registration.upsert_request(conn, name, new_salt, new_hash, req.note, ip, now_ms(), rid)
            audit(conn, {"id": "", "name": name}, "registration.apply", "registration_request", rid,
                  f"申请注册 note_len={len(registration.clean_text(req.note, registration.NOTE_MAX))}", ip)
            conn.commit()
            # 403 + 错误码头 registration_pending：响应体形状与别的拒绝一致，老客户端也会原样显示这句
            raise coded_error(403, "registration_pending", "申请已提交：管理员审核通过后即可登录")
        new_salt, new_hash = new_pass_fields(req.password)
        creator = ""
        if inviter:
            creator = inviter["created_by"] or ""
        elif admin_row:
            creator = admin_row["id"]
        conn.execute(
            "INSERT INTO users (id, name, role, salt, pass_hash, created_at, created_by)"
            " VALUES (?,?,?,?,?,?,?)",
            (uid, name, role, new_salt, new_hash, now_ms(), creator),
        )
        if inviter:
            # 邀请双花修复（2026-09-28 审计）：条件占位 + rowcount 校验——同一令牌并发
            # 注册只有一个能把 used_at 从 NULL 翻转为有值；占位失败即抛 400，与上方
            # INSERT 同事务一并回滚（audit 随本事务提交，无半写状态）。
            claimed = conn.execute(
                "UPDATE invitations SET used_at = ?, used_by = ? WHERE id = ? AND used_at IS NULL",
                (now_ms(), uid, inviter["id"]),
            )
            if claimed.rowcount != 1:
                raise HTTPException(status_code=400, detail="邀请链接无效或已过期")
        actor = (row_to_user(admin_row) if admin_row else
                 ({"id": (inviter["created_by"] or ""), "name": "邀请链接"} if inviter else {"id": uid, "name": name}))
        via = ("invite" if inviter else
               "admin" if admin_row else
               "first" if cnt == 0 else "open")
        audit(conn, actor, "user.create", "user", uid, f"{name} role={role} via={via}", ip)
        conn.commit()
        if cnt == 0:  # B1：首个管理员已建成，一次性口令作废
            try:
                _SETUP_CODE_FILE.unlink()
            except OSError:
                pass
        row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        return {"ok": True, "user": row_to_user(row)}
    finally:
        conn.close()


# ---------- 口令与密保哈希 ----------
# 2026-08-22 起：哈希一律由**后端**计算，格式 PBKDF2-HMAC-SHA256。
#
# 为什么搬到后端：cyrb53 这个非加密哈希（输出仅 53 位）之所以存在，是因为前端要算哈希，
# 而局域网 http:// 属非 secure context、crypto.subtle 不可用，只能降级。哈希搬到后端后
# 前端不再算哈希，cyrb53 这条路自然消失。登录本来就发明文（前端哈希从不保护传输——
# 哈希值本身即口令等价物），所以这不是新增风险。
#
# 存库格式自描述：pbkdf2$<迭代数>$<盐hex>$<哈希hex>
# 迭代数写在串里 → 以后调高参数，旧记录仍可验证，并能按需重算升级。
# 第十三轮·B1（2026-09-23）：主哈希升级为 argon2id（RFC_9106_LOW_MEMORY：m=64MiB,t=3,p=4，
# OWASP 推荐档）。PBKDF2/单轮SHA256/cyrb53 仅保留**验证**能力，登录命中且 needs_rehash 时透明升级。
_PH = PasswordHasher.from_parameters(RFC_9106_LOW_MEMORY)
ARGON2_PREFIX = "$argon2"


def make_argon2(plain: str) -> str:
    return _PH.hash(plain)


def verify_argon2(stored: str, plain: str) -> bool:
    try:
        _PH.verify(stored, plain)
        return True
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


PBKDF2_PREFIX = "pbkdf2$"

# 密码最小长度（2026-08-24 审计后新增）：此前后端对 newPass/pass 零校验，
# 前端只查 4 位，直接调接口可绕过设 1 位密码。校验以**后端为准**（前端只是提示）。
MIN_PASS_LEN = 8


def check_pass_len(plain: str, what: str = "密码"):
    if not plain or len(plain) < MIN_PASS_LEN:
        raise HTTPException(status_code=400, detail=f"{what}至少 {MIN_PASS_LEN} 位")


def _imul32(a: int, b: int) -> int:
    """模拟 JS Math.imul（32 位乘法，无符号视角）"""
    return (a * b) & 0xFFFFFFFF


def cyrb53_hash(data: str) -> str:
    """与旧前端 hashPassword 的 cyrb53 降级分支一致（UTF-16 码元迭代）。
    ⚠️ 仅用于**验证历史记录**，绝不用于新建哈希。登录成功后会被重算成 PBKDF2。"""
    h1 = 0xDEADBEEF
    h2 = 0x41C6CE57
    for ch in data:
        v = ord(ch)
        h1 = _imul32((h1 ^ v) & 0xFFFFFFFF, 2654435761)
        h2 = _imul32((h2 ^ v) & 0xFFFFFFFF, 1597334677)
    h1 = (_imul32((h1 ^ (h1 >> 16)) & 0xFFFFFFFF, 2246822507)
          ^ _imul32((h2 ^ (h2 >> 13)) & 0xFFFFFFFF, 3266489909)) & 0xFFFFFFFF
    h2 = (_imul32((h2 ^ (h2 >> 16)) & 0xFFFFFFFF, 2246822507)
          ^ _imul32((h1 ^ (h1 >> 13)) & 0xFFFFFFFF, 3266489909)) & 0xFFFFFFFF
    return "c" + format(h2, "x") + format(h1, "x")


def sha256_hash(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def pbkdf2_derive(plain: str, salt_hex: str, iterations: int) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", plain.encode("utf-8"), bytes.fromhex(salt_hex), iterations, dklen=32
    ).hex()


def make_pbkdf2(plain: str) -> str:
    """生成自描述哈希串（每次新的随机盐）。"""
    salt_hex = secrets.token_hex(16)
    return f"{PBKDF2_PREFIX}{PBKDF2_ITERATIONS}${salt_hex}${pbkdf2_derive(plain, salt_hex, PBKDF2_ITERATIONS)}"


def verify_pbkdf2(stored: str, plain: str) -> bool:
    try:
        _, it_s, salt_hex, expect = stored.split("$", 3)
        iterations = int(it_s)
    except (ValueError, AttributeError):
        return False
    if not (0 < iterations <= 10_000_000):
        return False  # 防御畸形/恶意迭代数导致的 CPU 耗尽
    try:
        got = pbkdf2_derive(plain, salt_hex, iterations)
    except ValueError:
        return False  # 盐不是合法 hex
    return secrets.compare_digest(got, expect)


def needs_rehash(stored: str) -> bool:
    """B1 起当前格式为 argon2id：非 argon2（pbkdf2/单轮SHA256/cyrb53/空）一律判定需升级；
    argon2 串仅在自身参数落后于 _PH 配置时需重算。"""
    if stored and stored.startswith(ARGON2_PREFIX):
        return _PH.check_needs_rehash(stored)
    return True


def verify_pass(stored_hash: str, salt: str, plain: str) -> bool:
    """按存库格式分派校验（B1 起 argon2id 为当前格式）。

    下面三条历史分支只为**让老账号还能登进来**（登录成功即 needs_rehash 升级）：
      · PBKDF2-HMAC-SHA256（2026-08-22 ~ 2026-09-23 主格式）
      · 单轮 SHA-256(salt + ':' + 明文)  —— 旧前端 WebCrypto 分支
      · cyrb53(salt + ':' + 明文)        —— 旧前端非 secure context 降级分支
    """
    if not stored_hash:
        return False
    if stored_hash.startswith(ARGON2_PREFIX):
        return verify_argon2(stored_hash, plain)
    if stored_hash.startswith(PBKDF2_PREFIX):
        return verify_pbkdf2(stored_hash, plain)
    if not salt:
        return False
    data = salt + ":" + plain
    return (secrets.compare_digest(sha256_hash(data), stored_hash)
            or secrets.compare_digest(cyrb53_hash(data), stored_hash))


def new_pass_fields(plain: str) -> tuple:
    """生成入库用的 (salt 列值, pass_hash 列值)。B1 起主哈希为 argon2id（盐内嵌 PHC 串）。"""
    return "", make_argon2(plain)


_DUMMY_HASH = None  # 懒生成：首次「用户不存在」分支才花一次哈希的时间


def _dummy_verify():
    """恒定工作量的假校验：配合 login 的「用户不存在」分支抹平时序差。
    2026-09-30 审计：曾用 PBKDF2（~159ms）而 B1 起真实口令是 argon2（~70ms），
    两分支耗时曲线不同仍可被测量区分——改用与真实口令同参数的 argon2。"""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = make_argon2("jianji-dummy-password")
    verify_pass(_DUMMY_HASH, "", "wrong-password")


@app.post("/api/auth/login")
def login(req: LoginRequest, request: Request, response: Response):
    ip = client_ip(request)
    limit = lock_limit_for(ip)
    conn = get_db()
    try:
        # 2026-08-22 新增失败锁定：此前连续 12 次错误密码全部 401，可无限重试。
        # 按账号计数（按 IP 计数换个 IP 就绕过了）；阈值按来源区分，本机/局域网放宽。
        remain = lock_state(conn, req.name, ip, limit)
        if remain > 0:
            mins = -(-remain // 60000)  # 向上取整分钟
            raise HTTPException(
                status_code=429,
                detail=f"登录失败次数过多，请 {mins} 分钟后再试",
                headers={"Retry-After": str(max(1, remain // 1000))},
            )

        def _record_fail_and_judge():
            # R6 审计 P2：记录与裁决收进同一写锁——旧实现「读计数→判定」与「记录」分离，
            # 并发批全部读到同一个旧计数，单个锁定窗口内可多猜一整个并发批的口令。
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError:
                raise HTTPException(status_code=503, detail="服务器正忙，请稍后重试")
            record_attempt(conn, req.name, ip, False)
            remain_now = lock_state(conn, req.name, ip, limit)
            conn.commit()  # 必须先落盘：raise 之后不会再走到下面的 commit，计数会被回滚
            if remain_now > 0:
                mins = -(-remain_now // 60000)
                raise HTTPException(
                    status_code=429,
                    detail=f"登录失败次数过多，请 {mins} 分钟后再试",
                    headers={"Retry-After": str(max(1, remain_now // 1000))},
                )
            raise HTTPException(status_code=401, detail="用户名或密码错误")

        row = conn.execute("SELECT * FROM users WHERE name = ?", (req.name,)).fetchone()
        if not row:
            # Round68：这个用户名可能是一份还没处理的注册申请。**密码输对才告知状态**——外人猜用户名
            # 得到的仍是「用户名或密码错误」，无从得知有没有人用这个名字申请过。耗时刻意与「查无此人」
            # 持平：有申请就只验这一份，没有才走同参数的假校验，两种情形都恰好一次 argon2。
            pend = registration.find_request(conn, req.name, now_ms())
            if pend:
                if verify_pass(pend["pass_hash"], pend["salt"], req.password):
                    # 待审核 / 被拒都不算登录失败：不计入失败锁定
                    raise coded_error(403, "registration_pending" if pend["status"] == "pending"
                                      else "registration_rejected", registration.login_status_message(pend))
            else:
                _dummy_verify()
            _record_fail_and_judge()
        if not verify_pass(row["pass_hash"], row["salt"], req.password):
            _record_fail_and_judge()
        record_attempt(conn, req.name, ip, True)
        # M2：停用账号密码正确也拒入（403 语义区别于 401，且不计入失败锁定）
        if (row["status"] if "status" in row.keys() else "active") == "disabled":
            raise HTTPException(status_code=403, detail="账号已停用，请联系管理员")
        # 无感迁移：命中旧格式（单轮 SHA-256 / cyrb53）时，趁手里有明文重算为 PBKDF2。
        # 用户不需要改密码，也感觉不到 —— 这是把弱哈希清出库存的唯一无痛路径。
        if needs_rehash(row["pass_hash"]):
            up_salt, up_hash = new_pass_fields(req.password)
            conn.execute("UPDATE users SET pass_hash = ?, salt = ? WHERE id = ?", (up_hash, up_salt, row["id"]))
        token = secrets.token_hex(32)
        ua = (request.headers.get("user-agent") or "")[:200]
        sid = uuid.uuid4().hex
        # 审计 R5-F8：明文 token 列只当「主键占位」用（写成 sid），凭据一律以摘要参与比对；
        # 备份/读库途径拿不到可用的会话凭据。
        conn.execute(
            "INSERT INTO sessions (token, token_hash, user_id, created_at, cred_version,"
            " user_agent, ip, last_used_at, sid) VALUES (?,?,?,?,?,?,?,?,?)",
            (sid, _sha_secret(token), row["id"], now_ms(),
             (row["cred_version"] if row["cred_version"] is not None else 1), ua, ip, now_ms(), sid),
        )
        # M1：并发会话上限——按最后使用时间 LRU 淘汰更旧的（防离职设备/凭据堆积失控）
        conn.execute(
            "DELETE FROM sessions WHERE user_id = ? AND token_hash NOT IN"
            " (SELECT token_hash FROM sessions WHERE user_id = ?"
            "  ORDER BY COALESCE(last_used_at, created_at) DESC LIMIT ?)",
            (row["id"], row["id"], SESSION_MAX_PER_USER),
        )
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now_ms(), row["id"]))
        user = row_to_user(row)
        notebooks = [
            row_to_notebook(r)
            for r in conn.execute("SELECT * FROM notebooks WHERE user_id = ? ORDER BY created_at", (row["id"],)).fetchall()
        ]
        notes = [
            row_to_note(r)
            for r in conn.execute("SELECT * FROM notes WHERE user_id = ? AND deleted_at IS NULL ORDER BY updated_at", (row["id"],)).fetchall()
        ]
        conn.commit()
        _set_session_cookie(response, token, request)
        out = {
            "ok": True,
            "user": user,
            "users": list_users(conn, user),
            "notes": {"notebooks": notebooks, "notes": notes},
        }
        if req.mode == "token":
            out["token"] = token  # 程序化通道（测试/CLI）；浏览器响应不再含凭据
        return out
    finally:
        conn.close()


@app.post("/api/auth/logout")
def logout(request: Request, response: Response, user: dict = Depends(get_current_user),
           x_auth_token: str = Header(default="")):
    tok = ((request.cookies.get(SESSION_COOKIE) or "") or x_auth_token or "").strip()
    conn = get_db()
    try:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_sha_secret(tok),))
        conn.commit()
    finally:
        conn.close()
    _clear_session_cookie(response)
    return {"ok": True}


@app.get("/api/me")
def me(user: dict = Depends(get_current_user)):
    return {"ok": True, "user": user}


# ==================== 用户管理 ====================

class UserUpdateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    name: Optional[str] = None
    password: Optional[str] = Field(default=None, alias="pass")  # 明文（管理员重置他人口令）
    # 第十三轮·B1：passHash/salt 旧通道字段已删除（前端算哈希可绕过口令长度校验）
    # 2026-09-29 审计：显式收下 role 只为了把它**拒绝**——过去 admin.js 把 {role} 发到本端点，
    # 被 Pydantic 当未知字段丢弃 → 一条 UPDATE 都不执行却回 200，前端 toast「已升权」，
    # 权限变更静默失效。其余未知字段维持 2026-09-20 的宽松兼容策略（忽略，见 test_02 断言）。
    role: Optional[str] = None
    aiEnabled: Optional[bool] = None  # Round36：按用户 AI 授权（仅 admin；对自己设置也允许但不影响 admin 恒放行）
    displayName: Optional[str] = None  # Round41：显示名（自己或 admin；空串=清除回退登录名；允许重复；≤40 字）
    aiDailyLimit: Optional[int] = None  # Round44：按用户 AI 每日上限（仅 admin；显式传 null=清除覆盖回跟随全局；0=不限）


@app.get("/api/users")
def users_list(user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        return {"ok": True, "users": list_users(conn, user)}
    finally:
        conn.close()


@app.put("/api/users/{user_id}")
def update_user(user_id: str, req: UserUpdateRequest, request: Request, user: dict = Depends(get_current_user)):
    admin = is_admin(user)
    if user["id"] != user_id and not admin:
        raise HTTPException(status_code=403, detail="无权修改其他用户")
    if req.role is not None:
        # 本端点从不处理角色：过去静默丢弃 → 200 +「已升权」而 role 原样不动。
        raise HTTPException(status_code=400,
                            detail=f"改角色请用 PUT /api/users/{user_id}/role，本端点不处理 role")
    conn = get_db()
    try:
        target = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="用户不存在")
        if req.name is not None:
            # 用户名=登录凭据的一半（2026-10-06 用户拍板方案 A）：收归管理员。
            # 与密码治理同构——盗号者改不了密码（要旧密码），也不能改名搅乱身份。
            # 普通用户自助改名 → 403；admin 自改/改他人都走本端点（审计 user.rename 照旧）。
            if not admin:
                raise HTTPException(status_code=403, detail="用户名由管理员管理，如需修改请联系管理员")
            name = req.name.strip()
            if not name:
                raise HTTPException(status_code=400, detail="用户名不能为空")
            dup = conn.execute("SELECT id FROM users WHERE name = ? AND id <> ?", (name, user_id)).fetchone()
            if dup:
                raise HTTPException(status_code=400, detail="用户名已存在")
            conn.execute("UPDATE users SET name = ? WHERE id = ?", (name, user_id))
            audit(conn, user, "user.rename", "user", user_id, f"{target['name']} → {name}", client_ip(request))
        if req.displayName is not None:
            # Round41：显示名（昵称层）——自己或 admin 均可改（「非 admin 不得改他人」
            # 守卫已在上方覆盖）；空串=清除回退登录名；允许与他人显示名重复（正统做法，
            # 管理控制台并排显示登录名防混淆）；≤40 字对齐令牌名截断惯例。
            dn = req.displayName.strip()
            if len(dn) > 40:
                raise HTTPException(status_code=400, detail="显示名过长（≤40 字）")
            old_dn = target["display_name"] if "display_name" in target.keys() else None
            conn.execute("UPDATE users SET display_name = ? WHERE id = ?",
                         (dn or None, user_id))
            audit(conn, user, "user.display_rename", "user", user_id,
                  f"{old_dn or '未设置'} → {dn or '未设置（回退登录名）'}", client_ip(request))
        # 2026-08-22 审计修复：口令字段收为 admin 专用。
        # 原先普通用户可以 PUT 自己的 passHash+salt 直接换密码，完全绕过
        # /api/auth/change-pass 的旧密码校验 —— 任何拿到会话 token 的人都能改密
        # 并把账号原主锁在门外。自己改密走 change-pass（验旧密码）。
        # （2026-09-20：密保字段随密保找回体系一并移除。）
        if req.password is not None:
            if not admin:
                raise HTTPException(status_code=403, detail="请通过「修改密码」修改自己的密码（需验证原密码）")
            check_pass_len(req.password)
            up_salt, up_hash = new_pass_fields(req.password)
            conn.execute("UPDATE users SET pass_hash = ?, salt = ? WHERE id = ?", (up_hash, up_salt, user_id))
        if req.password is not None:
            # B1：改用 cred_version 一把吊销——比 DELETE 会话更彻底（含未来签发的旧版令牌）
            keep = ((request.cookies.get(SESSION_COOKIE) or "")
                    or (request.headers.get("x-auth-token") or "")).strip() if user_id == user["id"] else ""
            bump_credential(conn, user_id, keep)
            audit(conn, user, "user.reset_pass", "user", user_id, target["name"], client_ip(request))
        if req.aiEnabled is not None:
            if not admin:
                raise HTTPException(status_code=403, detail="AI 开关仅管理员可调")
            conn.execute("UPDATE users SET ai_enabled = ? WHERE id = ?",
                         (1 if req.aiEnabled else 0, user_id))
            audit(conn, user, "user.ai_toggle", "user", user_id,
                  f"{target['name']} → {'开通' if req.aiEnabled else '停用'}", client_ip(request))
        if "aiDailyLimit" in req.model_fields_set:
            # Round44：按用户每日上限。model_fields_set 区分「没传」与「显式 null」——
            # null = 清除覆盖回跟随全局；0 = 不限；N = N 次。仅 admin。
            if not admin:
                raise HTTPException(status_code=403, detail="AI 限额仅管理员可调")
            v = None if req.aiDailyLimit is None else max(0, min(100000, int(req.aiDailyLimit)))
            conn.execute("INSERT INTO ai_prefs (user_id) VALUES (?) ON CONFLICT(user_id) DO NOTHING",
                         (user_id,))
            conn.execute("UPDATE ai_prefs SET daily_limit = ? WHERE user_id = ?", (v, user_id))
            audit(conn, user, "user.ai_limit", "user", user_id,
                  f"{target['name']} → {'跟随全局' if v is None else ('不限' if v == 0 else f'每日 {v} 次')}",
                  client_ip(request))
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return {"ok": True, "user": row_to_user(row)}
    finally:
        conn.close()


def _reassign_rows(conn, table: str, key: str, from_user: str, to_user: str) -> None:
    """转移成员数据时，把一张表里属于 from_user 的行改挂到 to_user 名下。
    只用于主键里带用户的表（周报索引 (week, user_id)、导入指纹 (user_id, fingerprint)）：
    to_user 已有同一条时保留 to_user 自己的、丢掉 from_user 的——直接 UPDATE 会撞唯一约束，
    整个删号事务跟着失败。table / key 只会是代码里写死的常量。"""
    conn.execute(f"DELETE FROM {table} WHERE user_id = ? AND {key} IN"
                 f" (SELECT {key} FROM {table} WHERE user_id = ?)", (from_user, to_user))
    conn.execute(f"UPDATE {table} SET user_id = ? WHERE user_id = ?", (to_user, from_user))


@app.delete("/api/users/{user_id}")
def delete_user(user_id: str, request: Request, mode: str = "purge", transfer_to: str = "",
                user: dict = Depends(get_current_user)):
    """M2：删除必须显式表态数据归属——purge（全量级联，不可逆）或
    transfer + transfer_to（笔记/笔记本/历史/分享/附件归属改挂另一活跃用户）。
    守卫从「不能删任何管理员」升级为「不能删最后一个管理员」（可先降级再删）。"""
    require(user, "user.delete")
    if user["id"] == user_id:
        raise HTTPException(status_code=400, detail="不能删除自己")
    if mode not in ("purge", "transfer"):
        raise HTTPException(status_code=400, detail="mode 仅支持 purge/transfer")
    conn = get_db()
    try:
        target = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="用户不存在")
        if target["role"] == "admin" and _active_admin_count(conn) <= 1:
            raise HTTPException(status_code=400, detail="不能删除最后一个管理员")
        purge_attach_paths = []
        if mode == "transfer":
            if not transfer_to or transfer_to == user_id:
                raise HTTPException(status_code=400, detail="transfer 必须指定有效的 transfer_to")
            dest = conn.execute("SELECT * FROM users WHERE id = ?", (transfer_to,)).fetchone()
            if not dest or (dest["status"] or "active") == "disabled":
                raise HTTPException(status_code=400, detail="接收用户不存在或已停用")
            # 内容归属迁移；个人凭据与个人配置（tokens/webhooks/sessions/invitations）不迁移、直接清。
            # AI 动手模式的操作记录跟着对话走（撤销时按「笔记现在的属主」核对，记录与笔记必须同一归属）。
            # （周报索引与导入指纹此前不在这份名单里，是守卫 TestRound55DeleteUserLeavesNothing
            # 第一次跑时抓出来的。）
            for t in ("notes", "notebooks", "note_revisions", "links", "shares",
                      "note_vectors", "conversations", "messages", "attachments",
                      "templates", "agent_ops"):
                conn.execute("UPDATE " + t + " SET user_id = ? WHERE user_id = ?", (transfer_to, user_id))
            conn.execute("UPDATE open_write_log SET user_id = ?, token_id = '' WHERE user_id = ?",
                         (transfer_to, user_id))
            # 主键里带用户的两张表：接收人已有同一周 / 同一枚指纹时保留接收人的（否则唯一约束会让整个删号失败）
            _reassign_rows(conn, "weekly_reports", "week", user_id, transfer_to)
            _reassign_rows(conn, "import_fingerprints", "fingerprint", user_id, transfer_to)
            # 个人配置、个人用量与个人定时任务不迁移、当场清——不留给每小时自检兜底（那之前最长残留一小时，
            # 且自检会把它们记成「删除链漏收口」）。ai_task_runs 通过外键 ON DELETE CASCADE 同步清理。
            for t in ("ai_prefs", "ai_usage", "ai_tasks"):
                conn.execute("DELETE FROM " + t + " WHERE user_id = ?", (user_id,))
        else:
            # purge：连带清理全部数据（含附件文件）。此处只收集文件名，真正删文件
            # 挪到 commit 之后——见下方注释。
            purge_attach_paths = [str(a["path"]) for a in conn.execute(
                "SELECT path FROM attachments WHERE user_id = ?", (user_id,)).fetchall()]
            # 审计 R5-M4：templates/ai_prefs/weekly_reports 也是用户级数据，
            # 此前两模式都不动它们 → 删号后留下无人认领的配置与模板（永久孤儿）。
            # Round55：agent_ops（AI 动手模式的操作记录，before_json 里是改动前的笔记全文）同理补上。
            # 守卫 test_api.TestRound55DeleteUserLeavesNothing 会自动检查所有带 user_id 的表——
            # 新增用户级表时漏在这里，那里会红。
            for t in ("notes", "notebooks", "note_revisions", "links", "shares",
                      "note_vectors", "conversations", "messages", "attachments",
                      "templates", "ai_prefs", "weekly_reports", "ai_usage",
                      "import_fingerprints", "agent_ops", "open_write_log", "ai_tasks"):
                conn.execute("DELETE FROM " + t + " WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM personal_tokens WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM webhooks WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM invitations WHERE created_by = ?", (user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        audit(conn, user, "user.delete", "user", user_id,
              f"{target['name']} mode={mode} transfer_to={transfer_to or '-'}", client_ip(request))
        conn.commit()
        # 附件文件必须在事务提交后才物理删除：先删文件而 commit 失败会回滚出
        # 「DB 仍引用附件行、磁盘文件已丢」的不可恢复状态（2026-09-29 审计 P0）。
        for name in purge_attach_paths:
            try:
                p = ATTACH_DIR / name
                if p.is_file():
                    p.unlink()
            except Exception as e:
                _quiet_log(f"账号删除时附件文件未回收（孤儿字节可手动清）：{e!r}")
        return {"ok": True, "mode": mode}
    finally:
        conn.close()


# ==================== M2：用户生命周期（状态/角色/会话/审计/邀请） ====================

class UserStatusRequest(BaseModel):
    status: str  # active | disabled


class UserRoleRequest(BaseModel):
    role: str


class InviteCreate(BaseModel):
    name: str
    days: int = 7


@app.put("/api/users/{user_id}/status")
def put_user_status(user_id: str, req: UserStatusRequest, request: Request,
                    user: dict = Depends(get_current_user)):
    """禁用（可逆）与删除（不可逆）分离——BookStack/Outline 同款。禁用即 cred bump 全端下线。"""
    require(user, "user.status")
    if req.status not in ("active", "disabled"):
        raise HTTPException(status_code=400, detail="status 仅支持 active/disabled")
    if req.status == "disabled" and user_id == user["id"]:
        raise HTTPException(status_code=400, detail="不能停用自己")
    conn = get_db()
    try:
        target = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="用户不存在")
        if req.status == "disabled" and target["role"] == "admin" and _active_admin_count(conn) <= 1:
            raise HTTPException(status_code=400, detail="不能停用最后一个管理员")
        conn.execute("UPDATE users SET status = ? WHERE id = ?", (req.status, user_id))
        if req.status == "disabled":
            bump_credential(conn, user_id)  # 全部会话即刻失效（无 keep）
        audit(conn, user, "user.status", "user", user_id,
              f"{target['name']} → {req.status}", client_ip(request))
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return {"ok": True, "user": row_to_user(row)}
    finally:
        conn.close()


@app.put("/api/users/{user_id}/role")
def put_user_role(user_id: str, req: UserRoleRequest, request: Request,
                  user: dict = Depends(get_current_user)):
    require(user, "user.role")
    if req.role not in ROLES:
        raise HTTPException(status_code=400, detail="role 仅支持 " + "/".join(ROLES))
    if user_id == user["id"]:
        raise HTTPException(status_code=400, detail="不能修改自己的角色（需另一位管理员操作）")
    conn = get_db()
    try:
        target = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="用户不存在")
        if target["role"] == "admin" and req.role != "admin" and _active_admin_count(conn) <= 1:
            raise HTTPException(status_code=400, detail="不能降级最后一个管理员")
        conn.execute("UPDATE users SET role = ? WHERE id = ?", (req.role, user_id))
        audit(conn, user, "user.role", "user", user_id,
              f"{target['name']}: {target['role']} → {req.role}", client_ip(request))
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return {"ok": True, "user": row_to_user(row)}
    finally:
        conn.close()


@app.get("/api/audit")
def audit_list(before: int = 0, limit: int = 50, target: str = "",
               user: dict = Depends(get_current_user)):
    """游标（id 倒序）分页；M3 控制台审计页数据源。target=用户 id 时看单人历史。"""
    require(user, "audit.read")
    limit = max(1, min(200, int(limit or 50)))
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT * FROM audit_log WHERE (? = 0 OR id < ?) AND (? = '' OR target_id = ?)"
            " ORDER BY id DESC LIMIT ?",
            (before, before, target, target, limit),
        ).fetchall()
    finally:
        conn.close()
    items = [{"id": r["id"], "ts": r["ts"], "actor": r["actor_name"] or r["actor_id"],
              "action": r["action"], "targetType": r["target_type"], "targetId": r["target_id"],
              "detail": r["detail"], "ip": r["ip"]} for r in rows]
    return {"ok": True, "items": items, "nextBefore": items[-1]["id"] if len(items) == limit else None}


def _session_rows(conn, user_id):
    return [{"sid": r["sid"] or "", "ua": r["user_agent"] or "", "ip": r["ip"] or "",
             "createdAt": r["created_at"], "lastUsedAt": r["last_used_at"] or r["created_at"]}
            for r in conn.execute(
                "SELECT * FROM sessions WHERE user_id = ?"
                " ORDER BY COALESCE(last_used_at, created_at) DESC", (user_id,)).fetchall()]


def _current_sid(request: Request, x_auth_token: str = "") -> str:
    tok = ((request.cookies.get(SESSION_COOKIE) or "") or x_auth_token or "").strip()
    if not tok:
        return ""
    conn = get_db()
    try:
        r = conn.execute("SELECT sid FROM sessions WHERE token_hash = ?", (_sha_secret(tok),)).fetchone()
    finally:
        conn.close()
    return (r["sid"] if r else "") or ""


@app.get("/api/sessions")
def sessions_mine(request: Request, x_auth_token: str = Header(default=""),
                  user: dict = Depends(get_current_user)):
    cur = _current_sid(request, x_auth_token)
    conn = get_db()
    try:
        items = _session_rows(conn, user["id"])
    finally:
        conn.close()
    for it in items:
        it["current"] = bool(cur) and it["sid"] == cur
    return {"ok": True, "items": items}


@app.delete("/api/sessions/{sid}")
def session_revoke(sid: str, request: Request, user: dict = Depends(get_current_user)):
    if not sid:
        raise HTTPException(status_code=400, detail="缺少 sid")
    conn = get_db()
    try:
        r = conn.execute("SELECT * FROM sessions WHERE sid = ?", (sid,)).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail="会话不存在")
        if r["user_id"] != user["id"]:
            require(user, "user.sessions.any")
        conn.execute("DELETE FROM sessions WHERE sid = ?", (sid,))
        audit(conn, user, "session.revoke", "session", sid, f"owner={r['user_id']}", client_ip(request))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


@app.post("/api/sessions/revoke-others")
def sessions_revoke_others(request: Request, user: dict = Depends(get_current_user)):
    tok = ((request.cookies.get(SESSION_COOKIE) or "") or (request.headers.get("X-Auth-Token") or "")).strip()
    conn = get_db()
    try:
        c = conn.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash <> ?", (user["id"], _sha_secret(tok)))
        n = c.rowcount
        audit(conn, user, "session.revoke_others", "user", user["id"], f"n={n}", client_ip(request))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "revoked": n}


@app.get("/api/users/{user_id}/sessions")
def user_sessions(user_id: str, user: dict = Depends(get_current_user)):
    if user_id != user["id"]:
        require(user, "user.sessions.any")
    conn = get_db()
    try:
        items = _session_rows(conn, user_id)
    finally:
        conn.close()
    return {"ok": True, "items": items}


@app.post("/api/invitations")
def invite_create(req: InviteCreate, request: Request, user: dict = Depends(get_current_user)):
    """邀请链接注册（M2 默认账号策略；M5 若接企微/钉钉 OIDC 再切换主路径）。"""
    require(user, "invitation.manage")
    name = (req.name or "").strip()[:40] or "受邀用户"
    days = max(1, min(30, int(req.days or 7)))
    token = secrets.token_urlsafe(16)
    iid = uuid.uuid4().hex
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO invitations (id, token, name, role, created_by, created_at, expires_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (iid, token, name, "user", user["id"], now_ms(), now_ms() + days * 86400000),
        )
        audit(conn, user, "invitation.create", "invitation", iid, f"{name} {days}d", client_ip(request))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "id": iid, "token": token, "url": "/index.html?invite=" + token}


@app.get("/api/invitations")
def invite_list(user: dict = Depends(get_current_user)):
    require(user, "invitation.manage")
    now = now_ms()
    conn = get_db()
    try:
        items = [{"id": r["id"], "name": r["name"], "role": r["role"], "token": r["token"],
                  "createdAt": r["created_at"], "expiresAt": r["expires_at"],
                  "state": ("used" if r["used_at"] else ("expired" if (r["expires_at"] or 0) < now else "active"))}
                 for r in conn.execute("SELECT * FROM invitations ORDER BY created_at DESC LIMIT 200").fetchall()]
    finally:
        conn.close()
    return {"ok": True, "items": items}


@app.delete("/api/invitations/{iid}")
def invite_delete(iid: str, request: Request, user: dict = Depends(get_current_user)):
    require(user, "invitation.manage")
    conn = get_db()
    try:
        c = conn.execute("DELETE FROM invitations WHERE id = ?", (iid,))
        if not c.rowcount:
            raise HTTPException(status_code=404, detail="邀请不存在")
        audit(conn, user, "invitation.revoke", "invitation", iid, "", client_ip(request))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


# ==================== 注册方式与待审核的申请（Round68） ====================
# 三档：invite 仅邀请 / approve 需管理员审核 / open 自由注册。规则见 registration.py。
# 四个接口都沿用「邀请管理」的管理员权限：管的都是「谁能加入」。

class RegistrationPolicyUpdate(BaseModel):
    mode: str


class RegistrationRejectRequest(BaseModel):
    reason: str = ""   # 可留空；申请人登录时看得到


def _has_users(conn) -> bool:
    return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


@app.get("/api/registration/policy")
def registration_policy_get(user: dict = Depends(get_current_user)):
    require(user, "invitation.manage")
    conn = get_db()
    try:
        pending = registration.pending_count(conn, now_ms())
    finally:
        conn.close()
    return {"ok": True, "mode": registration.normalize_mode(CFG.get("registration_mode")),
            "pending": pending, "pendingCap": registration.PENDING_CAP}


@app.put("/api/registration/policy")
def registration_policy_put(req: RegistrationPolicyUpdate, request: Request,
                            user: dict = Depends(get_current_user)):
    require(user, "invitation.manage")
    mode = str(req.mode or "").strip().lower()
    if mode not in registration.MODES:
        raise HTTPException(status_code=400, detail="未知的注册方式")
    with AI_CFG_LOCK:
        old = registration.normalize_mode(CFG.get("registration_mode"))
        changed = mode != old
        if changed:
            # 同「个人 AI 服务限制」开关：先落盘再改内存——写盘失败时两边都保持原值，
            # 不留「这次生效、重启后悄悄变回去」的状态。值没变不写盘、不留审计。
            try:
                _write_top_level_scalar("registration_mode", mode)
            except OSError as e:
                _quiet_log(f"写入 registration_mode 失败：{e!r}")
                raise HTTPException(status_code=500,
                                    detail="这项设置没能写入配置文件，本次没有生效（请检查 config.yaml 是否可写）")
            CFG["registration_mode"] = mode
    if changed:
        conn = get_db()
        try:
            audit(conn, user, "registration.policy", "registration", "", f"{old} → {mode}", client_ip(request))
            conn.commit()
        finally:
            conn.close()
    return {"ok": True, "mode": mode}


@app.get("/api/registration/requests")
def registration_request_list(user: dict = Depends(get_current_user)):
    """待审核的申请（最早的在前，最多 200 条；不含口令哈希）。"""
    require(user, "invitation.manage")
    conn = get_db()
    try:
        items = registration.list_pending(conn, now_ms())
    finally:
        conn.close()
    return {"ok": True, "items": items}


@app.post("/api/registration/requests/{rid}/approve")
def registration_request_approve(rid: str, request: Request, user: dict = Depends(get_current_user)):
    """通过：按申请时设的口令哈希直接建号（普通成员），申请人随后用那个密码登录。"""
    require(user, "invitation.manage")
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        applied = registration.get_pending(conn, rid, now_ms())
        if applied is None:
            raise HTTPException(status_code=404, detail="这份申请不存在或已处理")
        if conn.execute("SELECT 1 FROM users WHERE name = ?", (applied["name"],)).fetchone():
            raise HTTPException(status_code=409,
                                detail=f"用户名「{applied['name']}」已被占用，请先处理同名账号，或拒绝这份申请")
        uid = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO users (id, name, role, salt, pass_hash, created_at, created_by)"
            " VALUES (?,?,?,?,?,?,?)",
            (uid, applied["name"], "user", applied["salt"], applied["pass_hash"], now_ms(), user["id"]))
        conn.execute("DELETE FROM registration_requests WHERE id = ?", (rid,))
        audit(conn, user, "registration.approve", "registration_request", rid, applied["name"], client_ip(request))
        audit(conn, user, "user.create", "user", uid, f"{applied['name']} role=user via=approve", client_ip(request))
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        return {"ok": True, "user": row_to_user(row)}
    finally:
        conn.close()


@app.post("/api/registration/requests/{rid}/reject")
def registration_request_reject(rid: str, request: Request,
                                req: Optional[RegistrationRejectRequest] = None,
                                user: dict = Depends(get_current_user)):
    """拒绝：不删记录，留 7 天——申请人用账号密码登录时会看到「未通过」和原因。"""
    require(user, "invitation.manage")
    reason = registration.clean_text(req.reason if req else "", registration.REASON_MAX)
    conn = get_db()
    try:
        conn.execute("BEGIN IMMEDIATE")
        applied = registration.get_pending(conn, rid, now_ms())
        if applied is None:
            raise HTTPException(status_code=404, detail="这份申请不存在或已处理")
        registration.reject_request(conn, rid, reason, user["id"], now_ms())
        audit(conn, user, "registration.reject", "registration_request", rid,
              f"{applied['name']} reason={reason}", client_ip(request))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


# ==================== 凭据版本吊销（B1） ====================

def bump_credential(conn, user_id: str, keep_token: str = "") -> None:
    """递增 cred_version → 该用户全部旧会话失效（resolve_session 版本不等即拒）。
    keep_token 非空时把该会话同步到新值（改密者自己不被踢下线）。"""
    row = conn.execute("SELECT cred_version FROM users WHERE id = ?", (user_id,)).fetchone()
    newv = (row["cred_version"] if row and row["cred_version"] is not None else 1) + 1
    conn.execute("UPDATE users SET cred_version = ? WHERE id = ?", (newv, user_id))
    if keep_token:
        conn.execute("UPDATE sessions SET cred_version = ? WHERE token_hash = ?", (newv, _sha_secret(keep_token)))


# ==================== 改密 / 密保 ====================

@app.post("/api/auth/change-pass")
def change_pass(req: ChangePassRequest, request: Request, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
        if not req.oldPass:
            raise HTTPException(status_code=400, detail="必须提供明文原密码 oldPass（旧哈希通道已关闭）")
        # 安全专项自查（低危）：原密码校验此前没有任何失败限流——拿到会话（例如别人没锁屏的
        # 电脑）的人可以对着 change-pass 无限猜原密码。复用登录失败的窗口锁定（同库同规则、
        # 阈值随来源可信度：局域网 20 次/10 分钟、公网 5 次/10 分钟），键按用户隔离。
        ip = client_ip(request)
        lock_key = "pw:" + user["id"]
        if lock_state(conn, lock_key, ip, lock_limit_for(ip)):
            raise HTTPException(status_code=429, detail="原密码错误次数过多，请稍后再试")
        if not verify_pass(row["pass_hash"], row["salt"], req.oldPass):
            record_attempt(conn, lock_key, ip, False)
            conn.commit()
            raise HTTPException(status_code=401, detail="原密码错误")
        record_attempt(conn, lock_key, ip, True)
        check_pass_len(req.newPass)
        new_salt, new_hash = new_pass_fields(req.newPass)
        conn.execute("UPDATE users SET pass_hash = ?, salt = ? WHERE id = ?", (new_hash, new_salt, user["id"]))
        # B1：改密一把吊销其余会话，保留当前（cred_version 机制，见 bump_credential）。
        # 批1 热修：当前会话令牌 cookie 优先（原只认 x-auth-token 头——浏览器 cookie 用户
        # 改完密必被踢下线）。
        bump_credential(conn, user["id"],
                        ((request.cookies.get(SESSION_COOKIE) or "")
                         or (request.headers.get("x-auth-token") or "")).strip())
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


# ==================== 笔记（增量保存 POST /api/notes/sync；全量覆盖端点 2026-09-20 移除） ====================

SYNC_MAX_BATCH_ITEMS = 500


class NotesDelta(BaseModel):
    """增量保存负载：只含**变更过**的条目 + **显式**的删除 id。

    2026-08-22 审计后新增，取代前端对 PUT /api/notes 的全量覆盖调用。
    关键差别：服务端不再从「负载里没有某条」推断删除 ——
      · 两台设备各改各的笔记时互不干扰（此前后到的请求会整体覆盖前一台的全部改动）；
      · 前端 state 万一因 bug 变空，也不会把整库清掉；
      · 带 updatedAt 单调守卫，fire-and-forget 请求乱序到达时不会用旧快照压掉新数据。
    """
    upsertNotebooks: list = Field(default_factory=list, max_length=SYNC_MAX_BATCH_ITEMS)
    upsertNotes: list = Field(default_factory=list, max_length=SYNC_MAX_BATCH_ITEMS)
    deleteNotebookIds: list = Field(default_factory=list, max_length=SYNC_MAX_BATCH_ITEMS)
    deleteNoteIds: list = Field(default_factory=list, max_length=SYNC_MAX_BATCH_ITEMS)
    # 新客户端随删除意图带上删除前版本；旧客户端不带时保留兼容行为。
    deleteNoteVersions: Optional[dict[str, StrictInt]] = Field(default=None, max_length=SYNC_MAX_BATCH_ITEMS)
    # Round51：客户端标记（"web" / "android"）——服务端据此记「最近一次写正文的来源」。
    # 不带 = 来源未记录（旧客户端），不影响保存。
    client: Optional[str] = None


def _as_int(v, default: int) -> int:
    """防御性取整：客户端字段类型不可信，字符串数字以外一律落默认值，
    绝不让 TypeError/ValueError 穿出 sync 循环把整批打成 500（审计 #19）。"""
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _sync_timestamp(v, default: int, ceiling: int) -> int:
    """A device with a future clock must not make later edits permanently stale."""
    return min(max(_as_int(v, default), 0), ceiling)


def _nb_values(nb: dict, user_id: str) -> tuple:
    """笔记本 dict → INSERT 参数元组（单一数据源，供 sync / PUT / bootstrap 共用）"""
    now = now_ms()
    return (
        str(nb.get("id") or uuid.uuid4().hex),
        user_id,
        str(nb.get("name") or "未分类"),
        # 审计 R5-L9：createdAt 也必须钳到「不超过服务端当前时刻」——未来时间戳会让该
        # 笔记本在 ORDER BY created_at 的归队逻辑（回收站恢复归入第一个笔记本等）里永久失真。
        _sync_timestamp(nb.get("createdAt"), now, now),
    )


def _note_values(n: dict, user_id: str) -> tuple:
    """笔记 dict → INSERT 参数元组（顺序与下方 SQL 列顺序一致）。
    Round51 起 SQL 末尾还有 content_source / ai_excluded 两列，随请求而定，由 sync 循环接着拼。"""
    tags = n.get("tags")
    if not isinstance(tags, list):
        tags = []
    received_at = now_ms()
    return (
        str(n.get("id") or uuid.uuid4().hex),
        user_id,
        str(n.get("notebookId") or ""),
        str(n.get("title") or ""),
        str(n.get("content") or ""),
        json.dumps([str(t) for t in tags], ensure_ascii=False),
        1 if n.get("titleEdited") else 0,
        _sync_timestamp(n.get("createdAt"), received_at, received_at),
        _sync_timestamp(n.get("updatedAt"), received_at, received_at),
    )


def _same_sync_note(cur, vals: tuple) -> bool:
    """只比较本次 upsert 真能改写的字段。旧客户端不传 aiExcluded 时保留库内值。"""
    return (cur["notebook_id"] == vals[2] and cur["title"] == vals[3] and cur["content"] == vals[4]
            and _tags_of(cur["tags"]) == _tags_of(vals[5]) and bool(cur["title_edited"]) == bool(vals[6])
            and (not vals[11] or cur["ai_excluded"] == vals[10]))


NOTE_UPSERT_SQL = (
    "INSERT INTO notes (id, user_id, notebook_id, title, content, tags, title_edited,"
    " created_at, updated_at, content_source, ai_excluded) VALUES (?,?,?,?,?,?,?,?,?,?,?)"
    " ON CONFLICT(id) DO UPDATE SET notebook_id=excluded.notebook_id, title=excluded.title,"
    " content=excluded.content, tags=excluded.tags, title_edited=excluded.title_edited,"
    # 同毫秒真改动依然接受，但不能让开放接口的旧 expectedUpdatedAt 继续有效。
    " updated_at=MAX(notes.updated_at + 1, excluded.updated_at),"
    # Round51「来自哪里」：正文或标题真变了才换来源。原样重发（比如只改了标签）保留上一次的
    # 来源——否则「导入的笔记在网页端改了个标签」会被记成网页端写的。
    " content_source = CASE WHEN notes.content IS excluded.content AND notes.title IS excluded.title"
    " THEN notes.content_source ELSE excluded.content_source END,"
    # Round51「不参与 AI」：没带 aiExcluded 字段的客户端（安卓旧版等）不修改这个开关。
    # VALUES 里的 ai_excluded 此时是占位的 0，靠这个绑定参数区分「带了 false」和「没带」。
    " ai_excluded = CASE WHEN ? THEN excluded.ai_excluded ELSE notes.ai_excluded END"
    " WHERE notes.user_id = excluded.user_id"  # 双保险：不允许跨用户覆写同 id
    # 2026-09-30 审计 R5-M3：回收站里的笔记不可被陈旧设备改写——否则 restore 出来的不是
    # 用户删掉的那份。删除通道走 deleteNoteIds/软删定时清理，upsert 一律不碰 deleted 行。
    " AND notes.deleted_at IS NULL"
    # 2026-09-30 审计 B2：陈旧判定原本只在 Python 里 SELECT 比 updated_at，而 sync 整段
    # 曾不是 BEGIN IMMEDIATE——WAL 下并发双方的读快照都早于对方提交，于是双双通过检查、
    # 后提交者静默覆盖先提交者，两边还都收到 applied（前端显示「已同步」）。把时间比较
    # 下推到这条语句里，覆盖与否由 SQLite 在写锁内一次性裁决，同毫秒并列时后来者胜。
    # （R5 起本端点已整体 BEGIN IMMEDIATE，读裁决同事务同锁，SQL 守卫保留作双保险。）
    # 同毫秒连续写会令版本短暂领先墙钟。只允许匹配到已发出的版本，不能直接信客户端未来时间。
    " AND notes.updated_at <= excluded.updated_at"
)


@app.get("/api/notes")
def get_notes(user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        notebooks = [
            row_to_notebook(r)
            for r in conn.execute("SELECT * FROM notebooks WHERE user_id = ? ORDER BY created_at", (user["id"],)).fetchall()
        ]
        notes = [
            row_to_note(r)
            for r in conn.execute("SELECT * FROM notes WHERE user_id = ? AND deleted_at IS NULL ORDER BY updated_at", (user["id"],)).fetchall()
        ]
        return {"ok": True, "notebooks": notebooks, "notes": notes}
    finally:
        conn.close()


# ---------- 保存后 AI 后台任务：有界队列 + 常驻 worker（2026-09-21 审计 Medium）----------
# 旧实现 sync 循环里每条变更笔记 spawn 2 个线程：批量导入数百篇会瞬间起数百线程，
# 各自开库连接、同时打爆 AI/embedding 上游。改为 2 个常驻 worker 顺序消费。
_BG_QUEUE: "queue.Queue" = queue.Queue(maxsize=2000)


def _bg_worker():
    while True:
        kind, uid, nid = _BG_QUEUE.get()
        try:
            if kind == "assist":
                _auto_assist_async(uid, nid)
            elif kind == "embed":
                _embed_note_async(uid, nid)
        except Exception as e:
            # 单任务失败放弃，worker 绝不能死；但要留痕（审计 R5 红线10）
            _quiet_log(f"后台队列任务失败 {kind} {nid}：{e!r}")
        finally:
            _BG_QUEUE.task_done()


for _i in range(2):
    threading.Thread(target=_bg_worker, daemon=True, name=f"bg-ai-worker-{_i}").start()


@app.post("/api/notes/sync")
def sync_notes(req: NotesDelta, user: dict = Depends(get_current_user)):
    """增量保存：upsert 变更条目 + 按 id 显式删除。未提及的条目一律不动。"""
    batch_size = sum(len(v or []) for v in (
        req.upsertNotebooks, req.upsertNotes, req.deleteNotebookIds, req.deleteNoteIds))
    if batch_size > SYNC_MAX_BATCH_ITEMS:
        raise HTTPException(status_code=413,
                            detail=f"单次同步最多 {SYNC_MAX_BATCH_ITEMS} 条，请拆分后重试")
    uid = user["id"]
    conn = get_db()
    try:
        applied = {"notebooks": 0, "notes": 0, "stale": 0, "deletedNotebooks": 0, "deletedNotes": 0}
        touched = []  # 阶段三：[(event, note_id)]，commit 后触发 Webhook（不阻塞保存）
        auto_assist_candidates = []  # 阶段2：新建/大改的笔记 id，commit 后触发后台 AI 助手

        # 2026-09-30 审计 R5：整段纳入 BEGIN IMMEDIATE——「SELECT 判定 → 写入」的读裁决
        # 处于同一事务同一写锁内，锁在入口一次性取得（原先隐式事务要到第一条 DML 才升写锁，
        # 中途 OperationalError 会留下「前半批已写、后半批失败」的半提交窗口）；
        # 锁等待超时改判 503 可重试，不再伪装成单条数据被拒。
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            raise HTTPException(status_code=503,
                                detail="服务器正忙，本次改动已保留在本机，请稍后自动重试")

        for idx, nb in enumerate(req.upsertNotebooks or []):
            # R6 审计 P2：upsertNotebooks 是无元素类型约束的 list——一条非 dict 元素会让
            # _nb_values 的 nb.get 冒泡 AttributeError → 整批 500 回滚，账号同步通道永久卡死。
            # 与 notes 通道（审计 #19/R5-M2）同构的 SAVEPOINT 单条容错；非字符串 id 同步
            # 对齐 notes 侧 R4 卫生口径，不再 str() 收编入库（缺 id 仍由服务端生成，向后兼容）。
            sp = f"sp_nb_{idx}"
            try:
                conn.execute(f"SAVEPOINT {sp}")
                if not isinstance(nb, dict):
                    raise ValueError("笔记本条目必须为对象")
                raw_nb_id = nb.get("id")
                if raw_nb_id is not None and (not isinstance(raw_nb_id, str) or not raw_nb_id):
                    raise ValueError("id 必须为非空字符串")
                c_nb = conn.execute(
                    "INSERT INTO notebooks (id, user_id, name, created_at) VALUES (?,?,?,?)"
                    " ON CONFLICT(id) DO UPDATE SET name = excluded.name"
                    " WHERE notebooks.user_id = excluded.user_id",
                    _nb_values(nb, uid),
                )
                # 2026-09-30 审计 B9：DO UPDATE 的 user_id 守卫可以把这条写入整条拦掉（id 属于别人），
                # 旧代码不看 rowcount 无条件 +=1 → 服务端「一条都没改」也回「已应用」。
                if c_nb.rowcount:
                    applied["notebooks"] += 1
                else:
                    applied["stale"] += 1
                conn.execute(f"RELEASE {sp}")
            except Exception:
                bad_nb_id = str(nb.get("id") or "?") if isinstance(nb, dict) else "?"
                applied.setdefault("rejected", []).append(bad_nb_id)
                try:
                    conn.execute(f"ROLLBACK TO {sp}")
                    conn.execute(f"RELEASE {sp}")
                except sqlite3.Error:
                    pass  # SAVEPOINT 本身没建起来（如锁死）：交由外层统一回滚
                continue

        note_versions = {}  # 为客户端回传已确认的版本，包括响应丢失后的同值重试
        sync_src = _sync_client_source(req.client)  # Round51：这批保存来自哪个客户端（没带 = 不记录）
        for idx, n in enumerate(req.upsertNotes or []):
            # 单条坏数据只跳过该条（计入 rejected 回显），绝不整批 500 回滚——
            # 否则一条畸形字段就能让该账号的同步通道永久卡死（审计 #19）
            sp = f"sp_note_{idx}"
            try:
                conn.execute(f"SAVEPOINT {sp}")
                raw_id = n.get("id") if isinstance(n, dict) else None
                if not isinstance(raw_id, str) or not raw_id:
                    # id 必须是非空字符串：非字符串曾被 str() 转成字面量串入库（审计 R4 卫生项）
                    raise ValueError("id 必须为非空字符串")
                # Round51：原有九个参数之后接着拼三个——来源码 / aiExcluded 的值 / 载荷里是否带了 aiExcluded
                vals = _note_values(n, uid) + (
                    sync_src, 1 if n.get("aiExcluded") else 0, 1 if "aiExcluded" in n else 0)
                note_id, incoming_updated = vals[0], vals[8]
                cur = conn.execute("SELECT id, user_id, updated_at, deleted_at, title, content, tags, content_source,"
                                   " notebook_id, title_edited, ai_excluded FROM notes WHERE id = ?", (note_id,)).fetchone()
                if cur is not None and cur["user_id"] != uid:
                    # 审计 R5 收口：归属检查前置到「存在即拒」——旧实现只拦 UPDATE 支路，
                    # id 已被 purge 的笔记会走 INSERT 支路被陈旧设备原样复活。
                    conn.execute(f"RELEASE {sp}")
                    continue  # 该 id 属于别人（或曾属于别人后被清理）：跳过，不报错也不覆写
                if cur is not None:
                    if cur["deleted_at"] is not None:
                        # R5-M3：回收站里的笔记不接受 upsert（内容改写须先 restore 再编辑），
                        # 否则陈旧设备会把回收站内容偷换掉，restore 出来的不是用户删掉的那份
                        applied["stale"] += 1
                        conn.execute(f"RELEASE {sp}")
                        continue
                    if incoming_updated <= cur["updated_at"] and _same_sync_note(cur, vals):
                        # 同值重发（含未收到上一次回包的旧客户端）按已保存确认，不重复留版或通知。
                        conn.execute(f"RELEASE {sp}")
                        note_versions[note_id] = cur["updated_at"]
                        applied["notes"] += 1
                        continue
                    if incoming_updated < cur["updated_at"]:
                        if _as_int(n.get("updatedAt"), -1) != cur["updated_at"]:
                            applied["stale"] += 1
                            conn.execute(f"RELEASE {sp}")
                            continue
                        # 客户端带回刚发出的逻辑版本，墙钟还没有追上，允许按同版本提交。
                        vals = (*vals[:8], cur["updated_at"], *vals[9:])
                res = conn.execute(NOTE_UPSERT_SQL, vals)
                if not res.rowcount:
                    # 守卫未放行（跨用户/时间戳陈旧）：本条按陈旧丢弃，
                    # 绝不改链、不发 note.updated 事件、不报「已应用」（审计 B2）
                    applied["stale"] += 1
                    conn.execute(f"RELEASE {sp}")
                    continue
                # 2026-09-30 审计 R5-M1：快照挪到写入裁决通过之后——旧实现快照发生在
                # rowcount==0 丢弃判定之前，被丢弃的写仍在 note_revisions 留下一版
                # 「从未生效的幽灵版本」，还会挤掉真实旧版。BEGIN IMMEDIATE 下 cur 即
                # 紧邻前态，与原「覆盖前快照」语义一致；内容相同不快照的约定不变。
                if cur is not None and (vals[3] != cur["title"] or vals[4] != cur["content"] or vals[5] != cur["tags"]):
                    _snapshot_revision_if_changed(conn, cur, uid)
                # 正文里的 [[..]] 链接关系重建（阶段二：保存即重建，反链/图谱即时准确）
                _rebuild_links(conn, uid, vals[0], vals[4])
                version = (conn.execute("SELECT updated_at FROM notes WHERE id = ?", (note_id,)).fetchone()[0]
                           if cur is not None and vals[8] == cur["updated_at"] else vals[8])
                conn.execute(f"RELEASE {sp}")
                note_versions[note_id] = version
                applied["notes"] += 1
                touched.append(("note.created" if cur is None else "note.updated", vals[0]))
                # 阶段2：新建或正文有大改 → 保存后触发「保存时 AI 助手」（后台线程，全部设防在其内部）
                if cur is None or vals[4] != cur["content"]:
                    auto_assist_candidates.append(vals[0])
            except Exception:
                # R5-M2：单条失败回滚自己的 SAVEPOINT——旧实现 upsert 已执行、_rebuild_links
                # 才抛，留下「内容已改、双链没重建」的半写状态照常 commit，还计入 rejected
                # 让客户端整批回脏重试。
                bad_id = str(n.get("id") or "?") if isinstance(n, dict) else "?"
                applied.setdefault("rejected", []).append(bad_id)
                try:
                    conn.execute(f"ROLLBACK TO {sp}")
                    conn.execute(f"RELEASE {sp}")
                except sqlite3.Error:
                    pass  # SAVEPOINT 本身没建起来（如锁死）：交由外层统一回滚
                continue

        for nb_id in req.deleteNotebookIds or []:
            # 删笔记本 → 其下笔记一并**移入回收站**（软删，30 天内可恢复），笔记本行本身仍删除
            doomed = [r["id"] for r in conn.execute(
                "SELECT id FROM notes WHERE notebook_id = ? AND user_id = ? AND deleted_at IS NULL",
                (str(nb_id), uid),
            ).fetchall()]
            c1 = conn.execute(
                "UPDATE notes SET deleted_at = ? WHERE notebook_id = ? AND user_id = ? AND deleted_at IS NULL",
                (now_ms(), str(nb_id), uid),
            )
            applied["deletedNotes"] += max(c1.rowcount, 0)
            c2 = conn.execute("DELETE FROM notebooks WHERE id = ? AND user_id = ?", (str(nb_id), uid))
            applied["deletedNotebooks"] += max(c2.rowcount, 0)
            for d_id in doomed:
                touched.append(("note.deleted", d_id))

        for note_id in req.deleteNoteIds or []:
            # 带版本的删除只允许删除客户端看到的那一版；恢复操作会推进版本，
            # 因而丢失响应的旧删除请求不会把已恢复笔记再次送回回收站。
            expected = None if req.deleteNoteVersions is None else req.deleteNoteVersions.get(str(note_id))
            row = conn.execute(
                "SELECT updated_at FROM notes WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
                (str(note_id), uid),
            ).fetchone()
            if req.deleteNoteVersions is not None and (row is None or expected != row["updated_at"]):
                applied["stale"] += 1
                applied.setdefault("staleDeleteNoteIds", []).append(str(note_id))
                continue
            if row is None:
                continue
            c = conn.execute(
                "UPDATE notes SET deleted_at = ? WHERE id = ? AND user_id = ? AND deleted_at IS NULL"
                + (" AND updated_at = ?" if req.deleteNoteVersions is not None else ""),
                (now_ms(), str(note_id), uid) + ((expected,) if req.deleteNoteVersions is not None else ()),
            )
            applied["deletedNotes"] += max(c.rowcount, 0)
            if c.rowcount:
                touched.append(("note.deleted", str(note_id)))

        conn.commit()
        # Webhook 事件（阶段三）：commit 后逐条触发；无配置时 fire 内部直接返回
        for ev, nid in touched:
            try:
                row = conn.execute("SELECT * FROM notes WHERE id = ?", (nid,)).fetchone()
                if row:
                    fire_webhooks_for_user(uid, ev, row_to_note(row))
            except Exception as e:
                # 审计 R5 红线10：派发失败不再无痕——webhook.log 是运维唯一现场
                LOGGER.warning("webhook 派发失败 %s %s: %r", ev, nid, e)
        # 阶段2：保存后自动 AI 助手（用户开了开关才会在内部真正执行；线程绝不阻塞保存响应）
        for nid in auto_assist_candidates:
            try:
                _BG_QUEUE.put_nowait(("assist", uid, nid))
                # 第四批：语义向量同步重建（配置了 embedding 才真正执行）
                _BG_QUEUE.put_nowait(("embed", uid, nid))
            except queue.Full:
                pass  # 队列满即丢弃：自动摘要/向量是增强能力，绝不反压保存主链路
                # （审计 R5 复核：满 2000 条属持续过载，worker 侧 _auto_assist/_embed 的
                # 失败留痕已补日志，过载可从 server.log 密度看出，不再逐条刷屏）
        if touched or applied["notebooks"] or applied["deletedNotebooks"]:
            my_v = _touch()  # 效率批：通知 SSE 长连接有数据更新（仅版本号，不含内容）；空同步不推
        else:
            my_v = _data_version()
        # v = 本次写入造成的（或当前）数据版本：前端对齐 SSE 基线，静音自回声
        return {"ok": True, "applied": applied, "v": my_v, "noteVersions": note_versions}
    finally:
        conn.close()


# 2026-09-20 移除 PUT /api/notes 全量覆盖端点：前端日常保存早已走 POST /api/notes/sync，
# 该路径先删后插，会绕过版本快照 / 双链重建 / Webhook 三联动（合法覆盖或被劫持的会话
# 都会让版本历史与图谱悄悄失真），且 bootstrap 迁移已下线，再无调用方。


# ==================== 阶段一：全文搜索 / 回收站 / 版本历史 / 附件 / AI（2026-09-11） ====================

def _user_tag_counts(conn, user_id: str, notebook_id: str = "") -> dict:
    """本人可见存活笔记的标签计数 {标签: 笔记数}。开放 API 与 AI 标签建议共用。"""
    counter = {}
    sql = f"SELECT tags FROM notes WHERE user_id = ? AND deleted_at IS NULL AND {_ai_visible_sql()}"
    args: list = [user_id]
    if notebook_id:
        sql += " AND notebook_id = ?"
        args.append(notebook_id)
    for r in conn.execute(sql, args):
        for t in _tags_of(r["tags"]):
            counter[t] = counter.get(t, 0) + 1
    return counter


ASSIST_KNOWN_TAGS_MAX = 40        # AI 标签建议最多带多少个已有标签
ASSIST_KNOWN_TAGS_CHARS = 600     # 已有标签清单的总字数上限（提示词体积封顶）


def _known_tags_for_assist(conn, user_id: str) -> list:
    """AI 标签建议参考的「已有标签」：按使用次数降序（同次数按名称），受条数与总字数双重封顶。
    Round51（对标 Memos 26.11.3）：建议优先落在已有标签上，避免同义标签越积越多。"""
    counts = _user_tag_counts(conn, user_id)
    out, used = [], 0
    for t in sorted(counts, key=lambda x: (-counts[x], x))[:ASSIST_KNOWN_TAGS_MAX]:
        if out and used + len(t) + 1 > ASSIST_KNOWN_TAGS_CHARS:
            break
        out.append(t)
        used += len(t) + 1
    return out


def _fts_match_expr(q: str):
    """**单个词**的查询 → FTS5 MATCH 表达式（bigram 分词后 AND 连接）。
    无有效 token（如单字查询）返回 None，调用方降级 LIKE。
    带空白的多个词不走这里：bigram_seg 会把空白两边的汉字连起来切片（「项目 预算」切出「目预」，
    正文里不会有），所以多词查询由 _search_notes_db 逐词 LIKE 匹配（Round52）。"""
    seg = bigram_seg(q).split()
    if not seg:
        return None
    return " AND ".join('"' + t.replace('"', '""') + '"' for t in seg[:24])


def _search_hit(r, q: str) -> dict:
    """笔记行 → 搜索命中项（含原文高亮片段）。片段直接在**原文**上定位（不是分段索引串），
    供前端 <mark> 高亮；查询串不连续命中时退而求其次找第一个词元。"""
    title = r["title"] or ""
    content = r["content"] or ""
    low_title, low_content, low_q = title.lower(), content.lower(), q.lower()
    pos = low_content.find(low_q)
    if pos < 0:
        # 先按拆好的词找（单字的词也算）；再退到连续的汉字 / 字母数字串
        for cand in _search_terms(q) + re.findall(r"[\u4e00-\u9fa5]{2,}|[a-z0-9]{2,}", low_q):
            pos = low_content.find(cand)
            if pos >= 0:
                break
    if pos >= 0:
        start = max(0, pos - 24)
        seg = content[start:pos + 56].replace("\n", " ")
        snippet = ("…" if start > 0 else "") + seg + ("…" if start + len(seg) < len(content) else "")
    else:
        snippet = re.sub(r"\s+", " ", content)[:60]
    # 标题/标签是否命中：按词判断（「工作 安排」只要标题含其中一个词就算标题命中）。
    # Round51：这两个标志同时是排序分层的依据，判断只在这里做一次。
    terms = _search_terms(q)
    title_hit = any(t in low_title for t in terms)
    tag_hit = any(t in str(tag).lower() for tag in _tags_of(r["tags"]) for t in terms)
    return {
        "id": r["id"],
        "notebookId": r["notebook_id"],
        "title": title,
        "titleHit": title_hit,
        "tagHit": tag_hit,
        "hitType": "标题" if title_hit else ("标签" if tag_hit else "正文"),
        "snippet": snippet,
        "tags": _tags_of(r["tags"]),
        "updatedAt": r["updated_at"],
        "content": content,  # AI 上下文要用；/api/search 响应里会剥掉
    }


def _search_terms(q: str) -> list:
    """查询串拆成的词（小写、按空白拆；拆不出就是整串）。
    Round52 起这也是**匹配口径**：多个词 = 每个词都要出现，一个词出现在标题 / 正文 / 标签任一处即可。
    前端本地即时过滤（core.js searchTerms / noteMatchesTerms）与此同口径。"""
    terms = [t for t in re.split(r"\s+", str(q or "").strip().lower()) if t]
    return terms or [str(q or "").strip().lower()]


def _search_tier(hit: dict) -> int:
    """命中项的相关度层（Round51）：0 = 标题里有查询词，1 = 只有标签命中，2 = 只有正文命中。
    依据是 _search_hit 算好的 titleHit / tagHit（判断只在那边做一次）。"""
    if hit.get("titleHit"):
        return 0
    return 1 if hit.get("tagHit") else 2


def _rank_search_hits(hits: list) -> list:
    """搜索结果按相关度排序（Round51，用户搜索与 AI 检索共用的唯一出口）。
    分三层：标题命中 > 标签命中 > 正文命中；同层保持传进来的顺序（按更新时间，新的在前）。
    sorted 是稳定排序，所以同层内「最近写的仍在最前」——只是标题/标签命中的会整体提到前面。
    纯函数、不碰数据库，便于单独测。"""
    return sorted(hits, key=_search_tier)


def _search_notes_db(conn, user_id: str, q: str, tag: str = "", notebook_id: str = "",
                     limit: int = 50, scope: str = "all", for_ai: bool = False) -> list:
    """全文搜索核心：单个词走 FTS5（bigram AND，精度优先）优先；FTS 不可用或查询无有效 token
    （单字/纯符号）时降级 LIKE 子串。多个词（带空白）逐词 LIKE、词间 AND（见函数内注释）。
    笔记本和父子标签先筛选，候选按相关度或更新时间排序后再取 limit 条。
    for_ai（Round51）：这批结果是要交给模型或外部应用的 → 整条链路（全文/标签/OCR/语义）
    都过滤掉「不参与 AI」的笔记。用户自己的搜索框传 False，照常搜得到。"""
    q = (q or "").strip()
    if not q:
        return []
    # Round52：按空白拆词。多个词 = 每个词都要出现（词间 AND），一个词出现在标题 / 正文 / 标签任一处
    # 即可。此前把整串当一个关键词——「项目 预算」只在正文里真的连着写出「项目 预算」（带空格）才命中。
    terms = _search_terms(q)
    multi = len(terms) > 1
    scope = scope if scope in ("all", "title", "body", "tag") else "all"
    where = "user_id = ? AND deleted_at IS NULL"
    args = [user_id]
    if for_ai:
        where += f" AND {_ai_visible_sql()}"
    if notebook_id:
        where += " AND notebook_id = ?"
        args.append(notebook_id)
    if tag:
        # 全文、逐词、纯标签补查和 OCR 共用 where，先筛选再取候选。
        where += " AND matches_tag(tags, ?)"
        args.append(tag)
    rows = []
    # 每个词的 LIKE 模式。通配符转义（审计 Low）：查 "100%" 不应命中 "100x"
    likes = ["%" + t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" for t in terms]
    # Round51 相关度排序：候选池按「标题命中的先来、同层新的先来」取，再在内存里分三层
    # （见 _rank_search_hits）。标题优先放进 SQL 是为了候选池（limit*3 条）不被大量
    # 较新的正文命中挤掉——否则很早以前写的那篇标题完全匹配的笔记根本进不了候选。
    title_first = ("CASE WHEN (" + " OR ".join(["lower(title) LIKE ? ESCAPE '\\'"] * len(terms))
                   + ") THEN 0 ELSE 1 END, ")
    # 多词不走 FTS（原因见 _fts_match_expr），直接逐词 LIKE
    match = None if multi else _fts_match_expr(q)
    if scope == "all" and match and FTS_AVAILABLE:
        try:
            rows = conn.execute(
                "SELECT n.* FROM notes_fts f JOIN notes n ON n.rowid = f.rowid"
                f" WHERE notes_fts MATCH ? AND {where}"
                " ORDER BY CASE WHEN lower(n.title) LIKE ? ESCAPE '\\' THEN 0 ELSE 1 END, n.updated_at DESC LIMIT ?",
                # 绑定参数严格按 SQL 文本顺序：WHERE 的在前，ORDER BY 里的 LIKE 模式其次，LIMIT 最后
                [match] + args + [likes[0], max(limit * 3, limit)],
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []  # MATCH 语法/表异常：落到下面的 LIKE 兜底
    if not rows or scope != "all":
        field_sql = {
            "title": "lower(title) LIKE ? ESCAPE '\\'",
            "body": "lower(content) LIKE ? ESCAPE '\\'",
            "tag": "lower(tags) LIKE ? ESCAPE '\\'",
            "all": "(lower(title) LIKE ? ESCAPE '\\' OR lower(content) LIKE ? ESCAPE '\\' OR lower(tags) LIKE ? ESCAPE '\\')",
        }[scope]
        # Round52：逐词 AND——每个词一组（全部范围时一组 = 标题 / 正文 / 标签任一处命中）
        cond = " AND ".join(f"({field_sql})" for _ in terms)
        field_args = [p for p in likes for _ in range(3 if scope == "all" else 1)]
        rows = conn.execute(
            f"SELECT * FROM notes WHERE {where} AND {cond}"
            + (f" ORDER BY {title_first}updated_at DESC LIMIT ?" if scope == "all" else " ORDER BY updated_at DESC LIMIT ?"),
            args + field_args + (likes if scope == "all" else []) + [max(limit * 3, limit)],
        ).fetchall()
    elif scope == "all":
        # FTS 只索引标题和正文；补入纯标签命中并去重，统一搜索才不会漏掉标签。
        seen_ids = {r["id"] for r in rows}
        tag_rows = conn.execute(
            f"SELECT * FROM notes WHERE {where} AND lower(tags) LIKE ? ESCAPE '\\'"
            " ORDER BY updated_at DESC LIMIT ?", args + [likes[0], max(limit * 3, limit)]).fetchall()
        rows.extend(r for r in tag_rows if r["id"] not in seen_ids)
    hits = []
    for r in rows:
        hit = _search_hit(r, q)
        if scope != "all":
            hit["hitType"] = {"title": "标题", "body": "正文", "tag": "标签"}[scope]
        hits.append(hit)
    # Round51：先排相关度再截到 limit——旧实现在上面循环里按时间序先截断，标题命中但
    # 写得早的笔记会被挤掉。OCR / 语义命中固定排在字面命中之后（它们是补充，不是主力）。
    # 限定范围（只搜标题 / 正文 / 标签）时不排相关度：范围已经是用户选的，保持「新的在前」。
    hits = _rank_search_hits(hits)[:limit] if scope == "all" else hits[:limit]
    # 第三批：图片 OCR 命中——附件抽出的文字匹配 → 归属到引用该附件的笔记（去重追加）。
    # q 为空时上面早已返回；这里只处理仍有余量的情况。
    if scope in ("all", "body") and q and len(hits) < limit:
        # OCR 命中归属改为一次取回该用户存活笔记在内存匹配——
        # 旧实现每个附件命中都对 notes.content 全表 LIKE 一次（N+1，审计 Low）
        # Round52：每个词都要在识别文字里出现（与正文匹配同口径）；LIKE 模式同上（已转义）
        ocr_cond = " AND ".join(["ocr_text LIKE ? ESCAPE '\\'"] * len(terms))
        arows = conn.execute(
            f"SELECT path FROM attachments WHERE user_id = ? AND ocr_text IS NOT NULL AND {ocr_cond}",
            [user_id] + likes,
        ).fetchall()
        if arows:
            seen = {h["id"] for h in hits}
            paths = [a["path"] for a in arows]
            for nrow in conn.execute(
                f"SELECT * FROM notes WHERE {where} ORDER BY updated_at DESC",
                args,
            ).fetchall():
                content = str(nrow["content"] or "")
                if nrow["id"] in seen or not any(p in content for p in paths):
                    continue
                seen.add(nrow["id"])
                hits.append(_search_hit(nrow, q))
                if len(hits) >= limit:
                    break
    # 第四批：混合语义检索——FTS/OCR 都没填满时，向量余弦补召回（语义近似但字面不同的笔记）。
    # 上游任何异常静默降级：FTS 结果本身就是完整答案，语义只是增强。
    if scope in ("all", "body") and q and len(hits) < limit and _embed_configured():
        try:
            seen = {h["id"] for h in hits}
            # 向量检索在内部截断，先将筛选范围外的向量排除，避免挤占补召回名额。
            if tag or notebook_id:
                seen.update(r[0] for r in conn.execute(
                    "SELECT note_id FROM note_vectors WHERE user_id = ?"
                    f" AND note_id NOT IN (SELECT id FROM notes WHERE {where})", [user_id] + args))
            for _score, r in _semantic_search(conn, user_id, q, limit - len(hits), seen, for_ai=for_ai):
                h = _search_hit(r, q)
                h["hitType"] = "语义"  # A1：语义召回打标——前端徽章区分「字面不同但意思相近」的结果（Joplin 3.7 融合模式）
                hits.append(h)
        except Exception as e:
            # 审计 R5 红线10：降级可以，无痕不行——「结果少了语义部分」必须能从日志看出
            _quiet_log(f"语义检索降级（仅回全文结果）：{e!r}")
    return hits


@app.get("/api/search")
def search_notes(q: str = "", tag: str = "", notebookId: str = "", limit: int = 50,
                 scope: str = "all",
                 user: dict = Depends(get_user_session_or_pat), request: Request = None):
    conn = get_db()
    try:
        try:
            lim = max(1, min(int(limit or 50), 100))
        except (TypeError, ValueError):
            lim = 50
        # Round51「不参与 AI」：没带登录会话、凭访问令牌进来的（MCP / 快捷指令等外部应用）
        # 读不到设了开关的笔记；用户自己在网页/安卓搜索框里搜，照常搜得到。
        is_pat = not _session_token_of(request)
        if is_pat:
            pat_nb = _pat_nb_id(user)
            if pat_nb:
                if notebookId and notebookId != pat_nb:
                    raise HTTPException(status_code=403, detail=PAT_NB_SCOPE_MSG)
                notebookId = pat_nb
        hits = _search_notes_db(conn, user["id"], q, tag=tag, notebook_id=notebookId,
                                limit=lim, scope=scope, for_ai=not _session_token_of(request))
        # 命中项里的 content 只服务于 AI 上下文，列表接口不下发（正文可能很长）
        public = [{k: v for k, v in h.items() if k != "content"} for h in hits]
        return {"ok": True, "hits": public}
    finally:
        conn.close()


def _begin_write(conn):
    """「读 → 留版本 → 写」之前先拿写锁；拿不到（忙等超时）回 503，而不是不明不白地失败。"""
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError:
        raise HTTPException(status_code=503, detail="服务器正忙，请稍后重试")


def next_note_timestamp(note) -> int:
    """服务端在写锁内为已有笔记生成新版本，同毫秒连续保存也要向前推进。"""
    return max(now_ms(), note["updated_at"] + 1)


def _overwrite_note(conn, note, user_id: str, *, content: str, source: str, title=None, tags=None):
    """在已持有的写锁内覆盖一篇笔记（只改一段 / 末尾追加 / 回到历史版本共用）：
    先把当前内容留一版，再写入并重建链接关系。调用方负责提交，以及提交后的通知。

    R6 审计 P2：写语句带 user_id 守卫——归属只在入口 SELECT 查过一次，
    与 delete_user transfer 并发时不至于把别家笔记改写（对齐 _purge_one/note_pin 口径）。"""
    _snapshot_revision_if_changed(conn, note, user_id)
    ts = next_note_timestamp(note)
    c = conn.execute(
        "UPDATE notes SET title = ?, content = ?, tags = ?, updated_at = ?, content_source = ?"
        " WHERE id = ? AND user_id = ?",
        (note["title"] if title is None else title, content, note["tags"] if tags is None else tags,
         ts, source, note["id"], user_id),
    )
    if not c.rowcount:
        raise HTTPException(status_code=404, detail="笔记不存在")
    _rebuild_links(conn, user_id, note["id"], content)
    return ts


def _snapshot_revision_if_changed(conn, cur, user_id: str):
    """笔记即将被覆盖前，把当前内容存入 note_revisions。
    与最近一版完全相同则跳过（防 300ms 自动保存把版本表刷爆）；每篇最多 REVISIONS_KEEP 版。"""
    latest = conn.execute(
        "SELECT title, content, tags FROM note_revisions WHERE note_id = ? ORDER BY id DESC LIMIT 1",
        (cur["id"],),
    ).fetchone()
    if latest and latest["title"] == cur["title"] and latest["content"] == cur["content"] \
            and latest["tags"] == cur["tags"]:
        return
    # Round51：这一版的「来源」= 写下这份内容的上一次保存的来源（笔记上的 content_source），
    # 不是「谁覆盖了它」——留版本存的是被替换掉的旧内容，来源要跟着内容走。
    conn.execute(
        "INSERT INTO note_revisions (note_id, user_id, title, content, tags, created_at, source)"
        " VALUES (?,?,?,?,?,?,?)",
        (cur["id"], user_id, cur["title"], cur["content"], cur["tags"], now_ms(),
         cur["content_source"] if "content_source" in cur.keys() else None),
    )
    conn.execute(
        "DELETE FROM note_revisions WHERE note_id = ? AND id NOT IN "
        "(SELECT id FROM note_revisions WHERE note_id = ? ORDER BY id DESC LIMIT ?)",
        (cur["id"], cur["id"], REVISIONS_KEEP),
    )


def _owned_alive_note(conn, note_id: str, user_id: str):
    row = conn.execute("SELECT * FROM notes WHERE id = ? AND user_id = ?", (note_id, user_id)).fetchone()
    if not row or row["deleted_at"]:
        raise HTTPException(status_code=404, detail="笔记不存在")
    return row


# ---- 不参与 AI（Round51，design/round51-note-ai-exclusion.html 方案 A：单篇开关）----
# 用户把某篇笔记设为「不参与 AI」后，它的标题和正文不会再发给任何模型、向量或外部应用。
# 收口约定（AGENTS 12）：
#   · 按 id 取 → 走 _ai_readable_note（agent 场景走 _agent_owned_note，它在内部判同一开关）；
#   · 按条件查 → 查询里必须带 AI_VISIBLE_SQL（检索入口 _search_notes_db(for_ai=True) 已代劳）。
# 用户自己的搜索、列表、分享、导出、多端同步、回收站不受影响——那是用户在看，不是 AI 在读。
# 每一处都有守卫测试（test_api.TestRound51NoteAiExcluded），新增取数点漏了会红。
AI_VISIBLE_SQL = "ai_excluded = 0"
AI_EXCLUDED_MSG = "这篇笔记已设为「不参与 AI」，AI 助手不会读取它"


def _ai_visible_sql(alias: str = "") -> str:
    """笔记本身与所在笔记本均未设为「不参与 AI」的 SQL 条件（规则 12 单一数据源）。"""
    p = (alias + ".") if alias else ""
    return (
        f"({p}ai_excluded = 0 AND NOT EXISTS ("
        f"SELECT 1 FROM notebooks _nb_ai WHERE _nb_ai.id = {p}notebook_id"
        f" AND _nb_ai.user_id = {p}user_id AND COALESCE(_nb_ai.ai_excluded, 0) = 1))"
    )


def _ai_readable_note(conn, note_id: str, user_id: str):
    """AI 场景按 id 取笔记。不存在/已删/不属于本人/不参与 AI（含所在笔记本）一律 400（与 agent 口径一致）。"""
    row = conn.execute(
        f"SELECT * FROM notes WHERE id = ? AND user_id = ? AND deleted_at IS NULL AND {_ai_visible_sql()}",
        (note_id, user_id)).fetchone()
    if not row:
        raise HTTPException(status_code=400, detail=AI_EXCLUDED_MSG)
    return row


def _is_ai_excluded(row, conn=None) -> bool:
    """单篇笔记或其所在笔记本是否设为「不参与 AI」。传 conn 时一并核对笔记本开关。"""
    if bool(row["ai_excluded"]) if "ai_excluded" in row.keys() else False:
        return True
    if conn is not None and "notebook_id" in row.keys() and row["notebook_id"]:
        nb = conn.execute(
            "SELECT ai_excluded FROM notebooks WHERE id = ? AND user_id = ?",
            (row["notebook_id"], row["user_id"]),
        ).fetchone()
        if nb and nb["ai_excluded"]:
            return True
    return False


def _revision_list_data(conn, note) -> dict:
    """笔记的历史版本列表（会话端与开放接口共用）：items 从新到旧，current = 当前这一版的来源。"""
    rows = conn.execute(
        "SELECT id, title, created_at, length(content) AS clen, source FROM note_revisions"
        " WHERE note_id = ? ORDER BY id DESC",
        (note["id"],),
    ).fetchall()
    return {"items": [
        {"id": r["id"], "title": r["title"], "charLen": int(r["clen"] or 0), "createdAt": r["created_at"],
         "source": r["source"], "sourceText": note_source_text(r["source"])}
        for r in rows
    ], "current": {"source": note["content_source"], "sourceText": note_source_text(note["content_source"])}}


def _revision_pick(conn, note_id: str, rid):
    """要恢复到的那一版：rid 为 None = 最新一版（「回到上一版」）。"""
    if rid is None:
        rev = conn.execute(
            "SELECT * FROM note_revisions WHERE note_id = ? ORDER BY id DESC LIMIT 1", (note_id,)
        ).fetchone()
        if not rev:
            raise HTTPException(status_code=400, detail="这篇笔记还没有历史版本，无法回到上一版")
    else:
        rev = conn.execute(
            "SELECT * FROM note_revisions WHERE id = ? AND note_id = ?", (rid, note_id)
        ).fetchone()
        if not rev:
            raise HTTPException(status_code=404, detail="版本不存在")
    return rev


def _revision_restore(conn, note, rid, user_id: str):
    """把笔记恢复到某一版历史（rid=None = 最新一版）。在已持有的写锁内执行，返回被恢复的那一版。
    恢复前先把当前内容留一版：误恢复还能再恢复回来——恢复本身可撤销。会话端与开放接口共用。"""
    rev = _revision_pick(conn, note["id"], rid)
    _overwrite_note(conn, note, user_id, content=rev["content"], title=rev["title"], tags=rev["tags"],
                    source=NOTE_SRC_ROLLBACK)
    return rev


@app.get("/api/notes/{note_id}/revisions")
def revision_list(note_id: str, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        note = _owned_alive_note(conn, note_id, user["id"])
        return {"ok": True, **_revision_list_data(conn, note)}
    finally:
        conn.close()


@app.get("/api/notes/{note_id}/revisions/{rid}")
def revision_get(note_id: str, rid: int, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        _owned_alive_note(conn, note_id, user["id"])
        row = conn.execute(
            "SELECT * FROM note_revisions WHERE id = ? AND note_id = ?", (rid, note_id)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="版本不存在")
        return {"ok": True, "revision": {
            "id": row["id"], "title": row["title"], "content": row["content"],
            "tags": _tags_of(row["tags"]), "createdAt": row["created_at"],
            "source": row["source"], "sourceText": note_source_text(row["source"]),
        }}
    finally:
        conn.close()


@app.post("/api/notes/{note_id}/revisions/{rid}/restore")
def revision_restore(note_id: str, rid: int, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        # R6 审计 P2：「读→快照→写」收进同一写锁——归属 SELECT 与快照 SELECT 都发生在
        # 任何 DML 之前（legacy 模式下 SELECT 不开事务），并发 sync 合法覆盖后本 UPDATE
        # 仍无条件顶掉新内容，且被覆盖那份永不进版本历史（与 sync 同型，sync 已修）。
        _begin_write(conn)
        note = _owned_alive_note(conn, note_id, user["id"])
        # 回滚前先把当前内容存一版：误回滚还能再滚回来（回滚本身可撤销）
        _revision_restore(conn, note, rid, user["id"])
        conn.commit()
        _touch()  # 内容变了要通知其他设备实时刷（审计 #5 漏 _touch 的四处之一）
        row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        return {"ok": True, "note": row_to_note(row)}
    finally:
        conn.close()


@app.get("/api/trash")
def trash_list(user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        # 第四轮优化：purge 移出请求路径（每小时线程 + 启动时已覆盖），
        # 否则每次左栏角标刷新都夹一次写事务
        rows = conn.execute(
            "SELECT * FROM notes WHERE user_id = ? AND deleted_at IS NOT NULL ORDER BY deleted_at DESC",
            (user["id"],),
        ).fetchall()
        items = [{
            "id": r["id"], "notebookId": r["notebook_id"], "title": r["title"],
            "tags": _tags_of(r["tags"]),
            "deletedAt": r["deleted_at"], "updatedAt": r["updated_at"],
            "charLen": len(r["content"] or ""),
        } for r in rows]
        return {"ok": True, "items": items, "ttlDays": TRASH_TTL_MS // 86400000}
    finally:
        conn.close()


def _trash_restore(conn, note_id: str, user_id: str) -> dict:
    """回收站恢复公共实现（会话侧 /api/trash + PAT 通道 /api/open/v1 共用，规则 11 单一数据源）：
    原笔记本已删则归入第一个笔记本，一个都没有则补建「默认笔记本」。
    写语句自带 user_id 守卫（R6 审计口径：归属不能只信入口 SELECT）。"""
    _begin_write(conn)
    note = _restore_trashed_note(conn, note_id, user_id)
    conn.commit()
    return note


def _restore_trashed_note(conn, note_id: str, user_id: str) -> dict:
    """调用方持写锁。AI 撤销删除也走同样的归属、版本和分享处理，不在批次中途提交。"""
    row = conn.execute(
        "SELECT * FROM notes WHERE id = ? AND user_id = ? AND deleted_at IS NOT NULL",
        (note_id, user_id),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="回收站中没有这篇笔记")
    nb_id = row["notebook_id"]
    nb = conn.execute(
        "SELECT id FROM notebooks WHERE id = ? AND user_id = ?", (nb_id, user_id)
    ).fetchone() if nb_id else None
    if not nb:
        # 原笔记本已删：归入第一个笔记本；一个都没有则补建「默认笔记本」
        first = conn.execute(
            "SELECT id FROM notebooks WHERE user_id = ? ORDER BY created_at LIMIT 1", (user_id,)
        ).fetchone()
        if first:
            nb_id = first["id"]
        else:
            nb_id = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO notebooks (id, user_id, name, created_at) VALUES (?,?,?,?)",
                (nb_id, user_id, "默认笔记本", now_ms()),
            )
    c = conn.execute(
        "UPDATE notes SET deleted_at = NULL, notebook_id = ?, updated_at = ?"
        " WHERE id = ? AND user_id = ? AND deleted_at IS NOT NULL",
        (nb_id, next_note_timestamp(row), note_id, user_id),
    )
    if not c.rowcount:
        raise HTTPException(status_code=404, detail="回收站中没有这篇笔记")
    # 2026-11 安全专项自查（低危）：笔记在回收站期间分享链接是打不开的，恢复后旧链接不应
    # 悄悄复活——删除这段时间里用户多半已忘了它曾被分享过。恢复出来的笔记默认私有，
    # 要继续分享需重新创建（与彻底删除时清 shares 的做法对齐）。
    conn.execute("DELETE FROM shares WHERE note_id = ? AND user_id = ?", (note_id, user_id))
    r2 = conn.execute("SELECT * FROM notes WHERE id = ? AND user_id = ?", (note_id, user_id)).fetchone()
    return row_to_note(r2)


@app.post("/api/trash/{note_id}/restore")
def trash_restore(note_id: str, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        note = _trash_restore(conn, note_id, user["id"])
    finally:
        conn.close()
    _touch()  # 回收站恢复影响所有设备的列表（审计 #5）
    return {"ok": True, "note": note}


def _purge_one(conn, note_id: str, user_id: str) -> int:
    c = conn.execute("DELETE FROM notes WHERE id = ? AND user_id = ? AND deleted_at IS NOT NULL",
                     (note_id, user_id))
    if c.rowcount:
        conn.execute("DELETE FROM note_revisions WHERE note_id = ?", (note_id,))
        conn.execute("DELETE FROM note_vectors WHERE note_id = ?", (note_id,))
        conn.execute("DELETE FROM links WHERE note_id = ? OR target_note_id = ?", (note_id, note_id))
        conn.execute("DELETE FROM shares WHERE note_id = ?", (note_id,))
    return max(c.rowcount, 0)


@app.delete("/api/trash/{note_id}")
def trash_purge(note_id: str, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        n = _purge_one(conn, note_id, user["id"])
        conn.commit()
        if not n:
            raise HTTPException(status_code=404, detail="回收站中没有这篇笔记")
        _touch()  # 彻底删除同样要通知其他设备刷新（审计 #5）
        return {"ok": True}
    finally:
        conn.close()


@app.post("/api/trash/empty")
def trash_empty(user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        ids = [r["id"] for r in conn.execute(
            "SELECT id FROM notes WHERE user_id = ? AND deleted_at IS NOT NULL", (user["id"],)
        ).fetchall()]
        for i in ids:
            _purge_one(conn, i, user["id"])
        conn.commit()
        if ids:
            _touch()  # 清空回收站后其他设备列表要刷新（审计 #5）
        return {"ok": True, "purged": len(ids)}
    finally:
        conn.close()


# ---------- 附件（原始字节流上传，免 multipart 依赖） ----------
ATTACH_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
ALLOWED_ATTACH_EXTS = ATTACH_IMAGE_EXTS | {
    ".pdf", ".txt", ".md", ".csv", ".docx", ".xlsx", ".pptx", ".zip",
}
# svg 明确不在白名单：内联 SVG 可携带脚本，公开直链下是 XSS 载体
ATTACH_MAX_BYTES = 10 * 1024 * 1024
ATTACH_QUOTA_BYTES = int(CFG.get("attachments_quota_mb", 1024)) * 1024 * 1024
ATTACH_MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
    ".pdf": "application/pdf", ".txt": "text/plain", ".md": "text/markdown",
    ".csv": "text/csv",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".zip": "application/zip",
}


def _image_magic_ok(ext: str, head: bytes) -> bool:
    """图片扩展名做魔数校验：防止把任意内容改名成 .png 绕过白名单。"""
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".gif":
        return head[:6] in (b"GIF87a", b"GIF89a")
    if ext == ".webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext == ".bmp":
        return head.startswith(b"BM")
    return True


def _persist_attachment(aid: str, rel: str, ext: str, dest: Path, filename: str, user_id: str, body: bytes):
    """写盘 + 落库。同步函数：经 run_in_threadpool 调用——async 端点里直接写盘/写库
    会把事件循环卡到磁盘写完为止（≤10MB，busy 时更久，审计 #10）。"""
    conn = get_db()
    written = False
    try:
        conn.execute("BEGIN IMMEDIATE")
        used = int(conn.execute(
            "SELECT COALESCE(SUM(size),0) FROM attachments WHERE user_id=?", (user_id,)).fetchone()[0])
        if ATTACH_QUOTA_BYTES and used + len(body) > ATTACH_QUOTA_BYTES:
            raise HTTPException(status_code=413, detail="附件总量已达到配额，请先清理未引用附件")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(body)
        written = True
        conn.execute(
            "INSERT INTO attachments (id, user_id, filename, path, size, mime, created_at) VALUES (?,?,?,?,?,?,?)",
            (aid, user_id, filename, rel, len(body),
             ATTACH_MIME.get(ext, "application/octet-stream"), now_ms()),
        )
        conn.commit()
        written = False  # 行已落库，文件必须留下
    finally:
        conn.close()
        if written:
            # 2026-09-30 审计 B8：INSERT/commit 失败（锁竞争、配额并发抢占）会回滚掉附件行，
            # 字节却留在磁盘 —— 不进配额统计、不被未引用清理看到、导出也不带，成了隐形占用。
            try:
                dest.unlink(missing_ok=True)
            except Exception as e:
                _quiet_log(f"附件回滚删文件失败（留隐形占用）{dest.name}：{e!r}")


@app.post("/api/attachments/{filename}")
async def upload_attachment(filename: str, request: Request, user: dict = Depends(get_current_user)):
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_ATTACH_EXTS:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型: {ext or '(无扩展名)'}")
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="空文件")
    if len(body) > ATTACH_MAX_BYTES:
        raise HTTPException(status_code=413, detail="文件超过 10MB 上限")
    if ext in ATTACH_IMAGE_EXTS and not _image_magic_ok(ext, body[:16]):
        raise HTTPException(status_code=400, detail="文件内容与扩展名不符")
    month = time.strftime("%Y%m")
    aid = uuid.uuid4().hex
    rel = f"{month}/{aid}{ext}"
    dest = ATTACH_DIR / month / (aid + ext)
    await run_in_threadpool(_persist_attachment, aid, rel, ext, dest, Path(filename).name, user["id"], body)
    # 第三批：图片附件 → 后台 OCR（配置了视觉服务才真正执行；有界池，不阻塞上传）
    _OCR_EXECUTOR.submit(_ocr_async, aid)
    return {"ok": True, "id": aid, "url": "/attachments/" + rel, "size": len(body)}


# ---------- 图片 OCR（第三批：多模态视觉模型抽取文字，进全文搜索） ----------

# R7 审计 D7-001：OCR 从「每附件裸开线程」改为有界线程池——批量导入几百张图曾可
# 瞬时制造几百个线程（webhook R5-B4、保存助手 _BG_QUEUE 都已收口，这是最后一个
# 漏网点）。worker 上限 × 单图 ≤8MB（配合下方「拿槽后才读盘」）把 OCR 环节的
# 瞬时内存钉死在 ~16MB，排队中的只是附件 id。
_OCR_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="jianji-ocr")

def _ocr_upstream(cfg: dict, image_bytes: bytes, mime: str) -> str:
    """视觉模型抽文字（OpenAI 兼容 chat/completions + image_url data URL）。独立函数便于测试 mock。"""
    b64 = base64.b64encode(image_bytes).decode("ascii")
    payload = {
        "model": cfg["vision_model"],
        "stream": False,
        "temperature": 0,
        "max_tokens": 1000,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": "Extract all text visible in this image. Output only the extracted text, no commentary."},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
            ],
        }],
    }
    req = urllib.request.Request(
        _upstream_url(str(cfg["vision_base_url"]), "chat/completions"),
        data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + str(cfg["vision_api_key"])},
    )
    with _urllib_opener(str(cfg["vision_base_url"])).open(req, timeout=60) as resp:
        obj = json.loads(resp.read().decode("utf-8", "replace"))
    return str(((obj.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()


def _ocr_async(attachment_id: str):
    """上传后的后台 OCR：无视觉配置/非图片/额度满 → 静默放弃；结果写 attachments.ocr_text 供搜索。"""
    receipt = None
    slot = False
    user_id = ""
    try:
        cfg = ai_cfg()
        if not (str(cfg.get("vision_api_key") or "").strip() and str(cfg.get("vision_model") or "").strip()):
            return
        conn = get_db()
        try:
            row = conn.execute("SELECT * FROM attachments WHERE id = ?", (attachment_id,)).fetchone()
            if not row or not (row["mime"] or "").startswith("image/"):
                return
            p = ATTACH_DIR / str(row["path"])
            if not p.is_file() or p.stat().st_size > 8 * 1024 * 1024:
                return
            user_id = row["user_id"]
        finally:
            conn.close()
        # 先占并发槽再扣额度：繁忙跳过不应消耗用户当日额度。
        if not _AI_SEM.acquire(blocking=False):
            return
        slot = True
        # R7 审计 D7-001：整图读入放在并发槽**之后**——拿槽前每线程各驻留 ≤8MB 时，
        # 内存随扇出线程数无界（旧写法数百线程 × 8MB）；现在同时驻留的图片数 = worker 数。
        data = p.read_bytes()
        conn = get_db()
        try:
            urow = conn.execute("SELECT role, ai_enabled FROM users WHERE id = ?", (user_id,)).fetchone()
            if urow and urow["role"] != "admin" and not (urow["ai_enabled"] if "ai_enabled" in urow.keys() else 1):
                return  # Round36：未开通用户的后台增强静默跳过
            receipt = _AiCharge(user_id)
            if not _ai_try_count_usage_quiet(conn, user_id, receipt=receipt):
                return
        finally:
            conn.close()
        text = _ocr_upstream(cfg, data, row["mime"])
        if not text:
            receipt.refund()
            return
        conn = get_db()
        try:
            conn.execute("UPDATE attachments SET ocr_text = ? WHERE id = ?", (text[:4000], attachment_id))
            conn.commit()
            receipt.day = None  # 结果已交付，保留本次用量
        finally:
            conn.close()
    except Exception as e:
        # 审计 R5 L10：失败可放弃，但必须留痕（对齐 B1「增强可以失败不可以无痕」）
        _quiet_log(f"后台 AI 任务失败（后台 OCR）user={user_id}：{e!r}")
        if receipt:
            receipt.refund()
    finally:
        if slot:
            _AI_SEM.release()


# ---------- 附件治理（2026-09-20 阶段1：解决「只进不出」） ----------

def _unreferenced_attachments(conn, user_id: str) -> list:
    """未被该用户任何笔记正文引用的附件。

    引用判定按正文里的 `/attachments/<month>/<fname>` 直链做子串匹配（前端上传成功后
    插入的就是这个形态）。回收站里的软删笔记**也算引用**——删错的笔记 30 天内可恢复，
    附件不该跟着清；彻底删除后引用自然消失、下次检测即变为未引用。
    附件 path 为 `YYYYMM/<32hex>.<ext>`，不含 LIKE 通配字符，子串匹配安全。"""
    return conn.execute(
        "SELECT a.* FROM attachments a WHERE a.user_id = ? AND NOT EXISTS ("
        " SELECT 1 FROM notes n WHERE n.user_id = ?"
        "  AND n.content LIKE '%' || '/attachments/' || a.path || '%'"
        ") ORDER BY a.created_at DESC",
        (user_id, user_id),
    ).fetchall()


@app.get("/api/attachments/usage")
def attachments_usage(user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        total = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(size), 0) AS b FROM attachments WHERE user_id = ?",
            (user["id"],),
        ).fetchone()
        unref = _unreferenced_attachments(conn, user["id"])
        return {
            "ok": True,
            "total": total["c"], "totalBytes": total["b"],
            "quotaBytes": ATTACH_QUOTA_BYTES,
            "remainingBytes": max(0, ATTACH_QUOTA_BYTES - total["b"]) if ATTACH_QUOTA_BYTES else None,
            "unreferenced": len(unref), "unreferencedBytes": sum(r["size"] or 0 for r in unref),
            "items": [{"id": r["id"], "filename": r["filename"], "path": r["path"],
                       "size": r["size"], "createdAt": r["created_at"]} for r in unref[:200]],
        }
    finally:
        conn.close()


@app.delete("/api/attachments/unreferenced")
def attachments_purge_unreferenced(user: dict = Depends(get_current_user)):
    """清理本用户全部未引用附件（表行 + 文件）。"""
    conn = get_db()
    try:
        # R7 审计 D7-002：O(附件×笔记) 的正文 LIKE 全量扫描挪到写锁**之外**——此前整个
        # 扫描持 BEGIN IMMEDIATE，大库下几十秒的锁把全站写请求顶到 busy 10s→503。
        # R6 审计 P2 的正确性保证不回退：锁内用「变更探测器」（笔记 MAX(updated_at)+COUNT，
        # 一切写路径都会顶 updated_at/行数）判断扫描期间数据是否动过——没动则候选仍成立；
        # 动过则退回锁内全量重扫（慢但只在有并发写时发生）。两档都保证绝不删「刚被引用」
        # 的附件。
        candidates = _unreferenced_attachments(conn, user["id"])
        if not candidates:
            return {"ok": True, "deleted": 0, "freedBytes": 0}
        pre_state = conn.execute(
            "SELECT COALESCE(MAX(updated_at), 0) AS m, COUNT(*) AS c FROM notes WHERE user_id = ?",
            (user["id"],),
        ).fetchone()
        deleted, freed, doomed = 0, 0, []
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            raise HTTPException(status_code=503, detail="服务器正忙，请稍后重试")
        post_state = conn.execute(
            "SELECT COALESCE(MAX(updated_at), 0) AS m, COUNT(*) AS c FROM notes WHERE user_id = ?",
            (user["id"],),
        ).fetchone()
        if (post_state["m"], post_state["c"]) == (pre_state["m"], pre_state["c"]):
            unref = candidates
        else:
            unref = _unreferenced_attachments(conn, user["id"])
        for r in unref:
            p = ATTACH_DIR / str(r["path"])
            try:
                if p.is_file():
                    doomed.append((p, p.stat().st_size))
                conn.execute("DELETE FROM attachments WHERE id = ? AND user_id = ?", (r["id"], user["id"]))
                deleted += 1
            except OSError:
                continue
        conn.commit()
        # 2026-09-30 审计 B8（与 delete_user 同族）：文件必须在 commit 之后才物理删除。
        # 反过来先删文件，一旦 commit 失败就会回滚出「库里仍有附件行、磁盘文件已丢」的
        # 不可恢复状态（笔记里的链接永久 404）；现在最坏只剩删不掉的字节，库永远是对的。
        for p, size in doomed:
            try:
                p.unlink(missing_ok=True)
                freed += size  # 只统计真正回收掉的字节，被占用的文件留到下次
            except Exception as e:
                _quiet_log(f"附件清理失败（字节未回收）{p.name}：{e!r}")
        return {"ok": True, "deleted": deleted, "freedBytes": freed}
    finally:
        conn.close()


# ---------- 数据导出闭环（2026-09-20 阶段2：「数据随时带走」） ----------

def _export_sanitize(name: str) -> str:
    """文件/目录名安全化：去掉路径分隔与 Windows 非法字符，空名兜底。"""
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(name or "").strip())
    return cleaned[:60].rstrip(" .") or "未命名"


def _export_note_path(used: dict, folder: str, title: str, suffix: str = "") -> str:
    """按最终路径（含回收站日期）占名，天然的 -2 等后缀也参与冲突检查。"""
    base = _export_sanitize(title or "无标题笔记")
    path = f"{folder}/{base}{suffix}.md"
    key = path.casefold()
    number = used.get(key, 1)
    while path.casefold() in used:
        number += 1
        path = f"{folder}/{base}-{number}{suffix}.md"
    used[key] = number
    used[path.casefold()] = 1
    return path


@app.get("/api/export/all")
def export_all(
    user: dict = Depends(get_current_user),
    attachments: int = 1,  # 效率批：0 = 不打包附件（只要笔记 md）
    trash: int = 0,        # 效率批：1 = 连同回收站软删笔记导出到「回收站/」目录
):
    """全量导出 zip：笔记（按笔记本分目录的 .md，带 frontmatter）+ 附件文件。
    附件可用 attachments=0 关闭；回收站软删笔记默认不导出，trash=1 时进「回收站/」目录。"""
    conn = get_db()
    try:
        notebooks = {r["id"]: _export_sanitize(r["name"]) for r in conn.execute(
            "SELECT id, name FROM notebooks WHERE user_id = ?", (user["id"],)).fetchall()}
        notes = conn.execute(
            "SELECT * FROM notes WHERE user_id = ? AND deleted_at IS NULL ORDER BY notebook_id, updated_at",
            (user["id"],),
        ).fetchall()
        trashed = []
        if trash:
            trashed = conn.execute(
                "SELECT * FROM notes WHERE user_id = ? AND deleted_at IS NOT NULL ORDER BY deleted_at DESC",
                (user["id"],),
            ).fetchall()
        attachments = conn.execute(
            "SELECT filename, path FROM attachments WHERE user_id = ? ORDER BY path",
            (user["id"],),
        ).fetchall() if attachments else []
    finally:
        conn.close()

    # 落盘临时 zip 再流式回传（2026-09-21 审计 Low）：全内存拼包在附件多时内存峰值
    # 约为库体积 2-3 倍；附件改 z.write 从磁盘流式进包。发完由 BackgroundTask 删临时文件。
    fd, tmp_path = tempfile.mkstemp(suffix=".zip", prefix="jianji-export-")
    os.close(fd)
    seen_names = {}
    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as z:
            for n in notes:
                nb_name = notebooks.get(n["notebook_id"], "未分组")
                path = _export_note_path(seen_names, f"笔记/{nb_name}", n["title"])
                tags = _tags_of(n["tags"])
                # frontmatter 逐值走 yaml_str：标题/笔记本名含换行或 " --- " 时原样拼接
                # 会提前终止 frontmatter 并注入任意字段（审计 #18）
                front = (
                    "---\n"
                    f"title: {yaml_str(n['title'] or '无标题笔记')}\n"
                    f"notebook: {yaml_str(nb_name)}\n"
                    f"tags: [{', '.join(yaml_str(t) for t in tags)}]\n"
                    f"note_id: {n['id']}\n"
                    f"created: {datetime.datetime.fromtimestamp(n['created_at'] / 1000).isoformat()}\n"
                    f"updated: {datetime.datetime.fromtimestamp(n['updated_at'] / 1000).isoformat()}\n"
                    "---\n\n"
                )
                z.writestr(path, front + str(n["content"] or ""))
            for n in trashed:
                stamp = datetime.datetime.fromtimestamp((n["deleted_at"] or n["updated_at"]) / 1000).strftime("%Y%m%d")
                z.writestr(
                    _export_note_path(seen_names, "回收站", n["title"], f"-{stamp}"),
                    f"---\ntitle: {yaml_str(n['title'] or '无标题笔记')}\ndeleted: "
                    f"{datetime.datetime.fromtimestamp((n['deleted_at'] or n['updated_at']) / 1000).isoformat()}\n"
                    f"note_id: {n['id']}\n---\n\n" + str(n["content"] or ""),
                )
            for a in attachments:
                p = ATTACH_DIR / str(a["path"])
                try:
                    if p.is_file():
                        z.write(str(p), "附件/" + str(a["path"]))
                except OSError:
                    continue  # 单个附件读不了不阻断整包
            if not notes and not trashed:
                z.writestr("README.txt", "当前账户还没有笔记。")
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    return FileResponse(
        tmp_path,
        media_type="application/zip",
        filename=f"jianji-export-{stamp}.zip",
        background=BackgroundTask(os.unlink, tmp_path),
    )


IMPORT_MAX_BYTES = 100 * 1024 * 1024  # 统一导入上传上限
IMPORT_WORKERS = 2
IMPORT_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=IMPORT_WORKERS, thread_name_prefix="jianji-import")
IMPORT_GATE = threading.BoundedSemaphore(IMPORT_WORKERS)
IMPORT_TMP_DIR = Path(os.environ.get("JIANJI_IMPORT_TMP_DIR") or (DATA_DIR / "tmp" / "import"))


async def _spool_import_body(request: Request) -> str:
    """Stream an upload to a private temp file under a hard byte limit."""
    IMPORT_TMP_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(prefix="jianji-import-", suffix=".upload",
                                         dir=IMPORT_TMP_DIR, delete=False)
    path = handle.name
    total = 0
    try:
        async for chunk in request.stream():
            total += len(chunk)
            if total > IMPORT_MAX_BYTES:
                raise HTTPException(status_code=413, detail="导入文件超过 100MB 上限")
            handle.write(chunk)
        handle.close()
        if not total:
            raise HTTPException(status_code=400, detail="空文件")
        return path
    except Exception:
        handle.close()
        try:
            os.unlink(path)
        except OSError:
            pass
        raise


def _parse_import_http(path: str, filename: str, source: str) -> dict:
    try:
        return parse_import_path(path, filename, source)
    except ImportFormatError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (ValueError, OSError, zipfile.BadZipFile) as exc:
        # 审计 R5-F5：内部异常原文常带服务器绝对路径/临时文件名/盘符布局（PDF 解析器、
        # 标准库都是），不得回显给客户端——与既有「上游异常只进日志不出 detail」同口径。
        LOGGER.warning("导入解析失败 %s: %r", filename, exc)
        raise HTTPException(status_code=400, detail="文件解析失败：格式不受支持或文件已损坏") from exc


def _import_note_fingerprint(note: dict, bundle: dict) -> str:
    """Return a stable digest before attachment placeholders become random local URLs."""
    content = str(note.get("content") or "")
    replacements = []
    for asset in bundle.get("attachments", []):
        key = str(asset.get("key") or "")
        if key:
            digest = asset.get("sha256") or hashlib.sha256(asset.get("data") or b"").hexdigest()
            replacements.append((key, digest))
    for key, digest in sorted(replacements, key=lambda item: len(item[0]), reverse=True):
        content = content.replace("jianji-asset://" + key, "jianji-asset-sha256://" + digest)
    payload = json.dumps(
        [str(note.get("title") or ""), content],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _import_duplicate_indexes(conn, uid: str, bundle: dict) -> set[int]:
    """Find exact duplicates, including prior imports whose attachment URLs were rewritten."""
    existing = {(str(r["title"] or ""), str(r["content"] or "")) for r in conn.execute(
        "SELECT title, content FROM notes WHERE user_id=? AND deleted_at IS NULL", (uid,)).fetchall()}
    imported = {str(r["fingerprint"]) for r in conn.execute(
        "SELECT f.fingerprint FROM import_fingerprints f"
        " JOIN notes n ON n.id=f.note_id AND n.user_id=f.user_id"
        " WHERE f.user_id=?", (uid,)).fetchall()}
    duplicates = set()
    seen = set(imported)
    for index, note in enumerate(bundle["notes"]):
        fingerprint = _import_note_fingerprint(note, bundle)
        pair = (note["title"], note["content"])
        if fingerprint in seen or (not note.get("deleted") and pair in existing):
            duplicates.add(index)
        seen.add(fingerprint)
    return duplicates


@app.post("/api/import/preview")
async def import_preview(request: Request, filename: str = "import.zip", source: str = "auto",
                         user: dict = Depends(get_current_user)):
    """Parse and report an upload without changing notes, notebooks or attachments."""
    if not IMPORT_GATE.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="导入任务较多，请稍后重试")
    path = None
    try:
        path = await _spool_import_body(request)
        loop = asyncio.get_running_loop()
        bundle = await loop.run_in_executor(IMPORT_EXECUTOR, _parse_import_http, path, filename, source)

        # R6 审计 P2：预览的 CPU 重活（逐篇指纹 json+sha256）与全库扫描（该用户全部存活
        # 笔记 title+content 拉进内存建集合）也必须下放 executor——旧实现跑在事件循环
        # 线程上，大包期间全站请求（含其他用户、SSE、登录）排队冻结；对照 import_apply 口径。
        def _analyze_bundle():
            rep = preview_bundle(bundle)
            c = get_db()
            try:
                return rep, _import_duplicate_indexes(c, user["id"], bundle)
            finally:
                c.close()

        report, duplicates = await loop.run_in_executor(IMPORT_EXECUTOR, _analyze_bundle)
    finally:
        IMPORT_GATE.release()
        try:
            if path:
                os.unlink(path)
        except OSError:
            pass
    report["duplicates"] = len(duplicates)
    report["visionOcrConfigured"] = bool(str(ai_cfg().get("vision_api_key") or "").strip()
                                          and str(ai_cfg().get("vision_model") or "").strip())
    return {"ok": True, **report}


def _import_ext(asset: dict) -> str:
    """导入附件落盘用的扩展名。2026-11 安全专项自查（低危）：由黑名单（只拦 html/htm/svg）
    改为**白名单**——与压缩包成员、上传接口同一口径（importers.SAFE_ASSET_EXTS），只保留
    文档/图片/音视频这类惰性类型，其余一律 .bin（仍可下载，但不会以任何别的类型落盘）。"""
    ext = str(asset.get("ext") or Path(asset.get("filename") or "").suffix).lower()
    return ext if ext in SAFE_ASSET_EXTS else ".bin"


def _apply_import_bundle(bundle: dict, user: dict, duplicate: str, target: str,
                         ip: str) -> dict:
    uid = user["id"]
    duplicate = duplicate if duplicate in ("skip", "copy") else "skip"
    target = str(target or "").strip()[:120]
    conn = get_db()
    created_files = []
    ocr_ids = []
    result = {"notes": 0, "trashed": 0, "notebooks": 0, "attachments": 0,
              "duplicatesSkipped": 0, "warnings": bundle.get("warnings", [])}
    try:
        duplicate_indexes = _import_duplicate_indexes(conn, uid, bundle)
        nb_cache = {}

        def ensure_notebook(name):
            name = target or str(name or "导入").strip() or "导入"
            if name in nb_cache:
                return nb_cache[name]
            row = conn.execute("SELECT id FROM notebooks WHERE user_id=? AND name=?", (uid, name)).fetchone()
            nid = row["id"] if row else uuid.uuid4().hex
            if not row:
                conn.execute("INSERT INTO notebooks (id,user_id,name,created_at) VALUES (?,?,?,?)",
                             (nid, uid, name, now_ms()))
                result["notebooks"] += 1
            nb_cache[name] = nid
            return nid

        selected_notes = []
        for index, note in enumerate(bundle["notes"]):
            if duplicate == "skip" and index in duplicate_indexes:
                result["duplicatesSkipped"] += 1
            else:
                selected_notes.append((note, _import_note_fingerprint(note, bundle)))
        used_asset_keys = {str(asset.get("key") or "") for asset in bundle.get("attachments", [])
                           if any("jianji-asset://" + str(asset.get("key") or "") in note["content"]
                                  for note, _ in selected_notes)}
        # B3（2026-09-30 审计）·甲：附件复制挪到写锁**之外**，配额做两道判定。
        # 原写法是 BEGIN IMMEDIATE 之后才逐块复制，百兆导入期间写锁一直被握着——别人的
        # 保存与附件上传排到 busy_timeout 10s 就整批 500（而前端 api.js 15s 超时，
        # 表现为「转圈后假失败」）。软判只为少做无用功，配额刚性由事务内硬判保证。
        incoming_bytes = sum(int(a.get("size") or len(a.get("data") or b""))
                             for a in bundle.get("attachments", [])
                             if str(a.get("key") or "") in used_asset_keys)
        if ATTACH_QUOTA_BYTES:
            used_now = int(conn.execute(
                "SELECT COALESCE(SUM(size),0) FROM attachments WHERE user_id=?", (uid,)).fetchone()[0])
            if used_now + incoming_bytes > ATTACH_QUOTA_BYTES:
                raise HTTPException(status_code=413, detail="导入附件将超过账户配额，请先清理附件")

        month = time.strftime("%Y%m")
        copied = []  # [(asset_key, aid, rel, filename, size, mime)]
        for asset in bundle.get("attachments", []):
            if str(asset.get("key") or "") not in used_asset_keys:
                continue
            raw = asset.get("data") or b""
            asset_size = int(asset.get("size") or len(raw))
            if not raw and not asset.get("archive_path"):
                continue
            ext = _import_ext(asset)
            aid = uuid.uuid4().hex
            rel = f"{month}/{aid}{ext}"
            dest = ATTACH_DIR / month / (aid + ext)
            dest.parent.mkdir(parents=True, exist_ok=True)
            created_files.append(dest)  # Track partial copies too, before any write can fail.
            if asset.get("archive_path") and asset.get("archive_member"):
                # 审计 R5-F3：落盘循环按实际写字节设闸——zip 头的声明体积可被伪造，
                # 不设上限时一个高压缩比成员能把附件目录撑爆。
                with zipfile.ZipFile(str(asset["archive_path"])) as archive, \
                        archive.open(str(asset["archive_member"])) as src, open(dest, "xb") as out:
                    written = 0
                    while True:
                        chunk = src.read(1024 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > ATTACH_MAX_BYTES:
                            raise HTTPException(
                                status_code=413,
                                detail=f"导入附件「{str(asset.get('filename') or '')[:60]}」实际体积超过单附件上限")
                        out.write(chunk)
                    asset_size = written
            else:
                dest.write_bytes(raw)
            mime = ATTACH_MIME.get(ext, asset.get("mime") or "application/octet-stream")
            copied.append((str(asset.get("key") or ""), aid, rel,
                           str(asset.get("filename") or "附件")[:255], asset_size, mime))

        conn.execute("BEGIN IMMEDIATE")
        if ATTACH_QUOTA_BYTES:
            # 软判到拿锁之间可能被并发导入插队，所以配额在写锁内再判一次才算数
            used_now = int(conn.execute(
                "SELECT COALESCE(SUM(size),0) FROM attachments WHERE user_id=?", (uid,)).fetchone()[0])
            if used_now + sum(c[4] for c in copied) > ATTACH_QUOTA_BYTES:
                raise HTTPException(status_code=413, detail="导入附件将超过账户配额，请先清理附件")
        asset_urls = {}
        for key, aid, rel, filename, asset_size, mime in copied:
            conn.execute("INSERT INTO attachments (id,user_id,filename,path,size,mime,created_at)"
                         " VALUES (?,?,?,?,?,?,?)",
                         (aid, uid, filename, rel, asset_size, mime, now_ms()))
            asset_urls[key] = "/attachments/" + rel
            result["attachments"] += 1   # 只按真正落库的行计数（空跑不报成功）
            if mime.startswith("image/"):
                ocr_ids.append(aid)

        inserted = []
        stamp = now_ms()
        for note, fingerprint in selected_notes:
            content = note["content"]
            for key, url in sorted(asset_urls.items(), key=lambda item: len(item[0]), reverse=True):
                if key:
                    content = content.replace("jianji-asset://" + key, url)
            # 导入 frontmatter 的时间可任意伪造（含未来）：与 sync 一样钳到当前时刻，
            # 否则一份未来时间的包会让该笔记后续所有真实编辑被判 stale（审计 R4 #3）
            created = _sync_timestamp(note.get("created_at"), stamp, stamp)
            updated = _sync_timestamp(note.get("updated_at"), created, stamp)
            deleted = stamp if note.get("deleted") else None
            nid = uuid.uuid4().hex
            nbid = ensure_notebook(note.get("notebook"))
            conn.execute(
                "INSERT INTO notes (id,user_id,notebook_id,title,content,tags,title_edited,created_at,updated_at,deleted_at,"
                "content_source) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (nid, uid, nbid, note["title"], content,
                 json.dumps(note.get("tags") or [], ensure_ascii=False), 1, created, updated, deleted,
                 NOTE_SRC_IMPORT))
            conn.execute(
                "INSERT INTO import_fingerprints (user_id,fingerprint,note_id,source,created_at)"
                " VALUES (?,?,?,?,?)"
                " ON CONFLICT(user_id,fingerprint) DO UPDATE SET"
                " note_id=excluded.note_id, source=excluded.source, created_at=excluded.created_at",
                (uid, fingerprint, nid, str(bundle.get("source") or "")[:40], stamp),
            )
            inserted.append((nid, content))
            result["trashed" if deleted else "notes"] += 1
        # Rebuild after all notes exist so imported wikilinks can resolve to imported targets.
        for nid, content in inserted:
            _rebuild_links(conn, uid, nid, content)
        audit(conn, user, "data.import", "user", uid,
              f"{bundle.get('source')} · 笔记 {result['notes']} · 回收站 {result['trashed']} · "
              f"附件 {result['attachments']} · 跳过重复 {result['duplicatesSkipped']}", ip)
        conn.commit()
    except Exception:
        conn.rollback()
        for path in created_files:
            try:
                path.unlink()
            except OSError:
                pass
        raise
    finally:
        conn.close()
    for aid in ocr_ids:
        _OCR_EXECUTOR.submit(_ocr_async, aid)
    if result["notes"] or result["trashed"] or result["attachments"]:
        _touch()
    return result


@app.post("/api/import/apply")
async def import_apply(request: Request, filename: str = "import.zip", source: str = "auto",
                       duplicate: str = "skip", target: str = "",
                       user: dict = Depends(get_current_user)):
    """Reparse the confirmed upload and atomically append its normalized notes and attachments."""
    if not IMPORT_GATE.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="导入任务较多，请稍后重试")
    path = None
    try:
        path = await _spool_import_body(request)
        loop = asyncio.get_running_loop()
        bundle = await loop.run_in_executor(IMPORT_EXECUTOR, _parse_import_http, path, filename, source)
        result = await loop.run_in_executor(
            IMPORT_EXECUTOR, _apply_import_bundle, bundle, user, duplicate, target, client_ip(request))
        return {"ok": True, **result}
    finally:
        IMPORT_GATE.release()
        try:
            if path:
                os.unlink(path)
        except OSError:
            pass


def _attachment_file(month: str, fname: str):
    """按路径分量取附件文件——从附件目录发文件的唯一入口。
    路径分量严格白名单校验 + resolve 归一双重防穿越；不合格一律 404（不区分「格式错」与「不存在」）。"""
    if not attachment_access.valid_attach_path(month, fname):
        raise HTTPException(status_code=404)
    f = ATTACH_DIR / month / fname
    try:
        f.resolve().relative_to(ATTACH_DIR.resolve())
    except ValueError:
        raise HTTPException(status_code=404)
    if not f.is_file():
        raise HTTPException(status_code=404)
    return f


def _send_attachment(f, display_name: str):
    """附件文件的响应头只在这里定义一份（私有下载与分享页附件共用）：
    nosniff + 正确 MIME 防内容嗅探；非图片强制下载而非内联打开，进一步降低被当作页面执行的面。"""
    ext = f.suffix.lower()
    headers = {
        "X-Content-Type-Options": "nosniff",
        # 文件名含唯一 id，内容永不变化，可以长缓存；但要登录才取得的响应不能标 public（共享缓存不得存）
        "Cache-Control": "private, max-age=31536000, immutable",
    }
    if ext not in ATTACH_IMAGE_EXTS:
        headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + urllib.parse.quote(display_name)
    return FileResponse(str(f), media_type=ATTACH_MIME.get(ext, "application/octet-stream"), headers=headers)


@app.get("/attachments/{month}/{fname}")
def get_attachment(month: str, fname: str, user: dict = Depends(get_current_user)):
    """私有附件下载（2026-12-22 飞牛商店审核整改）：必须登录，且附件归本人所有。
    此前「地址即凭证」不验登录——地址一旦流出（转发、浏览器历史、截图、日志）任何人都能下载。
    <img>/<a> 走 HttpOnly 会话 cookie，浏览器请求带得上；安卓端用 X-Auth-Token 头加载图片。"""
    f = _attachment_file(month, fname)
    rel = month + "/" + fname
    conn = get_db()
    try:
        row = conn.execute("SELECT user_id, filename FROM attachments WHERE path = ?", (rel,)).fetchone()
        owner = row["user_id"] if row else None
        if not attachment_access.private_allowed(
                owner, user["id"],
                conn.execute("SELECT 1 FROM notes WHERE user_id = ? AND content LIKE ? LIMIT 1",
                             (user["id"], "%/attachments/" + rel + "%")).fetchone() is not None):
            raise HTTPException(status_code=404)
        name = fname
        if row and row["filename"]:
            name = row["filename"]
    finally:
        conn.close()
    return _send_attachment(f, name)


@app.get("/api/public/notes/{token}/attachments/{month}/{fname}")
def public_note_attachment(token: str, month: str, fname: str, p: str = ""):
    """分享页里的附件（飞牛商店审核整改）：分享出去的笔记正文里的附件地址会被换成这里。
    只有这篇被分享笔记**当前正文引用**、且归分享属主所有的附件能取；分享撤销 / 过期 /
    属主被停用随之失效（可见性与分享页正文同一份判断）。不计浏览量。
    带密码的分享：图片请求带不了 X-Share-Pass 头，地址里带短效签名（密码验过才签发，换密码即失效）。"""
    if not attachment_access.valid_attach_path(month, fname):
        raise HTTPException(status_code=404)
    f = _attachment_file(month, fname)
    rel = month + "/" + fname
    conn = get_db()
    try:
        share = _visible_share_row(conn, token)
        row = conn.execute("SELECT user_id, filename FROM attachments WHERE path = ?", (rel,)).fetchone()
        if not attachment_access.shared_allowed(
                row["user_id"] if row else None, share["user_id"],
                attachment_access.referenced_in(share["content"], rel)):
            raise HTTPException(status_code=404, detail="附件不存在或不属于该分享")
        if share["pass_hash"] and not attachment_access.verify_share_sig(share["pass_hash"], token, rel, p):
            return JSONResponse(status_code=401, content={
                "ok": False, "needPassword": True, "detail": "该分享需要访问密码"})
        name = fname
        if row and row["filename"]:
            name = row["filename"]
    finally:
        conn.close()
    return _send_attachment(f, name)


# ---------- AI 服务端代理（统一 Key + SSE 流式；前端不再保管任何 Key） ----------
AI_DEFAULTS = {
    "base_url": "https://api.deepseek.com",
    "chat_path": "/chat/completions",
    # Round48：对话上游协议。openai=chat/completions（默认）；anthropic=Claude 协议
    # /v1/messages（GLM Coding Plan 订阅 Key 只在 anthropic 路由有效，Claude 官方 API 同协议）
    "protocol": "openai",
    "api_key": "",
    "model": "deepseek-chat",
    "reasoner_model": "deepseek-reasoner",
    "temperature": 0.7,
    # Round44-2：2048 → 8192。思考型模型（glm-5.3 等）的推理内容计入输出上限，
    # 2048 会被「思考」整个吃掉导致正文为空（finish=length，实测复现）；
    # 上限只是封顶不诱导多用，非思考模型用量不受影响。
    "max_tokens": 8192,
    # 阶段2：每用户每日 AI 调用上限（chat + assist + 保存时自动助手共用一个计数；
    # 0 = 不限。AI Key 是全局共享的，防单个用户烧光所有人的额度）
    "daily_limit_per_user": 100,
    # 第二批：语音转录（Whisper 兼容 /v1/audio/transcriptions，DeepSeek 无此接口，
    # 需另配 OpenAI 兼容服务商如硅基流动；留空 = 功能隐藏）
    "audio_base_url": "",
    "audio_api_key": "",
    "audio_model": "",
    # 第三批：视觉（图片 OCR 走多模态 chat/completions；留空 = 不启用）
    "vision_base_url": "",
    "vision_api_key": "",
    "vision_model": "",
    # 第四批：混合语义检索（OpenAI 兼容 /v1/embeddings；留空 = 不启用，FTS 照常）
    "embedding_base_url": "",
    "embedding_api_key": "",
    "embedding_model": "",
    # 效率批（2026-09-20）：AI 自动周报——后台线程每周聚合「上周有更新的笔记」生成一篇
    # 周报笔记。enabled=False 时空转；day 对齐 Python weekday（0=周一）；hour=触发小时。
    "weekly_report_enabled": False,
    "weekly_report_day": 0,
    "weekly_report_hour": 8,
}
AI_HISTORY_TURNS = 10  # 多轮上下文最多带最近 10 轮（20 条消息）
AI_SYSTEM_PROMPT = (
    "你是用户的私人笔记助手。你会收到从用户笔记库中检索到的相关笔记以及用户的问题。"
    "请严格基于这些笔记内容回答，使用 Markdown 格式输出（标题、列表、加粗等）。"
    "如果笔记中没有相关信息，请明确说明“笔记中没有找到相关内容”，绝对不要编造笔记中不存在的信息。"
)
_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def ai_cfg() -> dict:
    cfg = dict(AI_DEFAULTS)
    for k, v in AI_CFG.items():
        if v is not None and k in cfg:
            cfg[k] = v
    return cfg


def _chat_ready(cfg: dict) -> bool:
    """对话类模型可用 = 配了模型名，且（有 Key 或指到了自建/本地上游）。
    Ollama / LM Studio 等 OpenAI 兼容本地服务无需 Key：留空 Key + 自定义 base_url 即启用。
    五处同语义闸（问答/助手/改写/自动摘要/周报）统一走这里，勿再各自 if api_key。"""
    if not str(cfg.get("model") or "").strip():
        return False
    if str(cfg.get("api_key") or "").strip():
        return True
    return str(cfg.get("base_url") or "").rstrip("/") != AI_DEFAULTS["base_url"].rstrip("/")


def _personal_chat_cfg(conn, user_id: str) -> dict | None:
    """个人对话上游（Round45：用户自带 Key）。ai_prefs.chat_mode='custom' 且
    base_url/model 已填才算配置完整；任一项缺失一律回落全局（宁可用不上，不可用错）。
    Key 不在此处做掩码——本函数只被服务端上游调用，返回原始值。"""
    try:
        row = conn.execute(
            "SELECT chat_mode, chat_base_url, chat_api_key, chat_model, chat_protocol FROM ai_prefs WHERE user_id = ?",
            (user_id,)).fetchone()
    except sqlite3.Error:
        return None  # 迁移前的旧库也能安全回落全局
    if not row or str(row["chat_mode"] or "") != "custom":
        return None
    base = str(row["chat_base_url"] or "").strip()
    model = str(row["chat_model"] or "").strip()
    key = str(row["chat_api_key"] or "").strip()
    if not base or not model:
        return None
    return {"base_url": base, "api_key": key, "model": model,
            "protocol": (str(row["chat_protocol"] or "").strip() or "openai")}


def _chat_cfg_for(user_id: str) -> dict:
    """对话类上游的生效配置（收口点，勿在调用处各自拼）：本人个人配置优先，否则全局。
    适用面：问答/动手 agent/改写/手动与保存后摘要/周报/转写整理/上游模型列表。
    语音转录 / 图片 OCR / 语义检索不在其列——共享服务，恒走全局 ai_cfg()。
    多开的短连接（WAL 读）与调用方事务互不阻塞；个人配置取不到时静默回落全局。"""
    cfg = ai_cfg()
    conn = get_db()
    try:
        p = _personal_chat_cfg(conn, user_id)
    finally:
        conn.close()
    if p:
        cfg["base_url"] = p["base_url"]
        cfg["api_key"] = p["api_key"]
        cfg["model"] = p["model"]
        cfg["protocol"] = p.get("protocol") or "openai"
        cfg["source"] = "personal"
    return cfg


# ---------- 个人 AI 上游地址闸（安全专项自查 #5，2026-11-24） ----------
# 个人 AI 服务面向全体用户开放：地址只查 http(s):// 前缀时，普通用户可以让服务器替他
# 向本机回环 / 链路本地 / 云元数据地址发 GET 与 POST（GET /v1/models 的返回还会把
# 模型 id 透回给他）。这里把地址解析出的全部 IP 过一遍闸：
#   · 默认沿用链接预览的 SSRF 口径（回环/链路本地/组播/保留/未指定 + 云元数据与
#     benchmark 段，见 _ALWAYS_BLOCKED 与 _ip_is_denied）；
#   · 管理员开关 ai_personal_allow_private 只额外放行「回环」一项（同机 Ollama 的场景）；
#     Round50 起除配置文件外，管理员也可在设置中心「个人 AI 服务限制」卡里打开
#     （经 /api/ai/config，落盘 + 审计，保存后立即生效）；
#   · 局域网网段（Ollama / LM Studio 的常见部署）始终放行。
# 保存时校验 + 每次调用前复检（保存时的校验挡不住 DNS 重绑定）。

_PERSONAL_UPSTREAM_LOOPBACK_MSG = (
    "个人 AI 服务不能填服务器本机地址（127.0.0.1 / localhost 等）。"
    "要用服务器本机上的模型服务，请改填它的局域网地址（如 http://192.168.x.x:11434/v1），"
    "或请管理员打开「允许填服务器本机地址」")
_PERSONAL_UPSTREAM_INTERNAL_MSG = "个人 AI 服务不能填链路本地、云元数据或其他保留地址"


def _personal_upstream_denied(ip, allow_loopback: bool) -> bool:
    if allow_loopback and ip.is_loopback:
        return False
    return _ip_is_denied(ip)


def _personal_base_url_error(base_url: str) -> str:
    """个人 AI 接口地址是否可用：可用返回空串，否则返回给用户看的原因。
    纯判断（解析走 _resolve_ips，单测可直接替换它喂固定地址），不发任何请求。"""
    allow_loopback = bool(CFG.get("ai_personal_allow_private"))
    try:
        u = urllib.parse.urlparse(str(base_url or "").strip())
        if u.scheme not in ("http", "https") or not u.hostname:
            return "接口地址需以 http:// 或 https:// 开头，并带上主机名"
        port = u.port or (443 if u.scheme == "https" else 80)
        ips = _resolve_ips(u.hostname, port)
    except Exception:
        return "接口地址格式不正确"
    if not ips:
        return "接口地址的主机名无法解析，请检查拼写"
    for ip in ips:
        if _personal_upstream_denied(ip, allow_loopback):
            return _PERSONAL_UPSTREAM_LOOPBACK_MSG if ip.is_loopback else _PERSONAL_UPSTREAM_INTERNAL_MSG
    return ""


def _assert_personal_upstream(cfg: dict) -> None:
    """个人上游每次调用前的复检（_ai_stream_upstream / _list_upstream_models 两个
    上游出口调用）：不通过抛 ValueError，调用方按上游失败处理。只管个人配置
    （source=personal）——管理员配的共享服务不受限。含解析稳定性复检（防 DNS 重绑定，
    与链接预览同一口径）。"""
    if cfg.get("source") != "personal":
        return
    base = str(cfg.get("base_url") or "")
    if _personal_base_url_error(base):
        raise ValueError("个人 AI 服务地址不允许访问（禁本机/链路本地/云元数据地址）")
    _pin_resolution(base)


def _urllib_opener(url: str):
    """AI 上游统一 opener：目标是本机回环（Ollama / LM Studio 等本地模型）时绕过
    系统代理——Windows 上 urllib 的代理读取含注册表级配置，开过代理的机器即使
    代理已关也常残留，会把 127.0.0.1 请求塞进死代理；公网服务保持默认行为
    （该走代理照走）。"""
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1"):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def _mask_key(k: str) -> str:
    if not k:
        return ""
    return (k[:3] + "****" + k[-4:]) if len(k) > 8 else "****"


def _write_ai_yaml_block(update: dict):
    """把 ai 配置写回 config.yaml：只替换/追加顶层 ai: 块，保留文件其余内容与全部注释。
    （整文件 yaml.safe_dump 会把用户的中文注释全部冲掉，不可接受。）"""
    block_lines = ["ai:"]
    for k, v in update.items():
        block_lines.append(f"  {k}: {yaml_str(v) if isinstance(v, str) else v}")
    block = "\n".join(block_lines)
    src = CONFIG_PATH.read_text(encoding="utf-8").splitlines() if CONFIG_PATH.exists() else []
    out, i, replaced = [], 0, False
    while i < len(src):
        line = src[i]
        if line.startswith("ai:"):
            out.append(block)
            replaced = True
            i += 1
            # 吞掉旧块的缩进行与块尾空行，直到下一个顶层键/注释
            while i < len(src) and (src[i].startswith((" ", "\t")) or src[i].strip() == ""):
                i += 1
            continue
        out.append(line)
        i += 1
    if not replaced:
        while out and out[-1].strip() == "":
            out.pop()
        out.append("")
        out.append(block)
    # tmp + os.replace 原子落盘（对齐 _write_top_level_scalar）：中途崩溃不留半写 config.yaml
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
    tmp_path.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.replace(tmp_path, CONFIG_PATH)


class AiConfigUpdate(BaseModel):
    baseUrl: Optional[str] = None
    apiKey: Optional[str] = None      # 空串/缺省 = 不修改现有 Key（防误清空）
    model: Optional[str] = None
    reasonerModel: Optional[str] = None
    temperature: Optional[float] = None
    maxTokens: Optional[int] = None
    dailyLimit: Optional[int] = None  # 阶段2：每用户每日上限；0 = 不限；仅 admin
    protocol: Optional[str] = None    # Round48：对话上游协议 openai（默认）| anthropic；仅 admin
    audioBaseUrl: Optional[str] = None  # 第二批：语音转录（Whisper 兼容）服务商
    audioApiKey: Optional[str] = None
    audioModel: Optional[str] = None
    visionBaseUrl: Optional[str] = None  # 第三批：视觉（图片 OCR）服务商
    visionApiKey: Optional[str] = None
    visionModel: Optional[str] = None
    embeddingBaseUrl: Optional[str] = None  # 第四批：混合语义检索
    embeddingApiKey: Optional[str] = None
    embeddingModel: Optional[str] = None
    weeklyReportEnabled: Optional[bool] = None  # 效率批：AI 自动周报（admin）
    weeklyReportDay: Optional[int] = None       # 0=周一…6=周日
    weeklyReportHour: Optional[int] = None      # 0-23 点
    # Round50：是否允许成员在「个人 AI 服务」里填服务器本机地址。对应 config.yaml 顶层键
    # ai_personal_allow_private（不在 ai: 块里）；仅 admin，成员提交随整张表单一并 403
    personalAllowPrivate: Optional[bool] = None


def _ai_user_allowed(user: dict) -> bool:
    """按用户 AI 授权（Round36）：管理员恒放行；普通用户看 ai_enabled。
    与日限额正交——开关管「允许谁用」（403），限额管「能用多少」（429）。"""
    if user.get("role") == "admin" or user.get("is_admin"):
        return True
    return bool(user.get("aiEnabled", True))


def ai_daily_limit() -> int:
    try:
        return max(0, int(AI_CFG.get("daily_limit_per_user", 100)))
    except (TypeError, ValueError):
        return 100


def _ai_today() -> str:
    return datetime.date.today().isoformat()


def _ai_quota_used(conn, user_id: str, day=None) -> int:
    row = conn.execute("SELECT count FROM ai_usage WHERE user_id = ? AND day = ?",
                       (user_id, day or _ai_today())).fetchone()
    return int(row["count"] or 0) if row else 0


def _ai_effective_limit(conn, user_id: str) -> int:
    """生效的每日上限：按用户覆盖优先（ai_prefs.daily_limit：NULL=跟随全局，0=不限），
    没设单独值的用户一律按全局配置算（Round44 语义，用户拍板）。"""
    row = conn.execute("SELECT daily_limit FROM ai_prefs WHERE user_id = ?", (user_id,)).fetchone()
    if row is not None and row["daily_limit"] is not None:
        return max(0, int(row["daily_limit"]))
    return ai_daily_limit()


class _AiCharge:
    """只为实际扣额的请求记录扣额日。不限额、重复清理和跨日失败都不会误退其他调用。"""
    def __init__(self, user_id: str):
        self.user_id = user_id
        self.day = None

    def refund(self, conn=None):
        day, self.day = self.day, None
        if day:
            if conn is None:
                _ai_refund_usage_quiet(self.user_id, day)
            else:
                _ai_revoke_usage(conn, self.user_id, day)


def _ai_count_usage(conn, user_id: str, *, receipt=None):
    """所有入口共用个人优先的限额。先持写锁再查余额，避免两个请求同时拿到最后一次。"""
    own_transaction = not conn.in_transaction
    if own_transaction:
        _begin_write(conn)
    try:
        limit = _ai_effective_limit(conn, user_id)
        day = _ai_today()
        used = _ai_quota_used(conn, user_id, day)
        if limit and used >= limit:
            raise HTTPException(
                status_code=429,
                detail=f"今日 AI 调用已达上限（{limit} 次），明天再来，或请管理员在「AI 设置」调高限额",
            )
        if limit:
            conn.execute(
                "INSERT INTO ai_usage (user_id, day, count) VALUES (?,?,1)"
                " ON CONFLICT(user_id, day) DO UPDATE SET count = count + 1",
                (user_id, day),
            )
            used += 1
        if own_transaction:
            conn.commit()
        if receipt is not None and limit:
            receipt.day = day
        return used, limit
    except Exception:
        if own_transaction:
            conn.rollback()
        raise


def _ai_revoke_usage(conn, user_id: str, day=None):
    """上游调用失败的配额补偿：先扣后调，失败路径回减计数（审计 #22）。
    减到 0 为止不产生负数；失败静默——它只影响额度宽松度，不值得打扰用户。"""
    try:
        conn.execute(
            "UPDATE ai_usage SET count = count - 1 WHERE user_id = ? AND day = ? AND count > 0",
            (user_id, day or _ai_today()),
        )
        conn.commit()
    except Exception as e:
        _quiet_log(f"AI 退额失败（额度账目可能偏移）user={user_id}：{e!r}")


def _ai_count_usage_for_user(user_id: str, receipt=None):
    """自管短连接的「先扣额」版本（超限照样抛 429）。给 async 端点经 run_in_threadpool
    调用：同步写库留在事件循环上时，写争用会把整轮卡到 busy_timeout 10s
    （2026-09-30 审计 B5；`_sse_resolve_user` 早就按这个形状避坑）。"""
    conn = get_db()
    try:
        return _ai_count_usage(conn, user_id, receipt=receipt)
    finally:
        conn.close()


def _ai_refund_usage_quiet(user_id: str, day=None):
    """后台任务失败后的统一退额入口；自行管理短连接，调用方无需重复样板代码。"""
    if not user_id:
        return
    conn = None
    try:
        conn = get_db()
        _ai_revoke_usage(conn, user_id, day)
    except Exception as e:
        _quiet_log(f"AI 退额（后台路径）失败 user={user_id}：{e!r}")
    finally:
        if conn is not None:
            conn.close()


def _upstream_url(base: str, path: str) -> str:
    """上游 URL 拼接统一规则（Round44-2 收口：语音/嵌入/视觉三处原来对「地址要不要
    带 /v1」的要求互相矛盾——语音要带、嵌入要不带、视觉要带）。现在一律容忍：
    base 已含版本段（/v1、/v4 等）则直拼功能路径，否则补 /v1。
    例：https://api.siliconflow.cn/v1 + embeddings → .../v1/embeddings；
        https://open.bigmodel.cn/api/paas/v4 + audio/transcriptions → .../v4/audio/transcriptions。"""
    b = str(base or "").rstrip("/")
    if re.search(r"/v\d+$", b, re.IGNORECASE):
        return b + "/" + path.lstrip("/")
    return b + "/v1/" + path.lstrip("/")


def _ai_try_count_usage_quiet(conn, user_id: str, *, receipt=None) -> bool:
    """后台只静默处理超限。实际扣额时才交付日期，供调用方失败时退回原日。"""
    try:
        _ai_count_usage(conn, user_id, receipt=receipt)
    except HTTPException as exc:
        if exc.status_code == 429:
            return False
        raise
    return True


# ---------- 语音转录（第二批：Whisper 兼容端点转发） ----------

AUDIO_MAX_BYTES = 25 * 1024 * 1024
AUDIO_ALLOWED_MIMES = {"audio/webm", "audio/mp4", "audio/mpeg", "audio/wav", "audio/ogg", "audio/x-m4a", "audio/mp3"}
AUDIO_EXT_BY_MIME = {"audio/webm": "webm", "audio/mp4": "m4a", "audio/mpeg": "mp3", "audio/mp3": "mp3",
                     "audio/wav": "wav", "audio/ogg": "ogg", "audio/x-m4a": "m4a"}


def _transcribe_upstream(cfg: dict, data: bytes, mime: str):
    """multipart 转发到 OpenAI 兼容 /v1/audio/transcriptions（标准库手工拼 multipart）。"""
    boundary = "----jianji" + uuid.uuid4().hex
    ext = AUDIO_EXT_BY_MIME.get(mime, "webm")
    parts = []
    parts.append(("--" + boundary + "\r\n"
                  'Content-Disposition: form-data; name="model"\r\n\r\n' +
                  str(cfg["audio_model"]) + "\r\n").encode("utf-8"))
    parts.append(("--" + boundary + "\r\n"
                  'Content-Disposition: form-data; name="file"; filename="audio.' + ext + '"\r\n'
                  "Content-Type: " + mime + "\r\n\r\n").encode("utf-8"))
    parts.append(data)
    parts.append(("\r\n--" + boundary + "--\r\n").encode("utf-8"))
    body = b"".join(parts)
    base = str(cfg["audio_base_url"]).rstrip("/")
    if base.lower().endswith("/audio/transcriptions"):
        url = base  # 填了完整端点：原样使用
    else:
        url = _upstream_url(base, "audio/transcriptions")
    req = urllib.request.Request(
        url,
        data=body, method="POST",
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary,
                 "Authorization": "Bearer " + str(cfg["audio_api_key"])},
    )
    with _urllib_opener(base).open(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _audio_mime_sniff(head: bytes) -> str:
    """按文件头识别音频容器（Round49）：给无法自定义 Content-Type 的机器客户端兜底——
    iOS 快捷指令的「录制音频」以文件体 POST，声明类型常是 application/octet-stream。
    认不出返回空串，调用方按「不支持的音频类型」拒绝。"""
    if len(head) >= 12 and head[0:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if head[0:4] == b"OggS":
        return "audio/ogg"
    if len(head) >= 8 and head[4:8] == b"ftyp":
        return "audio/mp4"
    if head[0:3] == b"ID3" or (len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0):
        return "audio/mpeg"
    if head[0:4] == b"\x1a\x45\xdf\xa3":
        return "audio/webm"
    return ""


async def _transcribe_core(request: Request, user: dict, sniff: bool = False) -> dict:
    """语音转写主体（会话端点 /api/ai/transcribe 与令牌端点 /api/open/v1/transcribe 共用）：
    原始音频字节流 → Whisper 兼容端点 → 文本；与 chat/assist 共用每日频控。
    sniff=True 时声明类型缺失或为 application/octet-stream 则按文件头识别。"""
    if not _ai_user_allowed(user):
        raise HTTPException(status_code=403, detail="管理员未为你开通 AI")
    cfg = ai_cfg()
    if not (str(cfg.get("audio_api_key") or "").strip() and str(cfg.get("audio_model") or "").strip()):
        raise HTTPException(status_code=400, detail="管理员尚未配置语音转录服务（AI 设置 → 语音速记，需 OpenAI 兼容服务商）")
    mime = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if not sniff and mime not in AUDIO_ALLOWED_MIMES:
        raise HTTPException(status_code=400, detail=f"不支持的音频类型: {mime or '(空)'}")
    body = await request.body()
    if sniff and mime in ("", "application/octet-stream"):
        mime = _audio_mime_sniff(body[:16])
    if mime not in AUDIO_ALLOWED_MIMES:
        raise HTTPException(status_code=400, detail=f"不支持的音频类型: {mime or '(空)'}")
    if not body:
        raise HTTPException(status_code=400, detail="空音频")
    if len(body) > AUDIO_MAX_BYTES:
        raise HTTPException(status_code=413, detail="音频超过 25MB 上限")
    # 批4：AI 并发闸 + 专用线程池（原 run_in_threadpool 与全站普通请求共享 anyio 40 线程，
    # 转录最长 120s 一条占一条；先拿槽位再扣额度，满载拒绝不会误耗用户额度。）
    _ai_slot()
    receipt = _AiCharge(user["id"])
    try:
        await run_in_threadpool(_ai_count_usage_for_user, user["id"], receipt)  # B5：写库下线程池
        try:
            obj = await asyncio.get_running_loop().run_in_executor(
                AI_EXECUTOR, _transcribe_upstream, cfg, body, mime)
        except Exception as e:
            await run_in_threadpool(receipt.refund)
            LOGGER.warning("转录上游失败：%r", e)
            raise HTTPException(status_code=502, detail="转录服务调用失败，请稍后重试；若持续失败请联系管理员查看服务日志")
    finally:
        _AI_SEM.release()
    text = str((obj or {}).get("text") or "").strip()
    if not text:
        await run_in_threadpool(receipt.refund)
        raise HTTPException(status_code=502, detail="转录服务未返回文本")
    cfg2 = _chat_cfg_for(user["id"])
    if _chat_ready(cfg2):
        text = await run_in_threadpool(_polish_transcript, cfg2, text)
    return {"ok": True, "text": text}


@app.post("/api/ai/transcribe")
async def ai_transcribe(request: Request, user: dict = Depends(get_current_user)):
    """语音速记（第二批）：原始音频字节流 → Whisper 兼容端点 → 文本。
    与 chat/assist 共用每日频控；建议前端把文本放进快速捕获框由用户确认后再保存。"""
    return await _transcribe_core(request, user)


def _polish_transcript(cfg: dict, text: str) -> str:
    """口述转写整理（flomo 口径）：去语气词与重复口误、补标点，但保留原始用词与表达
    顺序——绝不润色改写。复用对话上游；转录本身已计费，整理不再计费；任何失败
    （上游抖动/拿不到并发槽）静默回落原文，速记主流程永不被整理拖死。"""
    clean = text.strip()
    if len(clean) < 8 or len(clean) > 4000:
        return text  # 过短不值得一次调用；过长整理截断风险大，保持原样
    if not _AI_SEM.acquire(blocking=False):
        return text
    try:
        payload = {
            "model": cfg["model"], "stream": False, "temperature": 0.1, "max_tokens": 2048,
            "messages": [
                {"role": "system",
                 "content": "这是用户口述笔记的语音转写。只做三件事：去掉语气词（嗯、啊、呃、这个、那个等）；"
                            "去掉卡壳和重复口误；给句子补上标点。保留原话的用词、语序和口语习惯，"
                            "不要润色、不要改写、不要增删内容。只输出整理后的文字。"},
                {"role": "user", "content": clean},
            ],
        }
        with _ai_stream_upstream(cfg, payload) as resp:
            obj = json.loads(resp.read().decode("utf-8", "replace"))
        out = str((((obj.get("choices") or [{}])[0]).get("message") or {}).get("content") or "").strip()
        return out or text
    except Exception as e:
        LOGGER.warning("转写整理失败，回落原文：%r", e)
        return text
    finally:
        _AI_SEM.release()


def _list_upstream_models(cfg: dict):
    """GET 上游 /v1/models（Ollama / LM Studio / 云厂商皆兼容），返回模型 id 列表。
    anthropic 协议路由同路径（Claude/GLM anthropic 都提供 /v1/models），仅鉴权头不同。"""
    base = str(cfg["base_url"]).rstrip("/")
    url = base + ("/models" if base.lower().endswith("/v1") else "/v1/models")
    _assert_personal_upstream(cfg)  # 安全专项自查 #5：个人上游出网前的地址闸
    anthropic = str(cfg.get("protocol") or "openai") == "anthropic"
    headers = {}
    if str(cfg.get("api_key") or "").strip():
        if anthropic:
            headers["x-api-key"] = str(cfg["api_key"])
            headers["anthropic-version"] = _ANTHROPIC_VERSION
        else:
            headers["Authorization"] = "Bearer " + str(cfg["api_key"])
    req = urllib.request.Request(url, headers=headers, method="GET")
    with _urllib_opener(url).open(req, timeout=10) as resp:
        obj = json.loads(resp.read().decode("utf-8", "replace"))
    ids = []
    for m in (obj.get("data") or []):
        mid = str((m or {}).get("id") or "").strip()
        if mid:
            ids.append(mid)
    return ids


@app.get("/api/ai/models")
async def ai_models(user: dict = Depends(get_current_user)):
    """对话上游可用模型列表（问答栏模型临时切换的数据源）。未配置/本地未开 → 空列表。"""
    if not _ai_user_allowed(user):
        raise HTTPException(status_code=403, detail="管理员未为你开通 AI")
    cfg = _chat_cfg_for(user["id"])
    if not _chat_ready(cfg):
        return {"ok": True, "items": []}
    try:
        ids = await asyncio.get_running_loop().run_in_executor(AI_EXECUTOR, _list_upstream_models, cfg)
    except Exception as e:
        LOGGER.warning("获取上游模型列表失败 base=%s：%r", cfg.get("base_url"), e)
        raise HTTPException(status_code=502, detail="获取模型列表失败：上游无响应或返回格式异常，请检查 AI 服务地址")
    return {"ok": True, "items": ids}


class AiTestRequest(BaseModel):
    baseUrl: Optional[str] = None
    apiKey: Optional[str] = None
    model: Optional[str] = None
    protocol: Optional[str] = None
    target: str = "auto"  # auto | global（仅管理员）| personal


def _ai_test_error_text(exc: Exception) -> tuple[int, str]:
    """把上游连通异常归一成 (HTTP 状态码, 不泄漏敏感信息的用户可读提示)。"""
    if isinstance(exc, HTTPException):
        return int(exc.status_code), str(exc.detail)
    if isinstance(exc, ValueError) and "个人 AI 服务地址" in str(exc):
        return 400, "个人 AI 服务地址不允许访问（禁止本机/链路本地/云元数据地址）"
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return 502, "认证失败：API Key 无效或没有权限"
        if exc.code == 404:
            return 502, "接口地址或模型不存在（404），请检查地址与模型名"
        if exc.code == 429:
            return 502, "上游返回频率或额度限制（429），请检查配额"
        return 502, f"上游服务返回错误（HTTP {exc.code}）"
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return 502, "连接超时，请检查服务地址或网络"
    text = str(exc or "")
    if "返回数量/形状异常" in text:
        return 502, "向量服务返回格式异常，请检查模型是否支持 Embeddings"
    if any(k in text.lower() for k in ("refused", "unreachable", "name or service", "getaddrinfo", "timed out")):
        return 502, "无法连接到 AI 服务地址，请检查地址是否可达"
    return 502, "连接测试失败，请检查服务地址、API Key 与模型名称"


def _resolve_ai_test_cfg(req: AiTestRequest, user: dict) -> tuple[dict, bool]:
    """组装连通测试配置，防止普通用户借全局 Key 探测任意地址。返回 (cfg, is_personal)。"""
    target = (req.target or "auto").strip().lower()
    if target not in ("auto", "global", "personal"):
        raise HTTPException(status_code=400, detail="不支持的测试目标")
    if target == "global" and user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以测试全局共享 AI 服务")
    is_personal = (target == "personal") or (target == "auto" and user.get("role") != "admin")
    base_in = str(req.baseUrl or "").strip().rstrip("/")
    key_in = str(req.apiKey or "").strip()
    model_in = str(req.model or "").strip()
    proto_in = str(req.protocol or "").strip().lower()
    if base_in and not re.match(r"^https?://", base_in, re.I):
        raise HTTPException(status_code=400, detail="接口地址必须以 http:// 或 https:// 开头")
    if proto_in and proto_in not in ("openai", "anthropic"):
        raise HTTPException(status_code=400, detail="协议仅支持 openai 或 anthropic")
    key_placeholder = (not key_in) or ("..." in key_in) or ("***" in key_in)

    if not is_personal and user.get("role") == "admin":
        cfg = ai_cfg()
        base_changed = bool(base_in and base_in != str(cfg.get("base_url") or "").rstrip("/"))
        if base_in:
            cfg["base_url"] = base_in
        if not key_placeholder:
            cfg["api_key"] = key_in
        elif base_changed:
            cfg["api_key"] = ""  # 地址换了就不能把已存全局 Key 发往新地址
        if model_in:
            cfg["model"] = model_in
        if proto_in:
            cfg["protocol"] = proto_in
        return cfg, False

    conn = get_db()
    try:
        row = conn.execute(
            "SELECT chat_base_url, chat_api_key, chat_model, chat_protocol FROM ai_prefs WHERE user_id = ?",
            (user["id"],),
        ).fetchone()
    finally:
        conn.close()
    stored_base = str(row["chat_base_url"] or "").strip().rstrip("/") if row else ""
    stored_key = str(row["chat_api_key"] or "").strip() if row else ""
    stored_model = str(row["chat_model"] or "").strip() if row else ""
    stored_proto = (str(row["chat_protocol"] or "").strip() or "openai") if row else "openai"
    eff_base = base_in or stored_base
    if not eff_base:
        raise HTTPException(status_code=400, detail="请先填写接口地址")
    base_changed = bool(stored_base and eff_base != stored_base)
    eff_key = stored_key if (key_placeholder and not base_changed) else ("" if key_placeholder else key_in)
    eff_model = model_in or stored_model
    eff_proto = proto_in or stored_proto
    cfg = {
        "base_url": eff_base, "api_key": eff_key, "model": eff_model,
        "protocol": eff_proto, "source": "personal",
    }
    try:
        _assert_personal_upstream(cfg)  # 个人上游出网前必须过 SSRF / 本机地址闸
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return cfg, True


def _probe_ai_upstream(cfg: dict, check_model: bool = True) -> dict:
    """测试对话上游连通性：先拉 /models 验证地址与鉴权，指定模型时再做一次最小对话探测。"""
    if not str(cfg.get("base_url") or "").strip():
        raise HTTPException(status_code=400, detail="请先填写接口地址")
    t0 = time.monotonic()
    models, models_err = [], ""
    try:
        models = _list_upstream_models(cfg)
    except Exception as e:
        code, models_err = _ai_test_error_text(e)
        if code == 400:
            raise HTTPException(status_code=400, detail=models_err)
        if not (check_model and str(cfg.get("model") or "").strip()):
            raise HTTPException(status_code=502, detail=models_err)
    if check_model and str(cfg.get("model") or "").strip():
        payload = {
            "model": cfg["model"],
            "stream": False,
            "temperature": 0,
            "max_tokens": 8,
            "messages": [{"role": "user", "content": "ping"}],
        }
        with _ai_stream_upstream(cfg, payload) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                obj = json.loads(raw)
            except Exception:
                obj = {}
            if not isinstance(obj, dict) or (not obj.get("choices") and not obj.get("content")):
                raise HTTPException(status_code=502, detail="接口有响应，但返回格式不符合对话协议")
    elif models_err:
        raise HTTPException(status_code=502, detail=models_err)
    latency_ms = int((time.monotonic() - t0) * 1000)
    return {"ok": True, "latencyMs": latency_ms, "models": models[:50], "model": str(cfg.get("model") or "")}


@app.post("/api/ai/test")
async def ai_test(req: AiTestRequest, user: dict = Depends(get_current_user)):
    """测试 AI 对话服务连通性（支持未保存的表单参数；个人配置强制走本机/内网地址闸）。"""
    if not _ai_user_allowed(user):
        raise HTTPException(status_code=403, detail="管理员未为你开通 AI")
    cfg, is_personal = _resolve_ai_test_cfg(req, user)
    try:
        res = await asyncio.get_running_loop().run_in_executor(
            AI_EXECUTOR, _probe_ai_upstream, cfg, bool(cfg.get("model"))
        )
    except HTTPException:
        raise
    except Exception as e:
        LOGGER.warning("AI 连通测试失败 personal=%s：%r", is_personal, e)
        code, msg = _ai_test_error_text(e)
        raise HTTPException(status_code=code, detail=msg)
    return res


# ---------- AI 动手模式（Round44：提案制 agent——模型只出提案，执行/撤销在服务端治理） ----------
# 设计（design/round44-ai-agent.html 确认稿）：模型产出结构化操作提案（六件套：标签/移动/
# 新建/追加/改正文/进回收站），用户在前端逐条勾选后 /apply 才真执行；执行前状态全部落入
# agent_ops 日志（整批同 batch_id），/revert 一键还原。安全底线：apply 对每条 action 重新
# 做归属与钳制校验（客户端可能手改载荷），改动前自动存版本快照，删除走回收站 30 天可恢复。

AGENT_MAX_ACTIONS = 20
AGENT_MAX_NOTE_IDS = 50
AGENT_MAX_ITERATIONS = 5   # Round44-2：工具循环上限（search/read 轮数；超限强制收尾）
AGENT_READ_CHARS = 2000    # 单次 read 的正文字符钳制（默认读与选段读同规）
AGENT_OPS = ("tag", "move", "create", "append", "content", "trash")
AGENT_TOOL_PROMPT = (
    "你是简记笔记库的整理助手，可以分多轮使用工具检索后再给出操作提案。"
    "每一轮只输出一个 JSON 对象，不要输出任何其他文字：\n"
    '①需要找笔记：{"tool":"search","query":"关键词"} ——全文检索，返回最多 8 条命中（含 id/标题/标签/摘要）\n'
    '②需要看笔记：{"tool":"read","noteId":"..."} ——返回正文前 2000 字（短笔记首选）\n'
    '③长笔记先看目录：{"tool":"read","noteId":"...","mode":"outline"} ——返回标题大纲与各节字数；'
    '再按节精读：{"tool":"read","noteId":"...","section":2} ——返回第 2 节全文（section 取自大纲序号）\n'
    '④信息够了就收尾：{"reply":"给用户的说明","actions":[..]}\n'
    "actions 可用操作："
    '{"op":"tag","noteIds":[..],"add":[..],"remove":[..]} 批量加/删标签；'
    '{"op":"move","noteIds":[..],"notebookId":".."} 批量移动笔记本；'
    '{"op":"create","title":"..","content":"..","tags":[..],"sourceNoteIds":[..]} 新建笔记'
    '（sourceNoteIds=本条内容所依据的笔记 id，只能取自工具结果；服务端会在文末自动附上来源链接，'
    '你自己不要写来源段落；凭空创作的不用填）；'
    '{"op":"append","noteId":"..","text":".."} 末尾追加文字；'
    '{"op":"content","noteId":"..","content":".."} 整篇替换正文（慎用，会自动存历史版本）；'
    '{"op":"trash","noteIds":[..]} 删除（进回收站，30 天可恢复）。'
    "noteId/notebookId 只能来自工具结果或随消息提供的笔记本清单，绝对禁止编造；"
    "同类改动合并成一条批量操作；只做用户明确要求的事；"
    "大批量整理（如按项目重归类）时充分检索再收尾，宁多查一轮不要漏。"
)


class AgentAskRequest(BaseModel):
    question: str = ""
    noteId: str = ""      # 当前打开的笔记（可选：作为语境首位）
    history: list = []    # Round44-2：最近对话轮（供多轮修正；服务端截到最近 4 轮）


class AgentApplyRequest(BaseModel):
    actions: list[dict] = Field(default_factory=list)
    # 旧客户端不带时仍允许执行。只要提供此映射，每个要改写的既有目标都须匹配。
    expectedStates: Optional[dict[str, dict]] = Field(default=None, max_length=AGENT_MAX_ACTIONS * AGENT_MAX_NOTE_IDS)


class AgentRevertRequest(BaseModel):
    batchId: str = ""


def _agent_owned_note(conn, user_id: str, note_id: str):
    """agent 操作的目标必须存在、属于本人且未在回收站。
    Round51：设了「不参与 AI」的笔记同样拒绝——检索/读取拿不到它，整理也不能改它
    （加标签、移笔记本也不行：模型本就不该知道这篇笔记的存在）。"""
    note = conn.execute(
        "SELECT * FROM notes WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
        (note_id, user_id),
    ).fetchone()
    if not note:
        raise HTTPException(status_code=400, detail=f"笔记不存在或不属于你: {str(note_id)[:24]}")
    if _is_ai_excluded(note, conn):
        raise HTTPException(status_code=400, detail=AI_EXCLUDED_MSG)
    return note


AGENT_MAX_SOURCES = 10   # create 可带的来源笔记上限
# 新建笔记末尾的来源块（见 _agent_source_block）；重复校验时先摘掉旧的再按当前来源重接
_AGENT_SOURCE_TAIL = re.compile(r"\n*---\n来源\n(?:\d+\. [^\n]*\n?)*$")


def _agent_source_notes(conn, user_id: str, raw) -> list:
    """create 的来源笔记：模型只给 id，服务端按本人存活笔记过滤——编造/他人/已删 id
    静默剔除（来源是附属信息，不因它否决整条提案），去重保序，最多 AGENT_MAX_SOURCES 篇。
    标题取自库内真实值，模型不参与来源文本（防借来源行注入任意文字）。
    Round51：「不参与 AI」的笔记同样静默剔除（标题也不进提案）。"""
    out, seen = [], set()
    for x in (raw if isinstance(raw, list) else []):
        nid = str(x or "").strip()
        if not nid or nid in seen:
            continue
        row = conn.execute(
            f"SELECT id, title FROM notes WHERE id = ? AND user_id = ? AND deleted_at IS NULL AND {_ai_visible_sql()}",
            (nid, user_id)).fetchone()
        if not row:
            continue
        seen.add(nid)
        out.append({"id": row["id"], "title": str(row["title"] or "").strip()})
        if len(out) >= AGENT_MAX_SOURCES:
            break
    return out


def _agent_source_block(notes: list) -> str:
    """来源块文本（Round49，对标 Heptabase 带引用建卡 / 思源 AI 写入溯源）：
    正文后空一行接分割线（紧贴上一行会被 Markdown 当成标题下划线），再按编号列出来源。
    标题含 [[ ]] | # 或换行时不成链、退化为纯文本——否则会被解析成别的目标或标成失效链。"""
    lines = ["---", "来源"]
    for i, n in enumerate(notes, 1):
        title = n["title"]
        plain = not title or re.search(r"[\[\]|#\r\n]", title)
        lines.append(f"{i}. {title or '未命名'}" if plain else f"{i}. [[{title}]]")
    return "\n".join(lines)


def _agent_with_sources(content: str, notes: list) -> str:
    """把来源块接到正文末尾。幂等：提案与执行两趟都过校验，不重复追加；
    两趟之间来源标题变了则整块按最新标题重接。没有来源时正文原样返回。"""
    if not notes:
        return content
    body = _AGENT_SOURCE_TAIL.sub("", str(content or "")).rstrip()
    return (body + "\n\n" + _agent_source_block(notes)).lstrip("\n")


def _agent_validate_action(a: dict, conn, user_id: str) -> dict:
    """白名单 + 归属 + 钳制（ask 出口与 apply 入口共用，单一数据源）。返回规范化 action。"""
    op = str((a or {}).get("op") or "")
    if op not in AGENT_OPS:
        raise HTTPException(status_code=400, detail=f"不支持的操作类型: {op or '(空)'}")
    ids = list(dict.fromkeys([str(x) for x in (a.get("noteIds") or []) if str(x).strip()][:AGENT_MAX_NOTE_IDS]))
    if op == "tag":
        if not ids:
            raise HTTPException(status_code=400, detail="tag 操作缺少 noteIds")
        add = [str(t).strip().lstrip("#") for t in (a.get("add") or []) if str(t).strip()][:10]
        remove = [str(t).strip().lstrip("#") for t in (a.get("remove") or []) if str(t).strip()][:10]
        if not add and not remove:
            raise HTTPException(status_code=400, detail="tag 操作缺少 add/remove")
        for nid in ids:
            _agent_owned_note(conn, user_id, nid)
        return {"op": "tag", "noteIds": ids, "add": add, "remove": remove}
    if op == "move":
        if not ids:
            raise HTTPException(status_code=400, detail="move 操作缺少 noteIds")
        nb = str(a.get("notebookId") or "")
        if not conn.execute("SELECT id FROM notebooks WHERE id = ? AND user_id = ? AND COALESCE(ai_excluded, 0) = 0",
                            (nb, user_id)).fetchone():
            raise HTTPException(status_code=400, detail="目标笔记本不存在")
        for nid in ids:
            _agent_owned_note(conn, user_id, nid)
        return {"op": "move", "noteIds": ids, "notebookId": nb}
    if op == "create":
        title = str(a.get("title") or "").strip()[:200]
        if not title:
            raise HTTPException(status_code=400, detail="create 操作缺少标题")
        content = str(a.get("content") or "")[:50000]
        tags = [str(t).strip().lstrip("#") for t in (a.get("tags") or []) if str(t).strip()][:10]
        out = {"op": "create", "title": title, "content": content, "tags": tags}
        # Round49：来源笔记——服务端按真实标题在文末附上链接（提案卡上即最终落库的正文）
        srcs = _agent_source_notes(conn, user_id, a.get("sourceNoteIds"))
        if srcs:
            out["content"] = _agent_with_sources(content, srcs)
            out["sourceNoteIds"] = [s["id"] for s in srcs]
        return out
    if op == "append":
        note = _agent_owned_note(conn, user_id, str(a.get("noteId") or ""))
        text = str(a.get("text") or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="append 操作缺少追加内容")
        return {"op": "append", "noteId": note["id"], "text": text[:8000]}
    if op == "content":
        note = _agent_owned_note(conn, user_id, str(a.get("noteId") or ""))
        content = str(a.get("content") or "")
        if not content.strip():
            raise HTTPException(status_code=400, detail="content 操作缺少正文")
        return {"op": "content", "noteId": note["id"], "content": content[:50000]}
    # trash
    if not ids:
        raise HTTPException(status_code=400, detail="trash 操作缺少 noteIds")
    for nid in ids:
        _agent_owned_note(conn, user_id, nid)
    return {"op": "trash", "noteIds": ids}


def _agent_targets(action: dict) -> list:
    if action["op"] == "create":
        return []
    return action["noteIds"] if "noteIds" in action else [action["noteId"]]


def _agent_state(conn, user_id: str, nid: str):
    row = conn.execute("SELECT * FROM notes WHERE id = ? AND user_id = ?", (nid, user_id)).fetchone()
    return note_guard.state(row) if row else None


def _agent_set_field(conn, user_id: str, row, field: str, value):
    """持写锁修改 AI 可写的单列。标签和移动不留正文快照，但必须像正文一样推进版本。"""
    if field == "tags":
        sql = "UPDATE notes SET tags = ?, updated_at = ? WHERE id = ? AND user_id = ?"
        value = json.dumps(value, ensure_ascii=False)
    elif field == "notebook_id":
        sql = "UPDATE notes SET notebook_id = ?, updated_at = ? WHERE id = ? AND user_id = ?"
    elif field == "deleted_at":
        sql = "UPDATE notes SET deleted_at = ?, updated_at = ? WHERE id = ? AND user_id = ?"
    else:
        raise ValueError(field)
    conn.execute(sql, (value, next_note_timestamp(row), row["id"], user_id))


def _agent_apply_one(conn, user_id: str, a: dict, ts: int) -> dict:
    """在写锁内记录每一步的实际后状态。不能等到批次末尾才读取重复目标。"""
    before = _agent_execute(conn, user_id, a, ts)
    ids = [before["noteId"]] if a["op"] == "create" else before["notes"]
    before["after"] = {nid: _agent_state(conn, user_id, nid) for nid in ids}
    return before


def _agent_execute(conn, user_id: str, a: dict, ts: int) -> dict:
    op = a["op"]
    if op == "create":
        nid = uuid.uuid4().hex
        nb_id = _open_note_target_nb(conn, user_id, "")
        conn.execute(
            "INSERT INTO notes (id, user_id, notebook_id, title, content, tags, title_edited, created_at, updated_at,"
            " content_source) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (nid, user_id, nb_id, a["title"], a["content"],
             json.dumps(a["tags"], ensure_ascii=False), 1, ts, ts, NOTE_SRC_AI),
        )
        _rebuild_links(conn, user_id, nid, a["content"])
        return {"noteId": nid}
    if op in ("append", "content"):
        note = _agent_owned_note(conn, user_id, a["noteId"])
        old = str(note["content"] or "")
        new = (old.rstrip() + "\n\n" + a["text"]) if op == "append" else a["content"]
        _overwrite_note(conn, note, user_id, content=new, source=NOTE_SRC_AI)
        return {"notes": {a["noteId"]: old}}
    before = {}
    for nid in a["noteIds"]:
        row = _agent_owned_note(conn, user_id, nid)
        if op == "tag":
            cur = before[nid] = _tags_of(row["tags"])
            new = [t for t in cur if t not in a["remove"]] + [t for t in a["add"] if t not in cur]
            _agent_set_field(conn, user_id, row, "tags", new)
        elif op == "move":
            before[nid] = row["notebook_id"]
            _agent_set_field(conn, user_id, row, "notebook_id", a["notebookId"])
        else:  # trash
            before[nid] = None
            _agent_set_field(conn, user_id, row, "deleted_at", ts)
    return {"notes": before}


def _agent_revert_one(conn, user_id: str, op: str, args: dict, before: dict, ts: int,
                      *, undone=None, blocked=None):
    """逐笔核对后再撤销。已冲突的同篇更早操作也不能再撤，以免越过手改。"""
    undone = set() if undone is None else undone
    blocked = {} if blocked is None else blocked
    notes = {before["noteId"]: None} if op == "create" else before["notes"]
    reverted, conflicts = 0, []
    for nid, old in notes.items():
        expected = before.get("after", {}).get(nid)
        row = conn.execute("SELECT * FROM notes WHERE id = ? AND user_id = ?", (nid, user_id)).fetchone()
        reason, fields = "", []
        if nid in blocked:
            reason, fields = blocked[nid]
        elif not expected:
            reason = "missing_snapshot"  # 老日志无后状态，无法证明当前内容仍属于这次提案
        elif not row:
            reason = "missing_note"
        else:
            fields = note_guard.differences(expected, note_guard.state(row), own_undo=nid in undone)
            if fields:
                reason = "changed"
            elif op == "move" and not conn.execute("SELECT 1 FROM notebooks WHERE id = ? AND user_id = ?",
                                                    (old, user_id)).fetchone():
                reason, fields = "missing_notebook", ["notebookId"]
        if reason:
            blocked[nid] = (reason, fields)
            conflicts.append({"noteId": nid, "op": op, "reason": reason, "fields": fields})
            continue
        if op in ("content", "append"):
            _overwrite_note(conn, row, user_id, content=old, source=NOTE_SRC_ROLLBACK)
        elif op == "trash":
            _restore_trashed_note(conn, nid, user_id)
        elif op == "create":
            _agent_set_field(conn, user_id, row, "deleted_at", ts)
        elif op in ("tag", "move"):
            _agent_set_field(conn, user_id, row, "tags" if op == "tag" else "notebook_id", old)
        else:
            raise ValueError(op)
        undone.add(nid)
        reverted += 1
    return reverted, conflicts


def _extract_outline(content: str) -> list:
    """Markdown 标题大纲（agent read 工具的 outline/section 协议基础）。
    返回 [{line(0 基行号), level, title}]；跳过围栏代码块内的 # 行。"""
    out, fence = [], False
    for i, line in enumerate(str(content or "").split("\n")):
        if line.strip().startswith("```"):
            fence = not fence
            continue
        if fence:
            continue
        m = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if m:
            out.append({"line": i, "level": len(m.group(1)), "title": m.group(2)})
    return out


def _agent_tool_exec(conn, user_id: str, tool_obj: dict):
    """执行 agent 的只读工具（search/read）。返回值直接作为下一轮的工具结果进语境。
    Round47：read 支持 outline→section 两级导航（Joplin 3.7.22 同思路）——长笔记
    先看目录再按节精读，同样的 token 预算能覆盖整篇；默认读保持前 2000 字不变。"""
    tool = str((tool_obj or {}).get("tool") or "")
    if tool == "search":
        q = str(tool_obj.get("query") or "").strip()[:100]
        if not q:
            return {"error": "search 缺少 query"}
        hits = _search_notes_db(conn, user_id, q, limit=8, for_ai=True)
        return {"hits": [{"id": h["id"], "title": h["title"], "tags": h.get("tags") or [],
                          "snippet": str(h.get("content") or "")[:160]} for h in hits]}
    if tool == "read":
        try:
            note = _agent_owned_note(conn, user_id, str(tool_obj.get("noteId") or ""))
        except HTTPException as e:
            # 不存在/已删/「不参与 AI」都回给模型一句话，让它换目标，而不是让整轮对话失败
            return {"error": str(e.detail)}
        content = str(note["content"] or "")
        if str(tool_obj.get("mode") or "") == "outline":
            outline = _extract_outline(content)
            lines = content.split("\n")
            # 每节字数 = 本标题行到下一标题行（不含）之间的字符数；0 号节给开头 300 字预览
            secs = []
            for idx, o in enumerate(outline):
                end = outline[idx + 1]["line"] if idx + 1 < len(outline) else len(lines)
                chars = sum(len(l) for l in lines[o["line"]:end])
                secs.append({"section": idx + 1, "level": o["level"], "title": o["title"], "chars": chars})
            return {"id": note["id"], "title": note["title"], "totalChars": len(content),
                    "outline": secs, "head": content[:300]}
        sec = tool_obj.get("section")
        if sec is not None:
            outline = _extract_outline(content)
            try:
                n = int(sec)
            except (TypeError, ValueError):
                return {"error": "section 必须是大纲序号（整数）"}
            if not outline:
                return {"error": "本笔记没有标题大纲，请用默认 read 直接读"}
            if n < 1 or n > len(outline):
                return {"error": f"section 超出范围（本笔记共 {len(outline)} 节）"}
            lines = content.split("\n")
            start = outline[n - 1]["line"]
            end = outline[n]["line"] if n < len(outline) else len(lines)
            text = "\n".join(lines[start:end])[:AGENT_READ_CHARS]
            return {"id": note["id"], "title": note["title"], "section": n,
                    "heading": outline[n - 1]["title"], "content": text}
        return {"id": note["id"], "title": note["title"], "tags": _tags_of(note["tags"]),
                "content": content[:AGENT_READ_CHARS]}
    return {"error": "未知工具；检索完请直接输出 reply+actions 收尾"}


def _agent_call_once(cfg: dict, msgs: list) -> str:
    """工具循环的单轮上游调用（非流式），返回模型原文。失败抛异常由调用方统一处理。"""
    payload = {"model": cfg["model"], "stream": False, "temperature": 0.2,
               "max_tokens": cfg["max_tokens"], "messages": msgs}
    with _ai_stream_upstream(cfg, payload) as resp:
        obj = json.loads(resp.read().decode("utf-8", "replace"))
    return str(obj["choices"][0]["message"]["content"])


def _agent_loop_events(cfg: dict, user_id: str, question: str, history: list, top_note_id: str, receipt):
    """Round44-2：agent 工具循环（对标 Notion/Tana 的 agentic 执行）——模型自主决定
    search/read 哪些笔记，查够才出提案；每轮向前端推 progress 事件（可见性），上限
    AGENT_MAX_ITERATIONS 轮后强制收尾。只读工具自主、写操作仍走提案卡审批，安全模型不变。"""
    def _sse(obj):
        return "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"

    msgs = [{"role": "system", "content": _ai_with_instructions(AGENT_TOOL_PROMPT, _ai_instructions_for(user_id))}]
    hist = []
    for m in (history or [])[-8:]:
        if isinstance(m, dict) and m.get("role") in ("user", "assistant"):
            c = str(m.get("content") or "").strip()[:500]
            if c:
                hist.append({"role": m["role"], "content": c})
    try:
        conn = get_db()
        try:
            nbs = conn.execute(
                "SELECT id, name FROM notebooks WHERE user_id = ? AND COALESCE(ai_excluded, 0) = 0 ORDER BY created_at",
                (user_id,),
            ).fetchall()
        finally:
            conn.close()
        nb_text = "\n".join(f'- {n["id"]} | {n["name"]}' for n in nbs) or "（暂无笔记本）"
        first = "笔记本清单（notebookId 唯一合法来源）：\n" + nb_text
        if hist:
            first += "\n\n最近对话（供理解指代，如「不对，是那三篇」）：\n" + "\n".join(
                ("用户：" if m["role"] == "user" else "助手：") + m["content"] for m in hist)
        first += "\n\n用户指令：" + question
        if top_note_id:
            first += "\n（用户当前打开的笔记 id：" + top_note_id + "）"
        msgs.append({"role": "user", "content": first})

        actions, reply = [], ""
        seen_states = {}
        for iteration in range(1, AGENT_MAX_ITERATIONS + 1):
            raw = _agent_call_once(cfg, msgs)
            try:
                m = re.search(r"\{.*\}", raw, re.S)
                parsed = json.loads(m.group(0) if m else raw)
            except Exception:
                parsed = {"tool": "search", "query": ""}  # 没按 JSON 输出：当无效轮，逼模型重试
            if not isinstance(parsed, dict) or ("tool" in parsed and "actions" not in parsed):
                if isinstance(parsed, dict) and parsed.get("tool"):
                    tool_obj = parsed
                else:
                    tool_obj = {"tool": "__invalid__"}
            elif "actions" in parsed or "reply" in parsed:
                tool_obj = None  # 收尾
            else:
                tool_obj = {"tool": "__invalid__"}
            if tool_obj is None:
                reply = str(parsed.get("reply") or "").strip()[:1000]
                raw_actions = parsed.get("actions") if isinstance(parsed.get("actions"), list) else []
                break
            conn = get_db()
            try:
                # 只在本轮本地取材时持有读快照。模型思考期间的改动不能悄悄成为提案基线。
                conn.execute("BEGIN")
                result = _agent_tool_exec(conn, user_id, tool_obj)
                for hit in result.get("hits", [result]):
                    nid = hit.get("id")
                    if nid and nid not in seen_states:
                        seen_states[nid] = _agent_state(conn, user_id, nid)
            finally:
                conn.close()
            if tool_obj.get("tool") == "search":
                note = "检索「" + str(tool_obj.get("query") or "")[:30] + "」"
            elif tool_obj.get("tool") == "read":
                # Round47：读法可辨——大纲/选段导航让用户看得出模型在按目录深读长笔记
                r_title = str(result.get("title") or "") if isinstance(result, dict) else ""
                if str(tool_obj.get("mode") or "") == "outline":
                    note = "查看大纲「" + r_title[:20] + "」"
                elif tool_obj.get("section") is not None:
                    note = "精读「" + r_title[:20] + "」第" + str(tool_obj.get("section")) + "节"
                else:
                    note = "阅读「" + r_title[:20] + "」"
            else:
                note = "组织提案中…"
            yield _sse({"type": "progress", "step": iteration, "note": note,
                        "hits": len(result.get("hits", [])) if isinstance(result, dict) else 0})
            msgs.append({"role": "assistant", "content": raw[:4000]})
            msgs.append({"role": "user", "content": "工具结果：" + json.dumps(result, ensure_ascii=False)})
        else:
            # 轮次耗尽：强制收尾一轮（模型带着全部工具结果做最终提案）
            yield _sse({"type": "progress", "step": AGENT_MAX_ITERATIONS, "note": "汇总检索结果，生成提案…"})
            msgs.append({"role": "user",
                         "content": "已达检索轮次上限。请基于以上全部工具结果立即收尾，只输出 {\"reply\":..,\"actions\":[..]}"})
            raw = _agent_call_once(cfg, msgs)
            try:
                m = re.search(r"\{.*\}", raw, re.S)
                parsed = json.loads(m.group(0) if m else raw)
                reply = str((parsed or {}).get("reply") or "").strip()[:1000]
                raw_actions = parsed.get("actions") if isinstance(parsed.get("actions"), list) else []
            except Exception:
                reply = raw.strip()[:1000]
                raw_actions = []
        conn = get_db()
        try:
            conn.execute("BEGIN")
            expected_states = {}
            for a in raw_actions[:AGENT_MAX_ACTIONS]:
                if not isinstance(a, dict):
                    continue
                try:
                    norm = _agent_validate_action(a, conn, user_id)
                    for nid in _agent_targets(norm):
                        if nid not in expected_states:
                            expected_states[nid] = seen_states.get(nid) or _agent_state(conn, user_id, nid)
                    actions.append(norm)
                except HTTPException:
                    continue  # 单条非法（如编造 id）静默剔除，不拖垮整批
        finally:
            conn.close()
        yield _sse({"type": "final", "reply": reply, "actions": actions, "expectedStates": expected_states})
    except Exception as e:
        receipt.refund()  # 上游失败不耗额度（对齐 chat 审计 #22）
        LOGGER.warning("agent 循环失败：%r", e)
        yield _sse({"type": "error", "message": "AI 服务调用失败，请稍后重试"})


@app.post("/api/ai/agent")
def ai_agent(req: AgentAskRequest, user: dict = Depends(get_current_user)):
    if not _ai_user_allowed(user):
        raise HTTPException(status_code=403, detail="管理员未为你开通 AI")
    cfg = _chat_cfg_for(user["id"])
    if not _chat_ready(cfg):
        raise HTTPException(status_code=400, detail="尚未配置 AI 服务：可在「设置 → AI 与智能服务 → 个人 AI 服务」填入自己的接口地址与 Key；或联系管理员配置共享服务")
    question = str(req.question or "").strip()[:2000]
    if not question:
        raise HTTPException(status_code=400, detail="指令不能为空")
    top_note = str(req.noteId or "").strip()
    _ai_slot()
    # 安全专项自查 #1（2026-11-24）：handed_off 必须在占槽**之后、进 try 之前**初始化——
    # 此前它只在扣额成功后才赋值，额度用尽时 _ai_count_usage 抛 429、finally 里引用未赋值
    # 局部变量 → UnboundLocalError 顶替 429 成 500，且槽位永不归还；连点 8 次后全站 AI
    # 持续「繁忙」直到重启。与 ai_chat 同一写法（守卫 test_api.TestSecurityAudit2026_11）。
    handed_off = False
    try:
        receipt = _AiCharge(user["id"])
        _ai_count_usage_for_user(user["id"], receipt)
        handed_off = True  # 槽位生命周期移交：bridge finally + BackgroundTask 双保险归还
        _rel = {"v": False}

        def _release_slot():
            if not _rel["v"]:
                _rel["v"] = True
                _AI_SEM.release()

        def _gen():
            try:
                # 首轮上游失败等异常在生成器内部转 error 事件并退额度
                yield from _agent_loop_events(cfg, user["id"], question, req.history, top_note, receipt)
                receipt.day = None  # 正常走完（含 error 事件内部已退）：额度归属已定
            finally:
                receipt.refund()

        return StreamingResponse(
            _ai_stream_bridge(_gen(), _release_slot),
            media_type="text/event-stream", headers=_SSE_HEADERS,
            background=BackgroundTask(_release_slot),
        )
    finally:
        if not handed_off:
            _AI_SEM.release()


@app.post("/api/ai/agent/apply")
def ai_agent_apply(req: AgentApplyRequest, user: dict = Depends(get_current_user)):
    """执行一批提案：单事务逐条落库 + 前状态入 agent_ops（整批同 batch_id）。失败整体回滚。"""
    if not req.actions or len(req.actions) > AGENT_MAX_ACTIONS:
        raise HTTPException(status_code=400, detail=f"actions 数量须在 1-{AGENT_MAX_ACTIONS} 之间")
    batch = uuid.uuid4().hex
    ts = now_ms()
    conn = get_db()
    applied = 0
    try:
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            raise HTTPException(status_code=503, detail="服务器正忙，请稍后重试")
        try:
            # 在第一条写入之前统一检查，重复目标只对照批次开始状态，不与自己的上一条写入冲突。
            actions = [_agent_validate_action(a, conn, user["id"]) for a in req.actions]
            if req.expectedStates is not None:
                for nid in dict.fromkeys(n for a in actions for n in _agent_targets(a)):
                    expected = req.expectedStates.get(nid)
                    if not expected or note_guard.differences(expected, _agent_state(conn, user["id"], nid), client=True):
                        raise HTTPException(status_code=409, detail="笔记已变更或缺少原稿，请重新读取笔记后再生成提案")
            journal = []
            for norm in actions:
                before = _agent_apply_one(conn, user["id"], norm, ts)
                journal.append((norm["op"], norm, before))
                applied += 1
            for op, args, before in journal:
                conn.execute(
                    "INSERT INTO agent_ops (id, user_id, batch_id, op, args_json, before_json, created_at, reverted_at)"
                    " VALUES (?,?,?,?,?,?,?,NULL)",
                    (uuid.uuid4().hex, user["id"], batch, op,
                     json.dumps(args, ensure_ascii=False), json.dumps(before, ensure_ascii=False), ts),
                )
            conn.commit()
        except HTTPException:
            conn.rollback()
            raise
        except Exception:
            conn.rollback()
            LOGGER.exception("agent apply 失败，已整体回滚")
            raise HTTPException(status_code=500, detail="执行失败，已整体回滚，未改动任何笔记")
    finally:
        conn.close()
    _touch()  # SSE 通知全端刷新
    return {"ok": True, "batchId": batch, "applied": applied}


@app.post("/api/ai/agent/revert")
def ai_agent_revert(req: AgentRevertRequest, user: dict = Depends(get_current_user)):
    """撤销整批：按 agent_ops 前状态反向还原，并标记 reverted_at（一批只能撤一次）。"""
    batch = str(req.batchId or "").strip()
    if not batch:
        raise HTTPException(status_code=400, detail="缺少 batchId")
    ts = now_ms()
    conn = get_db()
    reverted, conflicts = 0, []
    undone, blocked = set(), {}
    try:
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            raise HTTPException(status_code=503, detail="服务器正忙，请稍后重试")
        try:
            rows = conn.execute(
                "SELECT op, args_json, before_json FROM agent_ops"
                " WHERE batch_id = ? AND user_id = ? AND reverted_at IS NULL ORDER BY rowid DESC",
                (batch, user["id"]),
            ).fetchall()
            if not rows:
                raise HTTPException(status_code=404, detail="没有可撤销的操作（可能已撤销过）")
            for r in rows:
                count, skipped = _agent_revert_one(conn, user["id"], r["op"],
                                                   json.loads(r["args_json"]), json.loads(r["before_json"]), ts,
                                                   undone=undone, blocked=blocked)
                reverted += count
                conflicts.extend(skipped)
            conn.execute("UPDATE agent_ops SET reverted_at = ? WHERE batch_id = ? AND user_id = ? AND reverted_at IS NULL",
                         (ts, batch, user["id"]))
            conn.commit()
        except HTTPException:
            conn.rollback()
            raise
        except Exception:
            conn.rollback()
            LOGGER.exception("agent revert 失败，已整体回滚")
            raise HTTPException(status_code=500, detail="撤销失败，数据未变动")
    finally:
        conn.close()
    if reverted:
        _touch()
    return {"ok": True, "reverted": reverted, "skipped": len(conflicts), "conflicts": conflicts}


# ---------- 链接预览（第三批：OG 元数据抓取 + SSRF 防护 + 7 天缓存） ----------

LP_CACHE_MS = 7 * 24 * 3600 * 1000
LP_MAX_BYTES = 512 * 1024
LP_WORKERS = 4
LP_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=LP_WORKERS, thread_name_prefix="jianji-linkpreview")
LP_GATE = threading.BoundedSemaphore(LP_WORKERS)


# 审计 R5-F2：这些段在 Python 的 ipaddress 判定里既不是 global 也不是 loopback/link_local/
# reserved —— 自托管「局域网放行」模式下会漏网，必须显式拉黑：
#   0.0.0.0/8        Linux 上等效本机回环
#   100.100.0.0/16   阿里云元数据服务 100.100.100.200（落在 CGNAT 段内，is_global=False）
#   192.0.0.0/24     IETF 协议分配
#   198.18.0.0/15    benchmarking，容器网络可能路由到宿主
#   192.0.2/198.51.203.0 与 2001:db8::/32   文档/测试地址
# 注：allow_private_lan 的语义是「只拦下列危险段」，10/172.16-31/192.168/fc00::/7
# 属合法局域网目标，不在黑名单内（与修复前的放行面保持一致，只做减法不做减法之外的收紧）。
_ALWAYS_BLOCKED = ("0.0.0.0/8", "100.100.0.0/16", "192.0.0.0/24", "192.0.2.0/24",
                   "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32",
                   # AWS IPv6 实例元数据端点（落在 fc00::/7「局域网放行」段内，is_link_local 判不出来）
                   "fd00:ec2::254/128")


def _resolve_ips(host: str, port: int):
    """解析出全部 IP（失败返回空列表）。ipv4-mapped IPv6 归一成 IPv4，
    免得 ::ffff:127.0.0.1 靠运行时的 is_loopback 版本差异蒙混过关。"""
    import ipaddress
    import socket
    try:
        ipaddress.ip_address(host)
        infos = [(socket.AF_INET6, socket.SOCK_STREAM, 0, "", (host, port))]
    except ValueError:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    out = []
    for info in infos:
        raw = info[4][0]
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:  # 作用域后缀（fe80::1%eth0）
            continue
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        out.append(ip)
    return out


def _ip_is_denied(ip) -> bool:
    """局域网放行模式下仍要拦下的地址：回环/链路本地/组播/保留/未指定 + 显式黑名单段。"""
    import ipaddress
    if ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        return True
    if ip.is_loopback or ip.is_link_local:
        return True
    return any(ip in ipaddress.ip_network(cidr) for cidr in _ALWAYS_BLOCKED)


def _lp_url_is_safe(url: str, allow_private_lan: bool = False) -> bool:
    """SSRF 防线：仅 http(s)，且域名解析出的全部地址必须落在允许网段。
    allow_private_lan=True 时放行局域网网段（192.168/10/172.16-31、fc00::/7 等）——
    自托管场景 webhook 打局域网 ntfy/Home Assistant 是合法用途；但回环（127.*、::1）、
    链路本地（169.254.* 云元数据）、CGNAT 里的云元数据段（100.100.*）、Linux 伪回环
    0.0.0.0/8 与 benchmark 段无论如何都拦（审计 R5-F2）。
    DNS TOCTOU（解析校验与实际请求各自解析一次）由 _pin_resolution 在抓取时复检收敛
    （审计 R5-F1）。"""
    try:
        u = urllib.parse.urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            return False
        port = u.port or (443 if u.scheme == "https" else 80)
        if not allow_private_lan:
            # 公网模式：保留原「非 global 一律拦」的严格语义，只额外做 mapped 归一
            return all(ip.is_global for ip in _resolve_ips(u.hostname, port))
        ips = _resolve_ips(u.hostname, port)
        return bool(ips) and not any(_ip_is_denied(ip) for ip in ips)
    except Exception:
        return False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """禁用 urlopen 的自动重定向：30x 交给 _safe_fetch 手动逐跳复检。
    默认自动跟随会绕过首跳的 SSRF 解析校验（审计 #6/#7）。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _pin_resolution(url: str):
    """审计 R5-F1：把「校验用的解析」与「实际连接」收口到同一次解析结果上。
    urlopen 会自己再解析一次，TTL 极短的恶意域名可在校验通过后翻到 127.0.0.1
    （DNS rebinding）。这里在校验后短暂延迟再解析一次比对：两次结果不一致即拒绝。
    残余窗口远小于原来的「任意长」；根治需绑定已解析 IP 建连 + 手工 Host/SNI，
    那会牺牲 SNI/虚拟主机正确性，家用自托管场景不换。"""
    import time
    u = urllib.parse.urlparse(url)
    if not u.hostname:
        return
    port = u.port or (443 if u.scheme == "https" else 80)
    first = _resolve_ips(u.hostname, port)
    time.sleep(0.05)
    second = _resolve_ips(u.hostname, port)
    if {str(ip) for ip in first} != {str(ip) for ip in second}:
        raise ValueError("该地址域名解析不稳定（疑似 DNS rebinding），已拒绝抓取")


def _safe_fetch(url: str, *, data=None, headers=None, method: str = "GET",
                timeout: int = 8, allow_private_lan: bool = False, max_hops: int = 3):
    """带 SSRF 防线的抓取：每一跳（含重定向落点）都重新过解析校验并复检解析稳定性。
    重定向后一律降为无 body 的 GET；跳数超限/目标不安全抛 ValueError（调用方按终局失败处理）。"""
    opener = urllib.request.build_opener(_NoRedirect)
    current = url
    for hop in range(max_hops + 1):
        if not _lp_url_is_safe(current, allow_private_lan=allow_private_lan):
            raise ValueError("该地址不允许抓取（禁回环/链路本地/云元数据等非允许地址）")
        _pin_resolution(current)
        req = urllib.request.Request(
            current,
            data=data if hop == 0 else None,
            headers=headers or {},
            method=method if hop == 0 else "GET",
        )
        try:
            return opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            try:
                if e.status in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                    current = urllib.parse.urljoin(current, e.headers["Location"])
                    continue
            finally:
                # 3xx / 4xx / 5xx 响应也是一条打开的连接：这里是后端外呼的唯一出口，
                # 无论跟随重定向还是抛给调用方，都先关掉（不等垃圾回收；本地接入的 HttpApi._call 同款）
                e.close()
            raise
    raise ValueError("重定向次数过多")


def _lp_fetch_page(url: str):
    """抓页面（限 512KB）返回文本。抽成独立函数便于测试 mock。
    ⚠️ 2026-09-23 P0 热修：此处曾残留一份裸 urlopen 的同名旧定义（后定义覆盖前定义），
    使逐跳重定向复检整体失效——只保留 _safe_fetch 版本，回归守卫见
    test_api.TestLinkPreview.test_ssrf_guard_active。"""
    with _safe_fetch(url, headers={"User-Agent": "Mozilla/5.0 (compatible; JianjiBot/1.0)"}) as resp:
        return resp.read(LP_MAX_BYTES).decode("utf-8", "replace")


def _lp_parse_og(html: str, url: str) -> dict:
    """从 HTML 抽 og:title/og:description/og:image，缺啥回退 <title>/描述留空。"""
    import html as _html

    def meta(prop):
        m = re.search(r'<meta[^>]+(?:property|name)=["\']' + re.escape(prop) + r'["\'][^>]*content=["\']([^"\']*)["\']', html, re.I)
        if not m:
            m = re.search(r'<meta[^>]+content=["\']([^"\']*)["\'][^>]*(?:property|name)=["\']' + re.escape(prop) + r'["\']', html, re.I)
        return _html.unescape(m.group(1)).strip() if m else ""

    t = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    title = meta("og:title") or (t.group(1).strip() if t else "")
    image = meta("og:image")
    if image and image.startswith("/"):
        u = urllib.parse.urlparse(url)
        image = u.scheme + "://" + u.netloc + image
    return {"title": title[:200], "description": meta("og:description")[:300], "image": image[:500]}


class LinkPreviewRequest(BaseModel):
    url: str


def _link_preview_sync(url: str) -> dict:
    """Run all blocking SQLite/DNS/HTTP work on the dedicated preview pool."""
    conn = get_db()
    try:
        cached = conn.execute("SELECT * FROM link_previews WHERE url = ?", (url,)).fetchone()
        if cached and now_ms() - cached["fetched_at"] < LP_CACHE_MS:
            return {"ok": True, "title": cached["title"], "description": cached["description"],
                    "image": cached["image"], "cached": True}
    finally:
        conn.close()
    if not _lp_url_is_safe(url):
        raise HTTPException(status_code=400, detail="该地址不允许抓取（仅公网 http/https）")
    try:
        page = _lp_fetch_page(url)
    except Exception as e:
        # 抓失败也缓存一个空结果，避免同一坏链接反复触发外呼
        d = {"title": "", "description": "", "image": ""}
        _lp_store(url, d)
        LOGGER.warning("链接预览抓取失败 %s：%r", url[:200], e)
        raise HTTPException(status_code=502, detail="网页抓取失败，请稍后重试")
    d = _lp_parse_og(page, url)
    _lp_store(url, d)
    return {"ok": True, **d, "cached": False}


@app.post("/api/linkpreview")
async def link_preview(req: LinkPreviewRequest, user: dict = Depends(get_current_user)):
    url = str(req.url or "").strip()
    if len(url) > 2000:
        raise HTTPException(status_code=400, detail="URL 过长")
    if not LP_GATE.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="链接预览任务较多，请稍后重试")
    try:
        return await asyncio.get_running_loop().run_in_executor(LP_EXECUTOR, _link_preview_sync, url)
    finally:
        LP_GATE.release()


def _lp_store(url: str, d: dict):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO link_previews (url, title, description, image, fetched_at) VALUES (?,?,?,?,?)"
            " ON CONFLICT(url) DO UPDATE SET title=excluded.title, description=excluded.description,"
            " image=excluded.image, fetched_at=excluded.fetched_at",
            (url, d.get("title") or "", d.get("description") or "", d.get("image") or "", now_ms()),
        )
        conn.commit()
    except Exception as e:
        _quiet_log(f"链接预览缓存写入失败（不影响本次返回）：{e!r}")
    finally:
        conn.close()


# ---------- 混合语义检索（第四批：FTS + 向量余弦，配置了 embedding 才启用） ----------

EMBED_MIN_SCORE = 0.20   # 低于此相似度不当作命中（防语义垃圾）
_embed_rebuild_state = {
    "running": False, "total": 0, "done": 0, "user_id": "", "at": 0,
    "error": "", "error_at": 0,
}
_EMBED_REBUILD_LOCK = threading.Lock()  # 审计 R5-L10：检查与置位必须同锁，堵双击双发


def _safe_embed_error(exc: Exception) -> str:
    """把语义向量重建失败归类为简短、不泄漏密钥与上游地址的用户提示。"""
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return "向量服务认证失败，请检查 API Key 或模型配置"
        if exc.code == 429:
            return "向量服务触发频率或额度限制，请稍后重试"
        if exc.code == 404:
            return "向量模型或接口地址不可用，请检查配置"
        return f"向量服务返回异常（HTTP {exc.code}），请稍后重试"
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "连接向量服务超时，请稍后重试"
    if "返回数量/形状异常" in str(exc or ""):
        return "向量服务返回格式异常，请确认模型支持 Embeddings"
    if isinstance(exc, (urllib.error.URLError, ConnectionError)):
        return "无法连接向量服务，请检查服务地址或网络"
    return "向量索引重建失败，请检查服务配置后重试"


def _embed_configured() -> bool:
    return bool(str(AI_CFG.get("embedding_api_key") or "").strip()
                and str(AI_CFG.get("embedding_model") or "").strip())


def _embed_upstream(cfg: dict, texts: list) -> list:
    """OpenAI 兼容 /v1/embeddings。返回与输入等长、按 index 排序的向量列表。独立函数便于测试 mock。
    Round54：进模型的文本先过 textguard.strip_hidden_controls（与对话文本同一规则）——
    零宽 / 双向控制符会让同一个词向量化出不同的结果。"""
    req = urllib.request.Request(
        _upstream_url(str(cfg["embedding_base_url"]), "embeddings"),
        data=json.dumps({"model": cfg["embedding_model"],
                         "input": [textguard.strip_hidden_controls(str(t))[:4000] for t in texts]},
                        ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + str(cfg["embedding_api_key"])},
    )
    with _urllib_opener(str(cfg["embedding_base_url"])).open(req, timeout=60) as resp:
        obj = json.loads(resp.read().decode("utf-8", "replace"))
    data = sorted(obj.get("data") or [], key=lambda d: d.get("index", 0))
    vecs = [d.get("embedding") for d in data]
    if len(vecs) != len(texts) or not all(isinstance(v, list) and v for v in vecs):
        raise RuntimeError("embedding 服务返回数量/形状异常")
    return vecs


def _vec_pack(vec: list) -> bytes:
    return struct.pack("<" + "f" * len(vec), *[float(x) for x in vec])


def _vec_unpack(blob: bytes, dim: int) -> tuple:
    return struct.unpack("<" + "f" * dim, blob)


def _cosine(a: tuple, b: tuple) -> float:
    dot = na = nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / ((na ** 0.5) * (nb ** 0.5))


def _embed_store(conn, user_id: str, note_id: str, vec: list, model: str):
    conn.execute("DELETE FROM note_vectors WHERE note_id = ?", (note_id,))
    conn.execute("INSERT INTO note_vectors (note_id, user_id, dim, vec, model, updated_at) VALUES (?,?,?,?,?,?)",
                 (note_id, user_id, len(vec), _vec_pack(vec), model, now_ms()))


def _embed_note_async(user_id: str, note_id: str):
    """保存后异步建向量（新建/大改触发；任何失败要留痕——静默吞掉会让语义索引整体失效而无人知情）。"""
    try:
        if not _embed_configured():
            return
        cfg = ai_cfg()
        conn = get_db()
        try:
            note = conn.execute(
                f"SELECT title, content FROM notes WHERE id = ? AND user_id = ? AND deleted_at IS NULL AND {_ai_visible_sql()}",
                (note_id, user_id)).fetchone()
            if not note or len(str(note["content"] or "")) < 10:
                return
            text = (note["title"] or "") + "\n" + note["content"]
        finally:
            conn.close()
        vec = _embed_upstream(cfg, [text])[0]
        conn = get_db()
        try:
            _embed_store(conn, user_id, note_id, vec, str(cfg["embedding_model"]))
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        # 2026-09-30 审计 B1：这里曾长期 SELECT 只取 content 却读 note["title"]，
        # sqlite3.Row 取不存在的键必抛 IndexError，被 `except: pass` 全量吞掉 →
        # 每条新建/大改的笔记都建不出向量，且不留一行日志。增强可以失败，不可以无痕。
        _boot_log(f"[NOTE-EMBED] note {note_id} 向量构建失败：{e}")


def _semantic_search(conn, user_id: str, q: str, limit: int, exclude_ids: set, for_ai: bool = False) -> list:
    """向量余弦补召回：返回最多 limit-exclude 篇的 note 行（附 _score 供调试）。
    上游/解析任何异常向上抛，由调用方静默降级（FTS 结果仍是完整答案）。
    批4：查询向量也是上游调用（60s 超时）——过并发闸，满则抛错走降级，不占坑硬等。"""
    cfg = ai_cfg()
    if not _AI_SEM.acquire(blocking=False):
        raise RuntimeError("AI 并发已满，跳过语义补召回")
    try:
        qvec = _embed_upstream(cfg, [q])[0]
    finally:
        _AI_SEM.release()
    qdim = len(qvec)
    scored = []
    rows = conn.execute(
        "SELECT nv.note_id, nv.dim, nv.vec, n.* FROM note_vectors nv"
        " JOIN notes n ON n.id = nv.note_id AND n.user_id = ? AND n.deleted_at IS NULL"
        + (f" AND {_ai_visible_sql('n')}" if for_ai else "") +
        " WHERE nv.user_id = ?",
        (user_id, user_id),
    ).fetchall()
    for r in rows:
        if r["note_id"] in exclude_ids or r["dim"] != qdim:
            continue
        score = _cosine(qvec, _vec_unpack(r["vec"], qdim))
        if score >= EMBED_MIN_SCORE:
            scored.append((score, r))
    scored.sort(key=lambda x: -x[0])
    return scored[:max(0, limit)]


@app.get("/api/ai/embeddings/status")
def embeddings_status(user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        total_notes = conn.execute(
            f"SELECT COUNT(*) AS c FROM notes WHERE user_id = ? AND deleted_at IS NULL AND {_ai_visible_sql()}",
            (user["id"],)).fetchone()["c"]
        with_vec = conn.execute(
            "SELECT COUNT(*) AS c FROM note_vectors nv JOIN notes n ON n.id = nv.note_id AND n.deleted_at IS NULL"
            " WHERE nv.user_id = ? AND nv.model = ? AND " + _ai_visible_sql("n"),
            (user["id"], str(AI_CFG.get("embedding_model") or ""))).fetchone()["c"]
        is_mine = (_embed_rebuild_state["user_id"] == user["id"])
        running = bool(_embed_rebuild_state["running"] and is_mine)
        return {
            "ok": True,
            "configured": _embed_configured(),
            "model": str(AI_CFG.get("embedding_model") or ""),
            "totalNotes": total_notes,
            "withVectors": with_vec,
            "rebuildRunning": running,
            "rebuildTotal": int(_embed_rebuild_state["total"]) if is_mine else 0,
            "rebuildDone": int(_embed_rebuild_state["done"]) if is_mine else 0,
            "lastError": str(_embed_rebuild_state["error"]) if is_mine else "",
            "lastErrorAt": int(_embed_rebuild_state["error_at"]) if is_mine else 0,
        }
    finally:
        conn.close()


@app.post("/api/ai/embeddings/rebuild")
def embeddings_rebuild(user: dict = Depends(get_current_user)):
    """后台重建缺失/换模型的向量（单用户单飞行；进度与失败状态看 status）。"""
    if not _embed_configured():
        raise HTTPException(status_code=400, detail="管理员尚未配置 embedding 服务")
    # 审计 R5-L10：旧守卫对「别的用户正在重建」也回「已在进行中」，B 收到的是自己
    # 永不派发的假成功。状态仍是单飞行（不打爆上游），但回报必须如实区分两种情形。
    with _EMBED_REBUILD_LOCK:
        if _embed_rebuild_state["running"]:
            if _embed_rebuild_state["user_id"] != user["id"]:
                raise HTTPException(status_code=409, detail="另一位用户的向量重建正在进行，向量重建为全局单飞行，请稍后再试")
            return {"ok": True, "msg": "重建已在进行中", "total": _embed_rebuild_state["total"], "done": _embed_rebuild_state["done"]}
        # 先在端点内同步置位再起线程：旧代码置位发生在子线程首轮 SELECT 之后，
        # check-then-act 窗口极大，双击会起两个重建线程并行外呼（审计 #23）
        _embed_rebuild_state.update(
            running=True, total=0, done=0, user_id=user["id"], at=now_ms(), error="", error_at=0
        )

    def job():
        try:
            cfg = ai_cfg()
            conn = get_db()
            try:
                rows = conn.execute(
                    "SELECT n.id, n.title, n.content FROM notes n"
                    " LEFT JOIN note_vectors nv ON nv.note_id = n.id AND nv.model = ?"
                    " WHERE n.user_id = ? AND n.deleted_at IS NULL AND " + _ai_visible_sql("n") +
                    "   AND nv.note_id IS NULL AND LENGTH(n.content) >= 10",
                    (str(cfg["embedding_model"]), user["id"]),
                ).fetchall()
            finally:
                conn.close()
            _embed_rebuild_state.update(
                running=True, total=len(rows), done=0, user_id=user["id"], at=now_ms(), error="", error_at=0
            )
            batch = 16
            for i in range(0, len(rows), batch):
                chunk = rows[i:i + batch]
                vecs = _embed_upstream(cfg, [(r["title"] or "") + "\n" + r["content"] for r in chunk])
                conn = get_db()
                try:
                    for r, v in zip(chunk, vecs):
                        _embed_store(conn, user["id"], r["id"], v, str(cfg["embedding_model"]))
                    conn.commit()
                finally:
                    conn.close()
                _embed_rebuild_state["done"] = min(_embed_rebuild_state["done"] + len(chunk), _embed_rebuild_state["total"])
        except Exception as e:
            _quiet_log(f"向量重建失败（下次可重新触发，FTS 不受影响）：{e!r}")
            _embed_rebuild_state["error"] = _safe_embed_error(e)
            _embed_rebuild_state["error_at"] = now_ms()
        finally:
            _embed_rebuild_state["running"] = False

    threading.Thread(target=job, daemon=True).start()
    return {"ok": True, "msg": "重建已开始（后台执行，进度见状态接口）"}


class AiPrefsUpdate(BaseModel):
    autoSummary: Optional[bool] = None   # 保存时 AI 助手总开关（含摘要生成）
    autoTagMode: Optional[str] = None    # suggest（仅建议，不动标签）| apply（自动合并标签）
    # Round51：个人 AI 指令（给 AI 的长期要求）。传 null = 不修改；传空串 = 清空
    customInstructions: Optional[str] = None


AI_CUSTOM_INSTRUCTIONS_MAX = 2000   # 个人 AI 指令的字数上限（每次 AI 调用都会带上，封顶控成本）


def _clean_custom_instructions(raw) -> str:
    """个人 AI 指令的归一（去首尾空白 + 字数校验）。超长抛 400，由接口回给用户。"""
    text = str(raw or "").strip()
    if len(text) > AI_CUSTOM_INSTRUCTIONS_MAX:
        raise HTTPException(status_code=400,
                            detail=f"个人 AI 指令最多 {AI_CUSTOM_INSTRUCTIONS_MAX} 字（现在 {len(text)} 字）")
    return text


def _ai_instructions_for(user_id: str) -> str:
    """读取某用户的个人 AI 指令（没写 = 空串）。每次 AI 调用读一次，单独开只读连接，
    各调用点不必各自传 prefs 行——取法只有这一处。"""
    conn = get_db()
    try:
        row = conn.execute("SELECT custom_instructions FROM ai_prefs WHERE user_id = ?", (user_id,)).fetchone()
    finally:
        conn.close()
    return str(row["custom_instructions"] or "").strip() if row else ""


def _ai_with_instructions(base_system: str, instructions: str,
                          lead: str = "用户对本账号 AI 的长期要求（在不违反上述规则的前提下照办；"
                                      "若与任务要求的输出格式冲突，以输出格式为准）：") -> str:
    """给系统提示词追加个人 AI 指令（Round51）。**这是唯一的追加点**：问答 / 动手 / 改写 /
    摘要 / 周报的系统提示词都要经过这里，别在调用点自己拼。instructions 为空时原样返回
    ——没写指令的用户，发给模型的内容与升级前逐字节相同。"""
    ins = str(instructions or "").strip()
    if not ins:
        return base_system
    return base_system.rstrip() + "\n\n" + lead + "\n" + ins


@app.get("/api/ai/prefs")
def ai_prefs_get(user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM ai_prefs WHERE user_id = ?", (user["id"],)).fetchone()
        return {
            "ok": True,
            "autoSummary": bool(row and row["auto_summary"]),
            "autoTagMode": (row["auto_tag_mode"] if row else "suggest") or "suggest",
            "dailyLimit": _ai_effective_limit(conn, user["id"]),  # 本人生效值（覆盖优先于全局）
            "usedToday": _ai_quota_used(conn, user["id"]),
            "customInstructions": str(row["custom_instructions"] or "").strip() if row else "",
        }
    finally:
        conn.close()


@app.get("/api/ai/usage")
def ai_usage_get(days: int = 14, user: dict = Depends(get_current_user)):
    """本人 AI 调用用量：近 N 天逐日次数 + 本月合计（设置中心迷你柱状）。days 钳 1..60。"""
    days = max(1, min(days, 60))
    conn = get_db()
    try:
        today = datetime.date.today()
        start = today - datetime.timedelta(days=days - 1)
        start_key = start.strftime("%Y-%m-%d")
        rows = conn.execute(
            "SELECT day, count FROM ai_usage WHERE user_id = ? AND day >= ? ORDER BY day",
            (user["id"], start_key)).fetchall()
        by_day = {r["day"]: r["count"] for r in rows}
        series = []
        for i in range(days):
            d = start + datetime.timedelta(days=i)
            key = d.strftime("%Y-%m-%d")
            series.append({"day": key[5:], "count": by_day.get(key, 0)})
        month_prefix = today.strftime("%Y-%m")
        month_total = sum(c for k, c in by_day.items() if k.startswith(month_prefix))
        return {"ok": True, "days": series, "monthTotal": month_total,
                "today": by_day.get(today.strftime("%Y-%m-%d"), 0)}
    finally:
        conn.close()


@app.put("/api/ai/prefs")
def ai_prefs_put(req: AiPrefsUpdate, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        custom = (_clean_custom_instructions(req.customInstructions)
                  if req.customInstructions is not None else None)
        if req.autoSummary is None and req.autoTagMode is None and custom is None:
            pass
        else:
            if req.autoTagMode is not None and req.autoTagMode not in ("suggest", "apply"):
                raise HTTPException(status_code=400, detail="autoTagMode 只能是 suggest 或 apply")
            conn.execute("INSERT INTO ai_prefs (user_id) VALUES (?) ON CONFLICT(user_id) DO NOTHING",
                         (user["id"],))
            if req.autoSummary is not None:
                conn.execute("UPDATE ai_prefs SET auto_summary = ? WHERE user_id = ?",
                             (1 if req.autoSummary else 0, user["id"]))
            if req.autoTagMode is not None:
                conn.execute("UPDATE ai_prefs SET auto_tag_mode = ? WHERE user_id = ?",
                             (req.autoTagMode, user["id"]))
            if custom is not None:
                conn.execute("UPDATE ai_prefs SET custom_instructions = ? WHERE user_id = ?",
                             (custom, user["id"]))
            conn.commit()
        row = conn.execute("SELECT * FROM ai_prefs WHERE user_id = ?", (user["id"],)).fetchone()
        return {"ok": True, "autoSummary": bool(row and row["auto_summary"]),
                "autoTagMode": (row["auto_tag_mode"] if row else "suggest") or "suggest",
                "customInstructions": str(row["custom_instructions"] or "").strip() if row else ""}
    finally:
        conn.close()


# ---------- Round45：每用户个人 AI 服务（自带 Key） ----------
# 管理员配的是全家共享的全局上游；用户也可以自带 OpenAI 兼容上游（Key 存服务器、
# 永不回传浏览器）。生效面 = 对话类（问答/动手/改写/摘要/周报/转写整理/模型列表）；
# 语音转录/图片 OCR/语义检索是共享服务，仍走管理员全局配置。
# 每日额度与「管理员开通 AI」开关照常生效——个人 Key 不绕过治理。

class AiPersonalUpdate(BaseModel):
    mode: Optional[str] = None        # global（跟随管理员）| custom（个人配置）
    baseUrl: Optional[str] = None     # OpenAI 兼容地址（含 /v1 或到版本段均可，_upstream_url 兜底）
    apiKey: Optional[str] = None      # 空串/缺省 = 不修改现有 Key（防误清空）
    model: Optional[str] = None
    protocol: Optional[str] = None    # Round48：openai（默认）| anthropic


@app.get("/api/ai/personal")
def ai_personal_get(user: dict = Depends(get_current_user)):
    """本人个人对话上游配置。Key 永不回传明文：只回掩码与「是否已设」。"""
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM ai_prefs WHERE user_id = ?", (user["id"],)).fetchone()
        mode = str(row["chat_mode"] or "global") if row else "global"
        base = str(row["chat_base_url"] or "") if row else ""
        model = str(row["chat_model"] or "") if row else ""
        key = str(row["chat_api_key"] or "") if row else ""
        protocol = (str(row["chat_protocol"] or "").strip() or "openai") if row else "openai"
        personal = _personal_chat_cfg(conn, user["id"])
        return {
            "ok": True,
            "mode": mode if mode in ("global", "custom") else "global",
            "baseUrl": base,
            "model": model,
            "protocol": protocol if protocol in ("openai", "anthropic") else "openai",
            "keyMasked": _mask_key(key),
            "keySet": bool(key.strip()),
            # ready = 配置完整且合并全局后通过 _chat_ready（Ollama 类免 Key 也算就绪）
            "ready": bool(personal) and _chat_ready({**ai_cfg(), **personal}),
        }
    finally:
        conn.close()


@app.put("/api/ai/personal")
def ai_personal_put(req: AiPersonalUpdate, request: Request, user: dict = Depends(get_current_user)):
    """保存本人个人对话上游。mode=global 只是切回「跟随管理员」，个人字段保留可再切回；
    Key 语义与全局卡一致：留空 = 不修改。"""
    if req.mode is not None and req.mode not in ("global", "custom"):
        raise HTTPException(status_code=400, detail="mode 只能是 global 或 custom")
    if req.protocol is not None and req.protocol not in ("openai", "anthropic"):
        raise HTTPException(status_code=400, detail="protocol 只能是 openai 或 anthropic")
    if req.baseUrl is not None and req.baseUrl.strip():
        b = req.baseUrl.strip()
        # 安全专项自查 #5：地址解析出的 IP 不得落在回环/链路本地/云元数据等网段
        err = _personal_base_url_error(b)
        if err:
            raise HTTPException(status_code=400, detail=err)
    conn = get_db()
    try:
        conn.execute("INSERT INTO ai_prefs (user_id) VALUES (?) ON CONFLICT(user_id) DO NOTHING",
                     (user["id"],))
        if req.mode is not None:
            conn.execute("UPDATE ai_prefs SET chat_mode = ? WHERE user_id = ?", (req.mode, user["id"]))
        if req.baseUrl is not None:
            conn.execute("UPDATE ai_prefs SET chat_base_url = ? WHERE user_id = ?",
                         (req.baseUrl.strip(), user["id"]))
        if req.apiKey is not None and req.apiKey.strip():
            conn.execute("UPDATE ai_prefs SET chat_api_key = ? WHERE user_id = ?",
                         (req.apiKey.strip(), user["id"]))
        if req.model is not None:
            conn.execute("UPDATE ai_prefs SET chat_model = ? WHERE user_id = ?",
                         (req.model.strip(), user["id"]))
        if req.protocol is not None:
            conn.execute("UPDATE ai_prefs SET chat_protocol = ? WHERE user_id = ?",
                         (req.protocol, user["id"]))
        audit(conn, user, "user.ai_personal", "user", user["id"],
              f"mode={req.mode or '-'} baseUrl={'set' if req.baseUrl is not None else '-'} "
              f"key={'set' if (req.apiKey or '').strip() else '-'} model={'set' if req.model is not None else '-'} "
              f"protocol={req.protocol or '-'}",
              client_ip(request))
        conn.commit()
        row = conn.execute("SELECT * FROM ai_prefs WHERE user_id = ?", (user["id"],)).fetchone()
        key = str(row["chat_api_key"] or "")
        return {"ok": True,
                "mode": str(row["chat_mode"] or "global"),
                "baseUrl": str(row["chat_base_url"] or ""),
                "model": str(row["chat_model"] or ""),
                "protocol": (str(row["chat_protocol"] or "").strip() or "openai"),
                "keyMasked": _mask_key(key),
                "keySet": bool(key.strip())}
    finally:
        conn.close()


def _ai_call_assist_model(cfg: dict, title: str, content: str, known_tags: list | None = None,
                          user_id: str = ""):
    """assist 的一次性（非流式）调用 + JSON 解析；返回 (summary, tags)。供手动按钮与保存后自动助手共用。
    known_tags（Round51）：用户已有标签。提示模型优先从中选用；模型给的建议若与某个已有标签
    只是大小写或前导 # 不同，按已有标签的写法归一，不再新造同义标签。"""
    known = []
    for t in known_tags or []:
        t = str(t or "").strip().lstrip("#")
        if t and t not in known:
            known.append(t)
    system = ("你是笔记助手。阅读用户笔记，只输出一个 JSON 对象："
              "{\"summary\":\"不超过100字的中文摘要\",\"tags\":[\"最多3个建议标签\"]}。"
              "标签要简短（可用 / 分层），不要输出任何其他文字。")
    user = "标题：" + (title or "") + "\n\n" + str(content or "")[:4000]
    if known:
        system += "建议标签优先从「用户已有标签」里选贴切的，原样照抄；确实没有合适的再新建。"
        user += "\n\n用户已有标签：" + "、".join(known)
    # Round51：个人 AI 指令——这里只当「摘要风格」的参考，措辞里钉死不得改变 JSON 输出格式
    system = _ai_with_instructions(system, _ai_instructions_for(user_id),
                                   lead="用户对摘要风格的长期要求（只影响摘要的写法；"
                                        "标签仍按上面的规则给，输出仍必须是一个 JSON 对象）：")
    payload = {
        "model": cfg["model"],
        "stream": False,
        "temperature": 0.3,
        "max_tokens": 500,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }
    with _ai_stream_upstream(cfg, payload) as resp:
        obj = json.loads(resp.read().decode("utf-8", "replace"))
    text = obj["choices"][0]["message"]["content"]
    summary, tags = "", []
    try:
        m = re.search(r"\{.*\}", text, re.S)
        parsed = json.loads(m.group(0) if m else text)
        summary = str(parsed.get("summary") or "").strip()
        tags = [str(t).strip().lstrip("#") for t in (parsed.get("tags") or []) if str(t).strip()][:3]
    except Exception:
        summary = text.strip()  # 模型没按 JSON 输出：退化为把原文当摘要
    if known:
        spelled = {t.lower(): t for t in known}
        tags = [spelled.get(t.lower(), t) for t in tags]
    return summary, tags


def _auto_assist_async(user_id: str, note_id: str):
    """保存后自动 AI 助手（阶段2，Karakeep 模式）——后台线程，绝不阻塞保存。

    触发条件在调用方（sync 的新建/大改）；这里再全面设防：偏好未开/无 Key/正文太短/
    超日限额 → 直接放弃。写回只动元数据列（ai_summary / apply 模式下的 tags），
    写回摘要不动编辑时间，自动采纳标签则必须推进版本。两者都不进版本快照、不发 Webhook。
    任何失败静默（主流程早已返回，这里只剩尽力而为）。"""
    receipt = _AiCharge(user_id)
    slot = False
    try:
        cfg = _chat_cfg_for(user_id)
        if not _chat_ready(cfg):
            return
        conn = get_db()
        try:
            prefs = conn.execute("SELECT * FROM ai_prefs WHERE user_id = ?", (user_id,)).fetchone()
            auto_summary = bool(prefs and prefs["auto_summary"])
            tag_mode = (prefs["auto_tag_mode"] if prefs else "suggest") or "suggest"
            if not auto_summary:
                return  # 总开关关闭：标签模式依附于总开关
            note = conn.execute(
                f"SELECT * FROM notes WHERE id = ? AND user_id = ? AND deleted_at IS NULL AND {_ai_visible_sql()}",
                (note_id, user_id),
            ).fetchone()
            if not note:
                return  # 不存在/已删/「不参与 AI」（Round51）：后台静默放弃
            content = str(note["content"] or "")
            if len(content) < 100:
                return  # 太短不值得调模型
            known = _known_tags_for_assist(conn, user_id)  # Round51：建议优先落在已有标签上
        finally:
            conn.close()

        # 后台增强与交互式 AI 共用并发上限；繁忙时直接跳过，不扣额度。
        if not _AI_SEM.acquire(blocking=False):
            return
        slot = True
        conn = get_db()
        try:
            urow = conn.execute("SELECT role, ai_enabled FROM users WHERE id = ?", (user_id,)).fetchone()
            if urow and urow["role"] != "admin" and not (urow["ai_enabled"] if "ai_enabled" in urow.keys() else 1):
                return  # Round36：未开通用户的后台增强静默放弃
            if not _ai_try_count_usage_quiet(conn, user_id, receipt=receipt):
                return  # 今日额度已满：后台静默放弃
        finally:
            conn.close()

        summary, tags = _ai_call_assist_model(cfg, note["title"], content, known, user_id)

        conn = get_db()
        try:
            _begin_write(conn)
            fresh = conn.execute("SELECT * FROM notes WHERE id = ? AND user_id = ?",
                                 (note_id, user_id)).fetchone()
            if not fresh or _is_ai_excluded(fresh, conn) or note_guard.state(fresh) != note_guard.state(note):
                receipt.refund(conn)
                return  # 调模型期间笔记已变更，不能用旧结果覆盖新编辑
            sets, args = [], []
            if summary:
                sets.append("ai_summary = ?")
                args.append(summary)
            if tag_mode == "apply" and tags:
                merged = _tags_of(fresh["tags"])
                added = [t for t in tags if t not in merged]
                if added:
                    sets.extend(("tags = ?", "updated_at = ?"))
                    args.extend((json.dumps(merged + added, ensure_ascii=False), next_note_timestamp(fresh)))
            if sets:
                args.append(note_id)
                conn.execute(f"UPDATE notes SET {', '.join(sets)} WHERE id = ? AND user_id = ?", [*args, user_id])
                conn.commit()
                receipt.day = None  # 有结果成功写回，保留用量
                _touch()
        finally:
            conn.close()
        if receipt:  # 上游成功但没有任何可交付结果
            receipt.refund()
    except Exception as e:
        # 审计 R5 L10：失败可放弃，但必须留痕（对齐 B1「增强可以失败不可以无痕」）
        _quiet_log(f"后台 AI 任务失败（保存后 AI 助手）user={user_id}：{e!r}")
        if receipt:
            receipt.refund()
    finally:
        if slot:
            _AI_SEM.release()


@app.get("/api/ai/config")
def ai_config_get(user: dict = Depends(get_current_user)):
    cfg = ai_cfg()
    key = str(cfg.get("api_key") or "").strip()
    # 审计 R5-F6：服务商选型/端点/Key 片段属于部署方信息，此前全体登录用户可读
    # （前端只是不显示，接口本身没有闸）。非管理员只回「配没配」与当前对话模型名
    # ——对话模型名是界面上要展示的（状态行/模型选择器），保留；其余字段收掉。
    admin = user.get("role") == "admin"
    # Round45：configured / model 按本人生效面计——个人配置就绪即算已配置，
    # 生效模型也随个人上游走（问答/动手等消费点都经 _chat_cfg_for 同一收口）。
    conn = get_db()
    try:
        personal = _personal_chat_cfg(conn, user["id"])
    finally:
        conn.close()
    personal_ready = bool(personal) and _chat_ready({**cfg, **personal})
    return {
        "ok": True,
        # Round44：configured 收口到 _chat_ready——本地免 Key 上游（Ollama 等）也算已配置，
        # 否则前端会把这些用户挡在「AI 未开启」空态外
        "configured": _chat_ready(cfg) or personal_ready,
        # Round45：生效来源与生效模型（个人优先）
        "source": "personal" if personal_ready else "global",
        "model": (personal["model"] if personal_ready else cfg["model"]),
        # Round44-2：管理员是否单独配置过默认模型——没配时前端展示「默认模型」
        # 而不是把内置兜底字面量（deepseek-chat）当真实配置亮出来误导人
        "modelIsDefault": "model" not in AI_CFG,
        # Round51：管理员卡「默认模型」输入框的回填值——全员共用的那个（没单独配过 = 空串）。
        # 不能拿上面的 model 回填：那是本人生效模型，管理员自己配了个人服务时就是个人模型名，
        # 原样提交回去会把个人模型名写进共享配置（2026-11-29 走查发现的既有缺陷）。只回给管理员。
        "defaultModel": (str(AI_CFG.get("model") or "") if admin else ""),
        "reasonerModel": cfg["reasoner_model"] if admin else "",
        "baseUrl": cfg["base_url"] if admin else "",
        "protocol": (str(cfg.get("protocol") or "openai") if admin else ""),
        "apiKeyMasked": _mask_key(key) if admin else "",
        "canEdit": admin,
        "dailyLimit": ai_daily_limit(),
        "maxTokens": int(cfg.get("max_tokens", 8192)),
        "audioConfigured": bool(str(cfg.get("audio_api_key") or "").strip()
                                and str(cfg.get("audio_model") or "").strip()),
        "audioModel": str(cfg.get("audio_model") or ""),
        "visionConfigured": bool(str(cfg.get("vision_api_key") or "").strip()
                                 and str(cfg.get("vision_model") or "").strip()),
        "visionModel": str(cfg.get("vision_model") or ""),
        "embeddingConfigured": _embed_configured(),
        "embeddingModel": str(cfg.get("embedding_model") or ""),
        "weeklyReportEnabled": bool(cfg.get("weekly_report_enabled")),
        "weeklyReportDay": int(cfg.get("weekly_report_day", 0)),
        "weeklyReportHour": int(cfg.get("weekly_report_hour", 8)),
        # Round50：个人 AI 服务限制（设置中心管理员卡）；只对管理员回真实值
        "personalAllowPrivate": bool(CFG.get("ai_personal_allow_private")) if admin else False,
    }


@app.put("/api/ai/config")
def ai_config_put(req: AiConfigUpdate, user: dict = Depends(get_current_user)):
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可配置 AI 服务")
    # 先校验后改：AI_CFG 原地更新，校验失败时绝不能已改了前面的字段
    if req.protocol is not None and req.protocol not in ("openai", "anthropic"):
        raise HTTPException(status_code=400, detail="protocol 只能是 openai 或 anthropic")
    # AI_CFG 原地改 + _write_ai_yaml_block 读改写 config.yaml 都不是原子操作，
    # 双 admin 并发保存会交错丢字段（审计 R4）——整段互斥。
    with AI_CFG_LOCK:
        update = {}
        if req.baseUrl is not None and req.baseUrl.strip():
            AI_CFG["base_url"] = req.baseUrl.strip()
            update["base_url"] = AI_CFG["base_url"]
        if req.apiKey is not None and req.apiKey.strip():
            AI_CFG["api_key"] = req.apiKey.strip()
            update["api_key"] = AI_CFG["api_key"]
        if req.model is not None and req.model.strip():
            AI_CFG["model"] = req.model.strip()
            update["model"] = AI_CFG["model"]
        if req.reasonerModel is not None and req.reasonerModel.strip():
            AI_CFG["reasoner_model"] = req.reasonerModel.strip()
            update["reasoner_model"] = AI_CFG["reasoner_model"]
        if req.temperature is not None:
            AI_CFG["temperature"] = max(0.0, min(float(req.temperature), 2.0))
            update["temperature"] = AI_CFG["temperature"]
        if req.maxTokens is not None:
            AI_CFG["max_tokens"] = max(256, min(int(req.maxTokens), 8192))
            update["max_tokens"] = AI_CFG["max_tokens"]
        if req.dailyLimit is not None:
            AI_CFG["daily_limit_per_user"] = max(0, min(int(req.dailyLimit), 100000))
            update["daily_limit_per_user"] = AI_CFG["daily_limit_per_user"]
        if req.protocol is not None:
            AI_CFG["protocol"] = req.protocol
            update["protocol"] = AI_CFG["protocol"]
        if req.audioBaseUrl is not None and req.audioBaseUrl.strip():
            AI_CFG["audio_base_url"] = req.audioBaseUrl.strip().rstrip("/")
            update["audio_base_url"] = AI_CFG["audio_base_url"]
        if req.audioApiKey is not None and req.audioApiKey.strip():
            AI_CFG["audio_api_key"] = req.audioApiKey.strip()
            update["audio_api_key"] = AI_CFG["audio_api_key"]
        if req.audioModel is not None and req.audioModel.strip():
            AI_CFG["audio_model"] = req.audioModel.strip()
            update["audio_model"] = AI_CFG["audio_model"]
        if req.visionBaseUrl is not None and req.visionBaseUrl.strip():
            AI_CFG["vision_base_url"] = req.visionBaseUrl.strip().rstrip("/")
            update["vision_base_url"] = AI_CFG["vision_base_url"]
        if req.visionApiKey is not None and req.visionApiKey.strip():
            AI_CFG["vision_api_key"] = req.visionApiKey.strip()
            update["vision_api_key"] = AI_CFG["vision_api_key"]
        if req.visionModel is not None and req.visionModel.strip():
            AI_CFG["vision_model"] = req.visionModel.strip()
            update["vision_model"] = AI_CFG["vision_model"]
        if req.embeddingBaseUrl is not None and req.embeddingBaseUrl.strip():
            AI_CFG["embedding_base_url"] = req.embeddingBaseUrl.strip().rstrip("/")
            update["embedding_base_url"] = AI_CFG["embedding_base_url"]
        if req.embeddingApiKey is not None and req.embeddingApiKey.strip():
            AI_CFG["embedding_api_key"] = req.embeddingApiKey.strip()
            update["embedding_api_key"] = AI_CFG["embedding_api_key"]
        if req.embeddingModel is not None and req.embeddingModel.strip():
            AI_CFG["embedding_model"] = req.embeddingModel.strip()
            update["embedding_model"] = AI_CFG["embedding_model"]
        if req.weeklyReportEnabled is not None:
            AI_CFG["weekly_report_enabled"] = bool(req.weeklyReportEnabled)
            update["weekly_report_enabled"] = 1 if req.weeklyReportEnabled else 0
        if req.weeklyReportDay is not None:
            AI_CFG["weekly_report_day"] = max(0, min(int(req.weeklyReportDay), 6))
            update["weekly_report_day"] = AI_CFG["weekly_report_day"]
        if req.weeklyReportHour is not None:
            AI_CFG["weekly_report_hour"] = max(0, min(int(req.weeklyReportHour), 23))
            update["weekly_report_hour"] = AI_CFG["weekly_report_hour"]
        if req.personalAllowPrivate is not None:
            allow = bool(req.personalAllowPrivate)
            if allow != bool(CFG.get("ai_personal_allow_private")):
                # 顶层键，不进 ai: 块（update 只喂 _write_ai_yaml_block）。先落盘再改内存：
                # 写盘失败时两边都保持原值，不留「这次生效、重启后悄悄变回去」的状态。
                # 值没变不写盘、不留审计。
                try:
                    _write_top_level_scalar("ai_personal_allow_private", "true" if allow else "false")
                except OSError as e:
                    # 只读挂载 / 磁盘满：内存与文件都还是原值，如实告诉管理员这次没生效
                    _quiet_log(f"写入 ai_personal_allow_private 失败：{e!r}")
                    raise HTTPException(status_code=500,
                                        detail="这项设置没能写入配置文件，本次没有生效（请检查 config.yaml 是否可写）")
                CFG["ai_personal_allow_private"] = allow
                _audit_update_action(user, "ai.personal_allow_private",
                                     "个人 AI 服务本机地址：" + ("已允许" if allow else "已禁止"))
        if update:
            # P0 修复（Round44-2）：_write_ai_yaml_block 是「整块替换」语义——旧实现把
            # 只有本次提交字段的 update 传进去，未提交字段（含 api_key）会被从文件里
            # 整体抹掉：每次部分保存都在磁盘上丢配置，重启后 AI 静默失效（用户实测踩坑：
            # 保存 OCR 猜测配置后 api_key 消失）。改为写 AI_CFG 全量快照，部分保存安全。
            _write_ai_yaml_block(dict(AI_CFG))  # 持久化全量；AI_CFG 已即时生效，无需重启
        return {"ok": True, "apiKeyMasked": _mask_key(str(AI_CFG.get("api_key") or "")),
                "dailyLimit": ai_daily_limit()}


class AiChatRequest(BaseModel):
    messages: list = []       # [{role: user|assistant, content}]（含本轮提问；服务端截到最近 10 轮）
    question: str = ""        # 兼容字段：本轮提问也可单独传
    modelKind: str = "chat"   # chat | reasoner
    model: str = ""           # Round44：模型临时切换（空=用配置默认；选项来自 /api/ai/models）
    topK: int = 4             # 检索篇数（1-6）
    conversationId: str = ""  # 阶段三：服务端会话持久化；空则自动新建会话
    noteId: str = ""          # Round31 W2：当前笔记上下文（归属校验后置顶为检索首位并强制进来源卡）


# 安全专项自查（低危）：问答输入长度上限。问答是「基于笔记检索的回答」，8000 字的问题已远超
# 正常用法（动手模式的指令上限是 2000）；历史消息单条 16000 字（模型默认输出上限 8192 token
# 的回答也落在这个量级内），超出静默截断。
AI_QUESTION_MAX_CHARS = 8000
AI_HISTORY_MSG_MAX_CHARS = 16000


# ==================== 批4：AI 上游调用隔离（专用有界线程池 + 并发背压） ====================
# 根因：/api/ai/chat 的流式生成器是同步 urllib，StreamingResponse 会在 anyio 默认
# 线程池（~40）里迭代——一条慢回答占一条线程最长 120s，30-40 路并发 AI 就饿死全站
# 普通请求。修法不引 httpx 重写：把一切长耗时上游调用挪进专用 AI_EXECUTOR，
# 并用信号量做**非阻塞**并发闸——满了立即 429（失败可见），排队等待是不可接受的静默降级。
# 配额计数在拿到槽位之后才做：「忙」不应消耗当日额度（与审计 #22 同一原则）。
AI_MAX_CONCURRENT = max(1, int(CFG.get("ai_max_concurrent", 8) or 8))
AI_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=AI_MAX_CONCURRENT, thread_name_prefix="ai-net")
_AI_SEM = threading.Semaphore(AI_MAX_CONCURRENT)


def _ai_slot():
    """占一个 AI 并发槽（非阻塞）；满 → 429 快速失败。调用方负责在流结束/异常路径 release。"""
    if not _AI_SEM.acquire(blocking=False):
        raise HTTPException(status_code=429,
                            detail=f"AI 服务繁忙（并发上限 {AI_MAX_CONCURRENT}），请稍后再试")


async def _ai_stream_bridge(sync_gen, release):
    """把阻塞式 SSE 生成器接到事件循环：每次 next() 投递进 AI_EXECUTOR 执行，
    anyio 请求线程池全程零占用。槽位释放走 release（幂等回调）：本生成器的 finally
    与 StreamingResponse 的 BackgroundTask 双保险——客户端在首块前断开时生成器
    从未启动、finally 不执行，只靠 BackgroundTask 归还。"""
    loop = asyncio.get_running_loop()
    _END = object()

    def _pull():
        try:
            return next(sync_gen)
        except StopIteration:
            return _END

    try:
        while True:
            item = await loop.run_in_executor(AI_EXECUTOR, _pull)
            if item is _END:
                break
            yield item
    finally:
        sync_gen.close()
        release()


def _ai_stream_upstream(cfg: dict, payload: dict):
    """urllib 直连上游（标准库即可，不为此引入 httpx）；返回可流式读的响应对象。
    Round48：protocol="anthropic" 时走 Claude 协议（/v1/messages）——请求转 payload、
    响应由 _AnthropicUpstreamAdapter 翻译回 OpenAI 形状，全部消费方（chat SSE/
    assist/agent/周报/转写整理）零改动。语音/OCR/嵌入是独立上游卡，不适用本开关。
    全部对话类上游调用都从这里出网——个人配置先过地址闸（安全专项自查 #5），
    不通过抛 ValueError，由调用方按上游失败处理。
    Round54：出网前过 textguard.guard_payload——隐藏控制字符的剥离与「资料不是指令」固定约定
    都收口在这一处（幂等；不改调用方的 payload，返回给上游的是加固后的副本）。"""
    _assert_personal_upstream(cfg)
    payload = textguard.guard_payload(payload)
    if str(cfg.get("protocol") or "openai") == "anthropic":
        url = _upstream_url(str(cfg["base_url"]), "messages")
        headers = {"Content-Type": "application/json"}
        if str(cfg.get("api_key") or "").strip():
            headers["x-api-key"] = str(cfg["api_key"])
            headers["Authorization"] = "Bearer " + str(cfg["api_key"])  # 兼容接受 Bearer 的转销网关
        headers["anthropic-version"] = "2023-06-01"
        request = urllib.request.Request(url, data=json.dumps(_anthropic_payload(cfg, payload)).encode("utf-8"),
                                         headers=headers, method="POST")
        return _AnthropicUpstreamAdapter(_urllib_opener(url).open(request, timeout=120))
    request = urllib.request.Request(
        str(cfg["base_url"]).rstrip("/") + str(cfg["chat_path"]),
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 **({"Authorization": "Bearer " + str(cfg.get("api_key") or "")} if str(cfg.get("api_key") or "").strip() else {})},
        method="POST",
    )
    return _urllib_opener(str(cfg["base_url"])).open(request, timeout=120)


# ---------- Round48：Anthropic（Claude）协议适配 ----------
# GLM Coding Plan 等订阅 Key 只在 anthropic 路由有效；Claude 官方 API 同协议。
# 边界：只翻译文本对话面（system 提取/messages/max_tokens/SSE 文本块）；
# 工具调用走提示词 JSON（agent 协议本身不带 function-calling），无需映射。

_ANTHROPIC_VERSION = "2023-06-01"


def _anthropic_payload(cfg: dict, payload: dict) -> dict:
    """OpenAI chat/completions 请求 → Anthropic messages 请求（纯函数）。
    system 消息提取为顶层 system；只留 user/assistant；max_tokens 必填取原值兜底。"""
    system_lines = []
    messages = []
    for m in (payload.get("messages") or []):
        role = str((m or {}).get("role") or "")
        content = str((m or {}).get("content") or "")
        if not content:
            continue
        if role == "system":
            system_lines.append(content)
        elif role in ("user", "assistant"):
            messages.append({"role": role, "content": content})
    out = {
        "model": str(payload.get("model") or cfg.get("model") or ""),
        "messages": messages,
        "max_tokens": int(payload.get("max_tokens") or cfg.get("max_tokens") or 4096),
    }
    if system_lines:
        out["system"] = "\n\n".join(system_lines)
    if payload.get("stream"):
        out["stream"] = True
    if "temperature" in payload:
        out["temperature"] = payload["temperature"]
    return out


def _anthropic_response_to_openai(raw: bytes) -> bytes:
    """Anthropic 非流式响应 JSON → OpenAI 形状字节（供 resp.read() 消费方无感）。"""
    try:
        obj = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return raw  # 非 JSON（网关错误页等）：原样交出去，让调用方走既有报错路径
    if "choices" in obj:  # 已是 OpenAI 形状（转销网关原样返回）：透传
        return raw
    text = "".join(str(b.get("text") or "") for b in (obj.get("content") or [])
                   if isinstance(b, dict) and b.get("type") == "text")
    usage = obj.get("usage") or {}
    out = {
        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": obj.get("stop_reason")}],
        "usage": {"prompt_tokens": usage.get("input_tokens"), "completion_tokens": usage.get("output_tokens")},
    }
    if obj.get("type") == "error" or obj.get("error"):
        out["error"] = obj.get("error") or obj
    return json.dumps(out, ensure_ascii=False).encode("utf-8")


class _AnthropicUpstreamAdapter:
    """把 anthropic 响应翻译成 OpenAI 形状的只读视图：
    · 迭代（流式消费）→ 逐块吐 OpenAI SSE 行字节（content_block_delta→delta.content，message_stop→[DONE]）
    · read()（非流式消费，如 assist/agent/周报）→ 转换后的 JSON 字节
    · 上下文管理器透传（with 语义与底层连接生命周期一致）"""

    def __init__(self, resp):
        self._resp = resp

    def __enter__(self):
        self._resp.__enter__()
        return self

    def __exit__(self, *a):
        return self._resp.__exit__(*a)

    def read(self) -> bytes:
        return _anthropic_response_to_openai(self._resp.read())

    def __iter__(self):
        done = False
        for raw in self._resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            try:
                evt = json.loads(line[5:].strip())
            except Exception:
                continue
            etype = str(evt.get("type") or "")
            if etype == "content_block_delta":
                delta = (evt.get("delta") or {})
                if delta.get("type") == "text_delta" and delta.get("text"):
                    yield ("data: " + json.dumps({"choices": [{"delta": {"content": delta["text"]}}]},
                                                 ensure_ascii=False) + "\n\n").encode("utf-8")
            elif etype == "message_delta":
                # 收尾块带 usage/stop_reason：消费方只认文本，占位空块保持事件序
                yield b'data: {"choices":[{"delta":{}}]}\n\n'
            elif etype == "message_stop":
                done = True
                yield b"data: [DONE]\n\n"
                break
            elif etype == "error":
                err = evt.get("error") or {}
                raise RuntimeError(f"anthropic 上游错误：{err.get('type')}: {err.get('message')}")
        if not done:  # 断流无 message_stop：也发 DONE 让流自然收尾
            yield b"data: [DONE]\n\n"


def _ai_sse_events(cfg: dict, payload: dict, sources: list, conv_id: str = "", user_id: str = "", receipt=None):
    """阻塞式生成器：逐行读上游 SSE，转成简记内部事件流（sources → delta* → done/error）。
    同步生成器由 StreamingResponse 在线程池里迭代，不会堵事件循环。
    阶段三：流结束后把 assistant 回答（含参考笔记 id）落库到会话。"""
    parts = []
    finished = False
    refunded = False

    def refund():
        nonlocal refunded
        if refunded:
            return
        refunded = True
        if receipt is None:
            _ai_refund_usage_quiet(user_id)
        else:
            receipt.refund()

    def persist_answer():
        """把已生成的回答（可能是断流前的半截）写回会话。"""
        if not (conv_id and user_id and "".join(parts).strip()):
            return
        try:
            c2 = get_db()
            try:
                c2.execute(
                    "INSERT INTO messages (conversation_id, user_id, role, content, sources, created_at) VALUES (?,?,?,?,?,?)",
                    (conv_id, user_id, "assistant", "".join(parts),
                     json.dumps([s["id"] for s in sources]), now_ms()),
                )
                c2.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now_ms(), conv_id))
                c2.commit()
            finally:
                c2.close()
        except Exception as e:
            _quiet_log(f"会话落库失败（本次回答已送达，下次提问再补）conv={conv_id}：{e!r}")

    try:
        yield "data: " + json.dumps({"type": "sources", "notes": sources}, ensure_ascii=False) + "\n\n"
        with _ai_stream_upstream(cfg, payload) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except Exception:
                    continue
                choices = obj.get("choices") or []
                delta = ((choices[0].get("delta") or {}) if choices else {}).get("content")
                if delta:
                    parts.append(delta)
                    yield "data: " + json.dumps({"type": "delta", "text": delta}, ensure_ascii=False) + "\n\n"
        finished = True
        persist_answer()
        yield "data: " + json.dumps({"type": "done"}) + "\n\n"
    except Exception as e:
        # 上游失败：本次已扣的配额回滚（审计 #22——失败不应消耗当日额度）
        refund()
        LOGGER.warning("AI 聊天流上游失败：%r", e)
        # 失败必须可见：错误作为事件下发，前端在聊天流里展示（禁静默失败）
        yield "data: " + json.dumps({"type": "error", "message": "生成失败：上游服务异常，请稍后重试"}, ensure_ascii=False) + "\n\n"
    finally:
        # 2026-09-30 审计 B13：客户端中途断开走的是 GeneratorExit，它继承自 BaseException，
        # 上面的 `except Exception` 永远接不到 → 额度照扣、已经看到半截的回答还整条丢掉，
        # 会话里只剩一条没人应答的提问。断开也按「没拿到完整回答」处理：退额度 +
        # 把已生成的部分落库（不 yield，GeneratorExit 之后再生成会报错）。
        if not finished:
            refund()
            persist_answer()


@app.post("/api/ai/chat")
def ai_chat(req: AiChatRequest, user: dict = Depends(get_current_user)):
    if not _ai_user_allowed(user):
        raise HTTPException(status_code=403, detail="管理员未为你开通 AI")
    cfg = _chat_cfg_for(user["id"])
    if not _chat_ready(cfg):
        raise HTTPException(status_code=400,
                            detail="尚未配置 AI 服务：可在「设置 → AI 与智能服务 → 个人 AI 服务」填入自己的接口地址与 Key；或联系管理员配置共享服务")
    msgs = []
    for m in (req.messages or [])[-24:]:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        # 安全专项自查（低危）：历史消息按条截断——此前无上限，一条 30MB 的历史消息会原样
        # 进对话表并回传给模型（已登录用户也能借此把库和上游请求撑大）
        content = str(m.get("content") or "").strip()[:AI_HISTORY_MSG_MAX_CHARS]
        if role in ("user", "assistant") and content:
            msgs.append({"role": role, "content": content})
    question = req.question.strip() or (msgs[-1]["content"] if msgs and msgs[-1]["role"] == "user" else "")
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")
    if len(question) > AI_QUESTION_MAX_CHARS:
        raise HTTPException(status_code=400,
                            detail=f"问题太长（最多 {AI_QUESTION_MAX_CHARS} 字），请精简后重试")
    # 批4：先占 AI 并发槽（满则 429，且「忙」不消耗当日额度）；真流式响应把槽位交给
    # _ai_stream_bridge 释放，其余（无命中 canned / 任何异常）由下面 finally 归还。
    _ai_slot()
    handed_off = False
    try:
        receipt = _AiCharge(user["id"])
        _ai_count_usage_for_user(user["id"], receipt)
        history = msgs[:-1][-AI_HISTORY_TURNS * 2:]

        # 阶段三：会话归属 —— 带 id 且属于本人则沿用，否则自动新建（标题取问题前 20 字）
        # 并把本轮提问先落库（回答由流式生成器收尾时落库）
        conn = get_db()
        try:
            conv = None
            if req.conversationId:
                conv = conn.execute(
                    "SELECT id FROM conversations WHERE id = ? AND user_id = ?",
                    (req.conversationId, user["id"]),
                ).fetchone()
            if conv:
                conv_id = conv["id"]
            else:
                conv_id = uuid.uuid4().hex
                conn.execute(
                    "INSERT INTO conversations (id, user_id, title, created_at, updated_at) VALUES (?,?,?,?,?)",
                    (conv_id, user["id"], question[:20], now_ms(), now_ms()),
                )
            conn.execute(
                "INSERT INTO messages (conversation_id, user_id, role, content, sources, created_at) VALUES (?,?,?,?,?,?)",
                (conv_id, user["id"], "user", question, "[]", now_ms()),
            )
            conn.commit()
            hits = _search_notes_db(conn, user["id"], question,
                                    limit=max(1, min(int(req.topK or 4), 6)), for_ai=True)
            # Round31 W2：当前笔记上下文——归属校验后置顶为检索首位（全文进 prompt、
            # 来源卡第一位），未配置/已删除时静默忽略（等同关闭 chip 的行为）
            # Round51：设了「不参与 AI」的笔记同样静默忽略（前端已隐藏 chip，这里是服务端的硬保证）
            if req.noteId:
                note = conn.execute(
                    f"SELECT * FROM notes WHERE id = ? AND user_id = ? AND deleted_at IS NULL AND {_ai_visible_sql()}",
                    (req.noteId, user["id"]),
                ).fetchone()
                if note:
                    hit = _search_hit(note, question)
                    hits = [h for h in hits if h["id"] != hit["id"]]
                    hits.insert(0, hit)
        finally:
            conn.close()

        if not hits:
            # 与旧版行为一致：检索不到相关笔记就不调模型，直接如实回复（省 token 也防编造）
            def no_hit_gen():
                text = "没有找到与问题相关的笔记。可以换个问法，或先写一些相关内容的笔记。"
                yield "data: " + json.dumps({"type": "delta", "text": text}, ensure_ascii=False) + "\n\n"
                yield "data: " + json.dumps({"type": "done"}) + "\n\n"
            return StreamingResponse(no_hit_gen(), media_type="text/event-stream",
                                     headers={**_SSE_HEADERS, "X-Conversation-Id": conv_id})

        context_text = "\n\n---\n\n".join(
            "【笔记" + str(i + 1) + "：" + h["title"] + "】\n" + str(h.get("content") or "")[:1800]
            for i, h in enumerate(hits)
        )
        sources = [{"id": h["id"], "title": h["title"], "notebookId": h["notebookId"]} for h in hits]
        payload = {
            "model": re.sub(r"\s+", "", str(req.model or ""))[:120]
                     or (cfg["reasoner_model"] if req.modelKind == "reasoner" else cfg["model"]),
            "stream": True,
            "temperature": cfg["temperature"],
            "max_tokens": cfg["max_tokens"],
            "messages": [
                {"role": "system", "content": _ai_with_instructions(AI_SYSTEM_PROMPT, _ai_instructions_for(user["id"]))},
                *[{"role": m["role"], "content": m["content"]} for m in history],
                {"role": "user",
                 "content": "从用户笔记中检索到的相关笔记：\n\n" + context_text + "\n\n用户问题：" + question},
            ],
        }
        handed_off = True  # 槽位生命周期移交：bridge finally + BackgroundTask 双保险归还
        _rel = {"v": False}

        def _release_slot():
            if not _rel["v"]:
                _rel["v"] = True
                _AI_SEM.release()

        return StreamingResponse(
            _ai_stream_bridge(_ai_sse_events(cfg, payload, sources, conv_id, user["id"], receipt),
                              _release_slot),
            media_type="text/event-stream",
            headers={**_SSE_HEADERS, "X-Conversation-Id": conv_id},
            background=BackgroundTask(_release_slot),
        )
    finally:
        if not handed_off:
            _AI_SEM.release()


# ==================== 阶段二：双向链接 / 图谱 / 每日回顾 / 分享（2026-09-11） ====================

def _wiki_title_boundary(target: str, first: int, titles: set, by_len: list) -> int:
    """对齐前端 wikiTitleBoundary（frontend/wikilinks.js）：标题本身可以含井号（如「C#」）。
    先认完整标题；再取「已知标题 + # + 非空后缀」的最长前缀；都没命中回落首个 #。
    返回标题截断点，-1 表示整串都是标题（含 [[C#]] 这种末尾井号）。"""
    if target in titles:
        return -1
    boundary = first
    for title in by_len:  # 长度降序；一旦短于等于当前 boundary，后面只会更短，可停
        if len(title) <= boundary:
            break
        if not target.startswith(title):
            continue
        suffix = target[len(title):].lstrip()
        if suffix.startswith("#") and len(suffix) > 1:
            boundary = len(target) - len(suffix)
    return boundary


def _rebuild_links(conn, user_id: str, note_id: str, content: str, *, _relink: bool = True):
    """重建某篇笔记的出链：正文里每个 [[标题]] 一行。
    目标按标题匹配当前用户存活笔记（唯一），匹配不到则 target_note_id 留空（悬链）——
    之后同名笔记创建时，反链查询按标题动态兜底，无需回头重写这些行。"""
    conn.execute("DELETE FROM links WHERE note_id = ? AND user_id = ?", (note_id, user_id))
    seen = set()
    # 不跨行：粘入多行文本不再产生带换行的垃圾链（审计 Low）；别名在捕获后截断。
    # 标题/锚点拆分对齐前端 parseWikiLink + wikiTitleBoundary（D02）：标题可含 #，
    # 完整标题优先、已知标题最长前缀次之、末尾 # 算标题不算锚点，未命中才回落首个 #。
    alive = conn.execute(
        "SELECT title FROM notes WHERE user_id = ? AND deleted_at IS NULL AND title <> ''",
        (user_id,)
    ).fetchall()
    titles = {r["title"] for r in alive}
    by_len = sorted(titles, key=len, reverse=True)
    for m in re.findall(r"\[\[([^\[\]\n]+?)\]\]", str(content or "")):
        target = m.split("|", 1)[0].strip()
        if not target:
            continue
        hash = target.find("#")
        if hash > 0:
            # 末尾 # 是标题的一部分（[[C#]] 指「C#」这篇）；中间 # 才可能是锚点分隔
            hash = -1 if hash == len(target) - 1 else _wiki_title_boundary(target, hash, titles, by_len)
        title = (target if hash < 0 else target[:hash]).strip()
        if not title or title in seen:
            continue
        seen.add(title)
        row = conn.execute(
            "SELECT id FROM notes WHERE user_id = ? AND title = ? AND deleted_at IS NULL"
            " ORDER BY updated_at DESC LIMIT 1",
            (user_id, title),
        ).fetchone()
        conn.execute(
            "INSERT INTO links (note_id, target_note_id, target_title, user_id) VALUES (?,?,?,?)",
            (note_id, row["id"] if row else None, title, user_id),
        )
    if not _relink:
        return
    # 含 # 标题的本篇刚 upsert：重建 target_title 命中它任一「按 # 逐段截断前缀」的链接。
    # 悬链行（[[Late##章]] 在「Late#」不存在时截成 'Late'）反链兜底按相等匹配接不通；
    # 已解析行（[[C##备份]] 暂指「C#」）在更精确标题「C##备份」出现后应升级——
    # 前端每次渲染都按当前笔记重解析，这里重建让服务端口径跟上同一时刻的库状态。
    # 不含 # 的标题仍走反链查询的动态兜底，不用重建。
    row = conn.execute(
        "SELECT title FROM notes WHERE id = ? AND user_id = ?", (note_id, user_id)
    ).fetchone()
    title = (row["title"] or "").strip() if row else ""
    if not title or "#" not in title:
        return
    cands = {title, title.split("#", 1)[0]}
    seg = title
    while True:
        cut = seg.rfind("#")
        if cut <= 0:
            break
        seg = seg[:cut].strip()
        if seg:
            cands.add(seg)
    cands.discard("")
    marks = list(cands)
    stale = conn.execute(
        f"SELECT DISTINCT note_id FROM links WHERE user_id = ? AND target_title IN"
        f" ({','.join('?' * len(marks))}) AND note_id <> ?",
        (user_id, *marks, note_id),
    ).fetchall()
    for r in stale:
        src = conn.execute(
            "SELECT content FROM notes WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
            (r["note_id"], user_id),
        ).fetchone()
        if src:
            _rebuild_links(conn, user_id, r["note_id"], src["content"], _relink=False)


@app.get("/api/notes/{note_id}/backlinks")
def note_backlinks(note_id: str, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        note = _owned_alive_note(conn, note_id, user["id"])
        # 已解析的按 target_note_id 命中；悬链（建链时目标还不存在）按标题动态兜底
        rows = conn.execute(
            "SELECT DISTINCT n.id, n.title, n.content, n.updated_at FROM links l"
            " JOIN notes n ON n.id = l.note_id AND n.deleted_at IS NULL"
            " WHERE l.user_id = ? AND n.id <> ?"
            " AND (l.target_note_id = ? OR (l.target_note_id IS NULL AND l.target_title = ?))"
            " ORDER BY n.updated_at DESC, n.id ASC",
            (user["id"], note_id, note_id, note["title"]),
        ).fetchall()
        needle = "[[" + (note["title"] or "") + "]]"
        items = []
        for r in rows:
            line = ""
            for ln in (r["content"] or "").splitlines():
                if needle in ln:
                    line = ln.strip()
                    break
            items.append({"id": r["id"], "title": r["title"], "line": line[:80]})
        return {"ok": True, "items": items}
    finally:
        conn.close()


@app.get("/api/notes/{note_id}/related")
def note_related(note_id: str, user: dict = Depends(get_current_user)):
    """相关笔记（阶段2，Reor 模式）：按当前笔记标题做全文检索，排除自身，最多 5 篇。
    全标题在 FTS 的 AND 语义下往往过严（标题越长越难全命中）→ 级联降级：
    全标题 → 前 6 字 → 前 2 字，命中即停。标题为空返回空列表。"""
    conn = get_db()
    try:
        note = _owned_alive_note(conn, note_id, user["id"])
        title = (note["title"] or "").strip()
        if not title:
            return {"ok": True, "items": []}
        hits = []
        for q in (title, title[:6], title[:2]):
            if len(q) < 2:
                continue
            hits = [h for h in _search_notes_db(conn, user["id"], q, limit=8) if h["id"] != note_id]
            if hits:
                break
        items = [{"id": h["id"], "title": h["title"], "snippet": h.get("snippet") or ""}
                 for h in hits[:5]]
        return {"ok": True, "items": items}
    finally:
        conn.close()


# ---------- 置顶 / 模板片段 / 年度回顾（第二批 2026-09-20） ----------

class PinUpdate(BaseModel):
    pinned: bool = False


@app.put("/api/notes/{note_id}/pin")
def note_pin(note_id: str, req: PinUpdate, user: dict = Depends(get_current_user)):
    """置顶/取消置顶。元数据操作：不动 updated_at（不该把笔记顶到时间序最前）、
    不进版本快照、不发 Webhook；前端列表自行按 pinned 优先排序。"""
    conn = get_db()
    try:
        cur = conn.execute("SELECT id FROM notes WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
                           (note_id, user["id"])).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="笔记不存在")
        conn.execute("UPDATE notes SET pinned = ? WHERE id = ? AND user_id = ?",
                     (1 if req.pinned else 0, note_id, user["id"]))
        conn.commit()
        _touch()  # 置顶状态影响其他设备的列表排序，同样实时通知
        return {"ok": True, "pinned": bool(req.pinned)}
    finally:
        conn.close()


class AiExcludeUpdate(BaseModel):
    excluded: bool = True


@app.put("/api/notes/{note_id}/ai-excluded")
def note_ai_excluded(note_id: str, req: AiExcludeUpdate, user: dict = Depends(get_current_user)):
    """「不参与 AI」开关（Round51）。元数据操作，口径同置顶：不动 updated_at、不进版本快照、
    不发 Webhook。打开时立即删掉已有向量（语义检索与重建任务此后都不会再碰它）；
    恢复参与时顺手重新建向量，语义检索马上恢复。"""
    conn = get_db()
    try:
        cur = conn.execute("SELECT id FROM notes WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
                           (note_id, user["id"])).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="笔记不存在")
        on = 1 if req.excluded else 0
        conn.execute("UPDATE notes SET ai_excluded = ? WHERE id = ? AND user_id = ?", (on, note_id, user["id"]))
        if req.excluded:
            conn.execute("DELETE FROM note_vectors WHERE note_id = ?", (note_id,))
        conn.commit()
    finally:
        conn.close()
    if not req.excluded:
        try:
            _BG_QUEUE.put_nowait(("embed", user["id"], note_id))
        except queue.Full:
            pass
    _touch()  # 标记与 AI 入口状态要在其他设备上实时跟着变
    return {"ok": True, "aiExcluded": bool(req.excluded)}


@app.put("/api/notebooks/{nb_id}/ai-excluded")
def notebook_ai_excluded(nb_id: str, req: AiExcludeUpdate, user: dict = Depends(get_current_user)):
    """笔记本级「不参与 AI」开关（Round63）：元数据操作，不动笔记内容与更新时间。
    打开时立即清掉整本笔记的已有向量；恢复参与时仅对本身未单独排除的笔记补建向量。"""
    conn = get_db()
    try:
        cur = conn.execute("SELECT id FROM notebooks WHERE id = ? AND user_id = ?", (nb_id, user["id"])).fetchone()
        if not cur:
            raise HTTPException(status_code=404, detail="笔记本不存在")
        on = 1 if req.excluded else 0
        conn.execute("UPDATE notebooks SET ai_excluded = ? WHERE id = ? AND user_id = ?", (on, nb_id, user["id"]))
        requeue_ids = []
        if req.excluded:
            conn.execute(
                "DELETE FROM note_vectors WHERE user_id = ? AND note_id IN"
                " (SELECT id FROM notes WHERE notebook_id = ? AND user_id = ?)",
                (user["id"], nb_id, user["id"]),
            )
        elif _embed_configured():
            rows = conn.execute(
                "SELECT id FROM notes WHERE notebook_id = ? AND user_id = ? AND deleted_at IS NULL"
                " AND ai_excluded = 0 AND LENGTH(content) >= 10",
                (nb_id, user["id"]),
            ).fetchall()
            requeue_ids = [r["id"] for r in rows]
        conn.commit()
    finally:
        conn.close()
    for nid in requeue_ids:
        try:
            _BG_QUEUE.put_nowait(("embed", user["id"], nid))
        except queue.Full:
            break
    _touch()
    return {"ok": True, "aiExcluded": bool(req.excluded)}


class TemplateItem(BaseModel):
    name: str
    content: str = ""


@app.get("/api/templates")
def templates_list(user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id, name, LENGTH(content) AS clen, updated_at FROM templates"
            " WHERE user_id = ? ORDER BY updated_at DESC",
            (user["id"],),
        ).fetchall()
        return {"ok": True, "items": [
            {"id": r["id"], "name": r["name"], "charLen": int(r["clen"] or 0), "updatedAt": r["updated_at"]}
            for r in rows
        ]}
    finally:
        conn.close()


@app.post("/api/templates")
def template_create(req: TemplateItem, user: dict = Depends(get_current_user)):
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="模板名不能为空")
    tid = uuid.uuid4().hex
    ts = now_ms()
    conn = get_db()
    try:
        conn.execute("INSERT INTO templates (id, user_id, name, content, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                     (tid, user["id"], name, req.content or "", ts, ts))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "id": tid}


@app.put("/api/templates/{tpl_id}")
def template_update(tpl_id: str, req: TemplateItem, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        row = conn.execute("SELECT id FROM templates WHERE id = ? AND user_id = ?", (tpl_id, user["id"])).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="模板不存在")
        name = (req.name or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="模板名不能为空")
        conn.execute("UPDATE templates SET name = ?, content = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                     (name, req.content or "", now_ms(), tpl_id, user["id"]))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@app.delete("/api/templates/{tpl_id}")
def template_delete(tpl_id: str, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        c = conn.execute("DELETE FROM templates WHERE id = ? AND user_id = ?", (tpl_id, user["id"]))
        conn.commit()
        if not c.rowcount:
            raise HTTPException(status_code=404, detail="模板不存在")
        return {"ok": True}
    finally:
        conn.close()


@app.get("/api/templates/{tpl_id}")
def template_get(tpl_id: str, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        row = conn.execute("SELECT * FROM templates WHERE id = ? AND user_id = ?", (tpl_id, user["id"])).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="模板不存在")
        return {"ok": True, "template": {"id": row["id"], "name": row["name"], "content": row["content"]}}
    finally:
        conn.close()


@app.get("/api/stats/year")
def stats_year(year: int = 0, user: dict = Depends(get_current_user)):
    """年度回顾（Wrapped）：该年新建数/总字数/活跃天数/逐月柱/热门标签与笔记本/最长一篇。"""
    if not year:
        year = datetime.date.today().year
    if not (1990 <= year <= 2100):
        raise HTTPException(status_code=400, detail="年份不合法")
    start = int(datetime.datetime(year, 1, 1).timestamp() * 1000)
    end = int(datetime.datetime(year + 1, 1, 1).timestamp() * 1000)
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id, title, content, tags, notebook_id, created_at FROM notes"
            " WHERE user_id = ? AND deleted_at IS NULL AND created_at >= ? AND created_at < ?",
            (user["id"], start, end),
        ).fetchall()
        months = [0] * 12
        tag_counter = {}
        nb_counter = {}
        chars = 0
        longest = None
        active_days = set()
        for r in rows:
            m = datetime.datetime.fromtimestamp(r["created_at"] / 1000).month - 1
            months[m] += 1
            active_days.add(datetime.datetime.fromtimestamp(r["created_at"] / 1000).date().isoformat())
            clen = len(str(r["content"] or ""))
            chars += clen
            if not longest or clen > longest["charLen"]:
                longest = {"id": r["id"], "title": r["title"], "charLen": clen}
            for t in _tags_of(r["tags"]):
                tag_counter[t] = tag_counter.get(t, 0) + 1
            nb_counter[r["notebook_id"]] = nb_counter.get(r["notebook_id"], 0) + 1
        nb_names = {}
        nb_ids = list(nb_counter)
        if nb_ids:
            # 批量取笔记本名（审计 R4：此前逐 id 单查，N 为有笔记的笔记本数）
            placeholders = ",".join("?" * len(nb_ids))
            for r2 in conn.execute(
                f"SELECT id, name FROM notebooks WHERE user_id = ? AND id IN ({placeholders})",
                [user["id"]] + nb_ids,
            ):
                nb_names[r2["id"]] = r2["name"]
        for nb_id in nb_ids:
            nb_names.setdefault(nb_id, "已删笔记本")
        top_month = max(range(12), key=lambda i: months[i]) if rows else -1
        return {
            "ok": True, "year": year,
            "notes": len(rows), "chars": chars, "activeDays": len(active_days),
            "months": months, "topMonth": top_month + 1 if top_month >= 0 else 0,
            "topTags": [{"tag": t, "count": c} for t, c in
                        sorted(tag_counter.items(), key=lambda kv: -kv[1])[:10]],
            "topNotebooks": [{"name": nb_names[k], "count": v} for k, v in
                             sorted(nb_counter.items(), key=lambda kv: -kv[1])[:3]],
            "longest": longest,
        }
    finally:
        conn.close()


@app.get("/api/graph")
def graph(user: dict = Depends(get_current_user)):
    """关系图谱数据：节点=出现在链接关系中的存活笔记，边=已解析的双向链接（去重）。"""
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT l.note_id, s.title AS source_title,"
            " l.target_note_id, t.title AS target_title FROM links l"
            " JOIN notes s ON s.id = l.note_id AND s.user_id = l.user_id AND s.deleted_at IS NULL"
            " JOIN notes t ON t.id = l.target_note_id AND t.user_id = l.user_id AND t.deleted_at IS NULL"
            " WHERE l.user_id = ? AND l.target_note_id IS NOT NULL",
            (user["id"],),
        ).fetchall()
        degree = {}
        titles = {}
        edges = []
        seen = set()
        for r in rows:
            a, b = r["note_id"], r["target_note_id"]
            if a == b:
                continue
            key = a + ">" + b
            if key in seen:
                continue
            seen.add(key)
            degree[a] = degree.get(a, 0) + 1
            degree[b] = degree.get(b, 0) + 1
            titles[a] = r["source_title"]
            titles[b] = r["target_title"]
            edges.append([a, b])
        nodes = [{"id": nid, "title": titles.get(nid, ""), "degree": d}
                 for nid, d in degree.items()]
        return {"ok": True, "nodes": nodes, "edges": edges}
    finally:
        conn.close()


@app.get("/api/stats/daily")
def stats_daily(user: dict = Depends(get_current_user)):
    """每日回顾：总笔记/总字数、按日活跃（服务器本地时区）、今日新建、随机回顾（7 天未更新的 3 篇）。"""
    conn = get_db()
    try:
        uid = user["id"]
        conn.execute("BEGIN")  # 同一个快照内统计和取明细，避免并发保存导致数字对不上
        total = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(LENGTH(content)), 0) AS chars FROM notes"
            " WHERE user_id = ? AND deleted_at IS NULL",
            (uid,),
        ).fetchone()
        today = datetime.date.today()
        today0 = datetime.datetime.combine(today, datetime.time.min)
        tomorrow0 = today0 + datetime.timedelta(days=1)
        today_rows = conn.execute(
            "SELECT id, title, created_at FROM notes WHERE user_id = ? AND deleted_at IS NULL"
            " AND created_at >= ? AND created_at < ? ORDER BY created_at DESC, id LIMIT 20",
            (uid, int(today0.timestamp() * 1000), int(tomorrow0.timestamp() * 1000)),
        ).fetchall()
        day_rows = conn.execute(
            "SELECT date(created_at / 1000, 'unixepoch', 'localtime') AS d, COUNT(*) AS c FROM notes"
            " WHERE user_id = ? AND deleted_at IS NULL GROUP BY d",
            (uid,),
        ).fetchall()
        rand_rows = conn.execute(
            "SELECT id, title, updated_at FROM notes WHERE user_id = ? AND deleted_at IS NULL AND updated_at < ?"
            " ORDER BY RANDOM() LIMIT 3",
            (uid, now_ms() - 7 * 86400 * 1000),
        ).fetchall()
        return {
            "ok": True,
            "totalNotes": total["c"],
            "totalChars": total["chars"],
            "days": [{"day": r["d"], "count": r["c"]} for r in day_rows],
            "todayCount": next((r["c"] for r in day_rows if r["d"] == today.isoformat()), 0),
            "today": [{"id": r["id"], "title": r["title"], "createdAt": r["created_at"]} for r in today_rows],
            "random": [{"id": r["id"], "title": r["title"], "updatedAt": r["updated_at"]} for r in rand_rows],
        }
    finally:
        conn.close()


# ---------- 公开分享（只读链接，可撤销） ----------

# 批2-B：分享访问密码。密码是「token 之外」的第二道锁（token 仍是主凭证），
# 故用轻量 sha256(salt+pass) 而非 argon2——公开端点无鉴权，重 KDF 反而是 DoS 面；
# 配合按 (token,IP) 的失败限流兜住在线爆破。
# 定义前移到 purge_stale_rows 之前（R5-M4：清扫线程要引用它）；语义不变。
_SHARE_VIEW_LOCK = threading.Lock()
_SHARE_VIEW_PENDING: dict[str, int] = {}
_SHARE_VIEW_BATCH = 20


def _share_views_flush() -> None:
    """Persist exact in-process view totals in one SQLite transaction."""
    with _SHARE_VIEW_LOCK:
        if not _SHARE_VIEW_PENDING:
            return
        conn = get_db()
        try:
            conn.executemany("UPDATE shares SET views = views + ? WHERE token = ?",
                             [(count, token) for token, count in _SHARE_VIEW_PENDING.items()])
            conn.commit()
            _SHARE_VIEW_PENDING.clear()
        finally:
            conn.close()


def _share_view_add(conn, token: str) -> int:
    with _SHARE_VIEW_LOCK:
        row = conn.execute("SELECT views FROM shares WHERE token = ?", (token,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="分享不存在或已被撤销")
        base = row[0]
        _SHARE_VIEW_PENDING[token] = _SHARE_VIEW_PENDING.get(token, 0) + 1
        result = base + _SHARE_VIEW_PENDING[token]
        should_flush = sum(_SHARE_VIEW_PENDING.values()) >= _SHARE_VIEW_BATCH
    if should_flush:
        try:
            _share_views_flush()
        except sqlite3.Error:
            pass  # Keep pending counts for the next flush; sharing stays available.
    return result


def _share_views_loop() -> None:
    while True:
        time.sleep(5)
        try:
            _share_views_flush()
        except sqlite3.Error:
            pass


threading.Thread(target=_share_views_loop, daemon=True, name="share-view-flush").start()


def _share_views_exit() -> None:
    try:
        _share_views_flush()
    except sqlite3.Error:
        pass


atexit.register(_share_views_exit)


def _share_hash(salt: str, plain: str) -> str:
    return hashlib.sha256((salt + plain).encode("utf-8")).hexdigest()


def _share_fail_blocked(key: str, limit: int = _SHARE_FAIL_MAX) -> bool:
    rec = _SHARE_FAIL.get(key)
    if not rec:
        return False
    if now_ms() - rec[1] > _SHARE_FAIL_WINDOW_MS:
        _SHARE_FAIL.pop(key, None)
        return False
    return rec[0] >= limit


def _share_fail_bump(key: str) -> None:
    rec = _SHARE_FAIL.get(key)
    if not rec or now_ms() - rec[1] > _SHARE_FAIL_WINDOW_MS:
        _SHARE_FAIL[key] = [1, now_ms()]
    else:
        rec[0] += 1


class ShareCreate(BaseModel):
    expiresInDays: Optional[int] = None  # 效率批：7/30 天后过期；缺省 = 永久（存量行为）
    password: Optional[str] = None       # 批2-B：None=不改密码；""=清除；非空=设置（≥SHARE_PASS_MIN_LEN 位）


# 分享访问密码最短位数。2026-11-25 由 4 提到 6（用户拍板）：密码是分享链接泄露后的第二道闸，
# 4 位数字只有一万种组合；配合每令牌失败总闸，6 位让分布式猜解失去可行性。
# 只约束新设/修改的密码——已有的短密码分享照常可用，不会被迫更换。
SHARE_PASS_MIN_LEN = 6


@app.post("/api/notes/{note_id}/share")
def share_create(note_id: str, req: ShareCreate = None, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        note = _owned_alive_note(conn, note_id, user["id"])
        days = req.expiresInDays if req else None
        if days is not None and (not isinstance(days, int) or days < 1 or days > 365):
            raise HTTPException(status_code=400, detail="有效期须为 1-365 的整数天（不传 = 永久）")
        expires_at = (now_ms() + days * 24 * 3600 * 1000) if days else None
        pwd = req.password if req else None

        def resolve_pass(cur_hash, cur_salt):
            if pwd is None:
                return cur_hash, cur_salt  # 不传 = 保持现有密码不变
            if pwd == "":
                return None, None          # 传空串 = 清除密码
            if len(str(pwd)) < SHARE_PASS_MIN_LEN:
                raise HTTPException(status_code=400, detail=f"访问密码至少 {SHARE_PASS_MIN_LEN} 位")
            salt = secrets.token_hex(16)
            return _share_hash(salt, str(pwd)), salt

        row = conn.execute(
            "SELECT token, created_at, pass_hash, salt FROM shares WHERE note_id = ? AND user_id = ?",
            (note_id, user["id"])).fetchone()
        if row:
            # 复用同一 token 时有效期必须无条件按本次请求重设（不传 = 改回永久）。
            # 只在传了 expiresInDays 才更新的话，「过期链接重开成永久」会拿到 200 +
            # expiresAt:null 而库里旧过期时间原样保留，公开端永远 410（审计 #3）。
            ph, ps = resolve_pass(row["pass_hash"], row["salt"])
            conn.execute("UPDATE shares SET expires_at = ?, pass_hash = ?, salt = ? WHERE token = ?",
                         (expires_at, ph, ps, row["token"]))
            conn.commit()
            return {"ok": True, "token": row["token"], "createdAt": row["created_at"],
                    "expiresAt": expires_at, "hasPassword": bool(ph), "existing": True}
        ph, ps = resolve_pass(None, None)
        token = secrets.token_urlsafe(16)  # 128bit URL 安全随机串，即能力凭证。
        # 存储为明文是记录在案的取舍：分享链接要能反复在「分享」弹窗里回显给本人，
        # 若像 PAT 一样只存哈希，本人也无法再取回链接（会破坏查看/复制链接的 UX）。
        created = now_ms()
        try:
            conn.execute(
                "INSERT INTO shares (token, note_id, user_id, created_at, expires_at, pass_hash, salt)"
                " VALUES (?,?,?,?,?,?,?)",
                (token, note_id, user["id"], created, expires_at, ph, ps),
            )
        except sqlite3.IntegrityError:
            # R7 审计 D6-002：(note_id, user_id) 唯一索引兜底并发双开——另一请求在
            # 「先查后建」的窗口里先建了。复用其 token 语义与上方复用分支一致（返回
            # existing + 对方行内实际生效的密码/有效期，不用我方本次参数）。
            conn.rollback()
            row = conn.execute(
                "SELECT token, created_at, expires_at, pass_hash FROM shares"
                " WHERE note_id = ? AND user_id = ?", (note_id, user["id"]),
            ).fetchone()
            return {"ok": True, "token": row["token"], "createdAt": row["created_at"],
                    "expiresAt": row["expires_at"], "hasPassword": bool(row["pass_hash"]),
                    "existing": True}
        conn.commit()
        return {"ok": True, "token": token, "createdAt": created, "expiresAt": expires_at,
                "hasPassword": bool(ph)}
    finally:
        conn.close()


@app.get("/api/notes/{note_id}/share")
def share_get(note_id: str, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        _owned_alive_note(conn, note_id, user["id"])
        with _SHARE_VIEW_LOCK:
            row = conn.execute(
                "SELECT token, created_at, expires_at, pass_hash, views FROM shares WHERE note_id = ? AND user_id = ?",
                (note_id, user["id"])).fetchone()
            views = (row["views"] or 0) + _SHARE_VIEW_PENDING.get(row["token"], 0) if row else 0
        return {"ok": True, "shared": bool(row), "token": row["token"] if row else None,
                "createdAt": row["created_at"] if row else None,
                "expiresAt": row["expires_at"] if row else None,
                "hasPassword": bool(row["pass_hash"]) if row else False,
                "views": views}
    finally:
        conn.close()


@app.delete("/api/notes/{note_id}/share")
def share_revoke(note_id: str, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        _owned_alive_note(conn, note_id, user["id"])
        with _SHARE_VIEW_LOCK:
            row = conn.execute("SELECT token FROM shares WHERE note_id = ? AND user_id = ?",
                               (note_id, user["id"])).fetchone()
            conn.execute("DELETE FROM shares WHERE note_id = ? AND user_id = ?", (note_id, user["id"]))
            conn.commit()
            if row:
                _SHARE_VIEW_PENDING.pop(row["token"], None)
        return {"ok": True}
    finally:
        conn.close()


def _visible_share_row(conn, token: str):
    """一条分享此刻对外是否可见——只在这里定义一份（分享页正文与分享页附件共用，规则 12）。
    笔记已删 / 属主被停用 / 已撤销 → 404（同一个回包，不向外人透露原因）；已过期 → 410。"""
    row = conn.execute(
        "SELECT s.token, s.user_id, n.title, n.content, n.updated_at,"
        " s.expires_at, s.pass_hash, s.salt, s.views FROM shares s"
        " JOIN notes n ON n.id = s.note_id AND n.deleted_at IS NULL"
        " JOIN users u ON u.id = s.user_id AND COALESCE(u.status, 'active') != 'disabled'"
        " WHERE s.token = ?",
        (token,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="分享不存在或已被撤销")
    if row["expires_at"] and row["expires_at"] < now_ms():
        raise HTTPException(status_code=410, detail="分享链接已过期")
    return row


@app.get("/api/public/notes/{token}")
def public_note(token: str, request: Request):
    """无鉴权只读分享端点：token（128bit 随机串）即凭证，撤销即 404，过期即 410。
    批2-B：分享可加访问密码——设了密码则必须带 X-Share-Pass 头且匹配，否则 401（needPassword）；
    按 (token,IP) 失败限流防在线爆破；成功访问 views+1。只回标题/正文/更新时间——绝不含内部信息。
    Round54：分享跟着属主走——属主被停用，其公开分享一并下线（重新启用即恢复）；回包与「已撤销」
    完全相同，不向外人透露「这个成员被停用了」。查在密码与过期判定之前，带密码的分享同样不露面。
    2026-12-22 飞牛商店审核整改：正文里的附件地址换成分享专用地址（public_note_attachment），
    不再给匿名访客发私有的 /attachments/ 地址；带密码的分享在密码验过之后才签发图片地址。"""
    conn = get_db()
    try:
        row = _visible_share_row(conn, token)
        if row["pass_hash"]:
            key = token + "|" + client_ip(request)
            # 安全专项自查（低危）：原先只按 (令牌, IP) 限流，换 IP 即可无限 distributed 猜密码。
            # 加一道**不分来源**的每令牌总闸：窗口内该分享的密码错够次数，谁来都先等一等。
            # 阈值比单 IP 高一截（30 vs 10），正常访客输错几次不受影响；代价是被恶意刷满后
            # 该分享 10 分钟内谁都过不了密码——对「防猜出」来说这是可接受的一面。
            token_key = "share|" + token
            if _share_fail_blocked(token_key, _SHARE_FAIL_TOKEN_MAX) or _share_fail_blocked(key):
                raise HTTPException(status_code=429, detail="密码错误次数过多，请稍后再试")
            given = request.headers.get("X-Share-Pass") or ""
            if not given:
                return JSONResponse(status_code=401, content={
                    "ok": False, "needPassword": True, "detail": "该分享需要访问密码"})
            if not secrets.compare_digest(_share_hash(row["salt"], given), row["pass_hash"]):
                _share_fail_bump(key)
                _share_fail_bump(token_key)
                return JSONResponse(status_code=401, content={
                    "ok": False, "needPassword": True, "detail": "访问密码错误"})
            _SHARE_FAIL.pop(key, None)
            _SHARE_FAIL.pop(token_key, None)
        views = _share_view_add(conn, token)
        signer = (attachment_access.make_share_signer(row["pass_hash"], token)
                  if row["pass_hash"] else None)
        return {"ok": True, "title": row["title"],
                "content": attachment_access.rewrite_shared_content(row["content"], token, signer),
                "updatedAt": row["updated_at"], "views": views}
    finally:
        conn.close()


# ==================== 阶段三：AI 助手 / 会话管理 / 开放 API / Webhook（2026-09-11） ====================

class AiAssistRequest(BaseModel):
    noteId: str


@app.post("/api/ai/assist")
def ai_assist(req: AiAssistRequest, user: dict = Depends(get_current_user)):
    if not _ai_user_allowed(user):
        raise HTTPException(status_code=403, detail="管理员未为你开通 AI")
    """AI 助手（按需触发）：摘要 + 最多 3 个标签建议，一次性 JSON 返回。"""
    cfg = _chat_cfg_for(user["id"])
    if not _chat_ready(cfg):
        raise HTTPException(status_code=400, detail="尚未配置 AI 服务：可在「设置 → AI 与智能服务 → 个人 AI 服务」填入自己的接口地址与 Key；或联系管理员配置共享服务")
    conn = get_db()
    try:
        # Round51：「不参与 AI」的笔记不调模型（前端已把按钮置灰并写明原因，这里是服务端的硬保证）
        note = _owned_alive_note(conn, req.noteId, user["id"])
        if _is_ai_excluded(note, conn):
            raise HTTPException(status_code=400, detail=AI_EXCLUDED_MSG)
        known = _known_tags_for_assist(conn, user["id"])  # Round51：建议优先落在已有标签上
    finally:
        conn.close()
    # 批4：并发闸在频控之前——「忙」429 不消耗当日额度；调用数十秒级，
    # 信号量把它对请求线程池的占用封顶为 AI_MAX_CONCURRENT
    _ai_slot()
    try:
        receipt = _AiCharge(user["id"])
        _ai_count_usage_for_user(user["id"], receipt)
        summary, tags = _ai_call_assist_model(cfg, note["title"], note["content"], known, user["id"])
    except HTTPException:
        raise
    except Exception as e:
        receipt.refund()
        LOGGER.warning("AI assist 上游失败：%r", e)
        raise HTTPException(status_code=502, detail="AI 服务调用失败，请稍后重试；若持续失败请联系管理员查看服务日志")
    finally:
        _AI_SEM.release()
    return {"ok": True, "summary": summary, "tags": tags}


class AiRewriteRequest(BaseModel):
    text: str
    instruction: str = ""


@app.post("/api/ai/rewrite")
def ai_rewrite(req: AiRewriteRequest, user: dict = Depends(get_current_user)):
    if not _ai_user_allowed(user):
        raise HTTPException(status_code=403, detail="管理员未为你开通 AI")
    """Round31 W2：AI 行内改写——对选中文字按指令改写，一次性 JSON 返回。
    复用并发闸 + 每日额度 + 对话上游；指令由前端预设 chips 或自定义输入。"""
    text = str(req.text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="先选中一段文字")
    if len(text) > 8000:
        raise HTTPException(status_code=400, detail="所选文字过长（上限 8000 字）")
    instr = str(req.instruction or "").strip()[:200]
    if not instr:
        raise HTTPException(status_code=400, detail="请选择或输入改写要求")
    cfg = _chat_cfg_for(user["id"])
    if not _chat_ready(cfg):
        raise HTTPException(status_code=400, detail="尚未配置 AI 服务：可在「设置 → AI 与智能服务 → 个人 AI 服务」填入自己的接口地址与 Key；或联系管理员配置共享服务")
    _ai_slot()
    try:
        receipt = _AiCharge(user["id"])
        _ai_count_usage_for_user(user["id"], receipt)
        payload = {
            "model": cfg["model"],
            "stream": False,
            "temperature": 0.4,
            "max_tokens": 4000,
            "messages": [
                {"role": "system",
                 "content": _ai_with_instructions(
                     "你是文字润色助手。按用户的改写要求处理给出的原文，"
                     "只输出改写后的文字本身：不要任何解释、前后缀、引号或代码围栏。"
                     "保持原文的语言（中文改中文，英文改英文）。",
                     _ai_instructions_for(user["id"]))},
                {"role": "user", "content": f"改写要求：{instr}\n\n原文：\n{text}"},
            ],
        }
        with _ai_stream_upstream(cfg, payload) as resp:
            obj = json.loads(resp.read().decode("utf-8", "replace"))
        out = str(obj["choices"][0]["message"]["content"] or "").strip()
        if not out:
            raise RuntimeError("上游返回空内容")
    except HTTPException:
        raise
    except Exception as e:
        receipt.refund()
        LOGGER.warning("AI rewrite 上游失败：%r", e)
        raise HTTPException(status_code=502, detail="AI 服务调用失败，请稍后重试")
    finally:
        _AI_SEM.release()
    return {"ok": True, "text": out}


@app.get("/api/ai/conversations")
def ai_conversations(q: str = "", archived: int = 0, limit: int = 50, user: dict = Depends(get_current_user)):
    lim = max(1, min(int(limit or 50), 100))
    conn = get_db()
    try:
        where = ["c.user_id = ?"]
        params: list = [user["id"]]
        if archived == 0:
            where.append("COALESCE(c.archived, 0) = 0")
        elif archived == 1:
            where.append("COALESCE(c.archived, 0) = 1")
        kw = q.strip()
        if kw:
            pat = f"%{kw}%"
            where.append(
                "(c.title LIKE ? OR EXISTS (SELECT 1 FROM messages m2 "
                "WHERE m2.conversation_id = c.id AND m2.content LIKE ?))"
            )
            params.extend([pat, pat])
        rows = conn.execute(
            "SELECT c.id, c.title, c.updated_at, COALESCE(c.archived, 0) AS archived, COUNT(m.id) AS cnt"
            " FROM conversations c"
            " LEFT JOIN messages m ON m.conversation_id = c.id"
            f" WHERE {' AND '.join(where)}"
            " GROUP BY c.id ORDER BY c.updated_at DESC LIMIT ?",
            (*params, lim),
        ).fetchall()
        return {"ok": True, "items": [
            {"id": r["id"], "title": r["title"], "count": r["cnt"],
             "updatedAt": r["updated_at"], "archived": bool(r["archived"])}
            for r in rows
        ]}
    finally:
        conn.close()


class ConversationPatch(BaseModel):
    title: str | None = None
    archived: bool | None = None


@app.patch("/api/ai/conversations/{conv_id}")
def ai_conversation_patch(conv_id: str, req: ConversationPatch, user: dict = Depends(get_current_user)):
    """重命名或归档/取消归档本人的一条 AI 历史对话。"""
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT id, title, COALESCE(archived, 0) AS archived FROM conversations WHERE id = ? AND user_id = ?",
            (conv_id, user["id"]),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="会话不存在")
        title = row["title"]
        archived = int(row["archived"] or 0)
        if req.title is not None:
            t = req.title.strip()[:60]
            if not t:
                raise HTTPException(status_code=400, detail="会话标题不能为空")
            title = t
        if req.archived is not None:
            archived = 1 if req.archived else 0
        conn.execute(
            "UPDATE conversations SET title = ?, archived = ? WHERE id = ? AND user_id = ?",
            (title, archived, conv_id, user["id"]),
        )
        conn.commit()
        return {"ok": True, "id": conv_id, "title": title, "archived": bool(archived)}
    finally:
        conn.close()


@app.get("/api/ai/conversations/{conv_id}/messages")
def ai_conversation_messages(conv_id: str, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        conv = conn.execute("SELECT id FROM conversations WHERE id = ? AND user_id = ?",
                            (conv_id, user["id"])).fetchone()
        if not conv:
            raise HTTPException(status_code=404, detail="会话不存在")
        rows = conn.execute(
            "SELECT role, content, sources, created_at FROM messages WHERE conversation_id = ? ORDER BY id",
            (conv_id,),
        ).fetchall()
        items = []
        for r in rows:
            if r["role"] == "assistant":
                src_ids = _tags_of(r["sources"])
                if src_ids:
                    items.append({"type": "sources", "noteIds": src_ids})
                items.append({"role": "assistant", "content": r["content"], "createdAt": r["created_at"]})
            else:
                items.append({"role": "user", "content": r["content"], "createdAt": r["created_at"]})
        return {"ok": True, "items": items, "conversationId": conv_id}
    finally:
        conn.close()


@app.delete("/api/ai/conversations/{conv_id}/messages")
def ai_conversation_clear(conv_id: str, user: dict = Depends(get_current_user)):
    """清空某会话的消息（保留会话本身）。前端「清空」按钮走这条。"""
    conn = get_db()
    try:
        conv = conn.execute("SELECT id FROM conversations WHERE id = ? AND user_id = ?",
                            (conv_id, user["id"])).fetchone()
        if not conv:
            raise HTTPException(status_code=404, detail="会话不存在")
        conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conv_id,))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


@app.delete("/api/ai/conversations/{conv_id}")
def ai_conversation_delete(conv_id: str, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        conn.execute("DELETE FROM conversations WHERE id = ? AND user_id = ?", (conv_id, user["id"]))
        conn.execute("DELETE FROM messages WHERE conversation_id = ? AND user_id = ?", (conv_id, user["id"]))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


# ---------- 开放 API（PAT 鉴权，供快捷指令/脚本/MCP 使用） ----------

def _pat_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# Round54：令牌权限。可读写是默认值，也是升级前全部存量令牌的权限；只读令牌只能查询和读取——
# 给「只想让 AI 看笔记、不许它改」的场景。
PAT_SCOPES = ("full", "readonly")
PAT_SCOPE_TEXT = {"full": "可读写", "readonly": "只读"}
PAT_READONLY_MSG = ("该令牌是只读令牌，只能查询和读取；需要修改笔记，"
                    "请在「设置 → 开发者工具 → 开放 API 令牌」新建一个可读写的令牌")
PAT_NB_SCOPE_MSG = "该令牌仅限访问指定笔记本，不能操作授权范围外的笔记"
PAT_NB_TARGET_MSG = "目标笔记本不在该令牌的授权范围内"
OPEN_WRITE_LOG_KEEP = 100
OPEN_WRITE_ACTION_TEXT = {
    "create": "新建笔记",
    "update": "更新笔记",
    "replace": "局部替换",
    "append": "文末追加",
    "tag": "修改标签",
    "revert": "回到历史版",
    "delete": "移入回收站",
    "restore": "从回收站恢复",
}


def _pat_scope(value) -> str:
    """令牌权限的唯一定义：'readonly' = 只读；其余（NULL / 'full' / 库里的任何旧值）一律按可读写算。"""
    return "readonly" if value == "readonly" else "full"


def _pat_nb_id(user: dict) -> str:
    """令牌授权的笔记本范围（AGENTS 12 收口，全仓唯一）：空串 = 全部笔记本；非空 = 仅限该笔记本。"""
    return (user.get("patNotebookId") or "").strip() if isinstance(user, dict) else ""


def _require_pat_nb(user: dict, notebook_id: str, *, target: bool = False) -> None:
    """笔记本范围守卫：令牌限定了笔记本时，任何越界读/写/移动/搜索/还原一律 403。"""
    allowed = _pat_nb_id(user)
    if allowed and (notebook_id or "").strip() != allowed:
        raise HTTPException(status_code=403, detail=PAT_NB_TARGET_MSG if target else PAT_NB_SCOPE_MSG)


def _note_before_snapshot(note) -> dict:
    """开放 API / MCP 写操作前的完整可还原快照。"""
    return {
        "title": note["title"] or "",
        "content": note["content"] or "",
        "tags": _tags_of(note["tags"]),
        "notebookId": note["notebook_id"] or "",
    }


def _record_open_write(conn, user: dict, action: str, note_id: str, note_title: str,
                       notebook_id: str, before: dict, after_updated_at: int | None) -> str:
    """在当前写事务内记录一条开放 API / MCP 写操作日志（每用户保留最近 100 条，供一键还原）。"""
    log_id = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO open_write_log"
        " (id, user_id, token_id, token_name, action, note_id, note_title, notebook_id, before_json, after_updated_at, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            log_id, user["id"],
            (user.get("patId") or "") if isinstance(user, dict) else "",
            (user.get("patName") or "") if isinstance(user, dict) else "",
            action, note_id, str(note_title or "")[:120], str(notebook_id or ""),
            json.dumps(before or {}, ensure_ascii=False),
            after_updated_at, now_ms(),
        ),
    )
    conn.execute(
        "DELETE FROM open_write_log WHERE user_id = ? AND id NOT IN "
        "(SELECT id FROM open_write_log WHERE user_id = ? ORDER BY created_at DESC LIMIT ?)",
        (user["id"], user["id"], OPEN_WRITE_LOG_KEEP),
    )
    return log_id


def _list_open_write_log(user: dict, limit: int = 50) -> dict:
    """列出最近的开放 API / MCP 写操作记录（PAT 受笔记本范围约束）。"""
    lim = max(1, min(int(limit or 50), 100))
    pat_nb = _pat_nb_id(user)
    conn = get_db()
    try:
        sql = (
            "SELECT l.*, nb.name AS notebook_name FROM open_write_log l"
            " LEFT JOIN notebooks nb ON nb.id = l.notebook_id AND nb.user_id = l.user_id"
            " WHERE l.user_id = ?"
        )
        args: list = [user["id"]]
        if pat_nb:
            sql += " AND l.notebook_id = ?"
            args.append(pat_nb)
        sql += " ORDER BY l.created_at DESC LIMIT ?"
        args.append(lim)
        rows = conn.execute(sql, args).fetchall()
        return {"ok": True, "items": [
            {
                "id": r["id"],
                "action": r["action"],
                "actionText": OPEN_WRITE_ACTION_TEXT.get(r["action"], r["action"]),
                "noteId": r["note_id"],
                "noteTitle": r["note_title"],
                "notebookId": r["notebook_id"],
                "notebookName": r["notebook_name"] or "",
                "tokenId": r["token_id"],
                "tokenName": r["token_name"],
                "afterUpdatedAt": r["after_updated_at"],
                "undoneAt": r["undone_at"],
                "createdAt": r["created_at"],
            }
            for r in rows
        ]}
    finally:
        conn.close()


def _undo_open_write(user: dict, log_id: str, force: bool = False) -> dict:
    """一键撤销一条开放 API / MCP 写操作。若笔记在操作之后又被手工改过，默认 409 阻止覆盖（可传 force=True）。"""
    conn = get_db()
    try:
        _begin_write(conn)
        row = conn.execute(
            "SELECT * FROM open_write_log WHERE id = ? AND user_id = ?",
            (log_id, user["id"]),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="操作记录不存在")
        pat_nb = _pat_nb_id(user)
        if pat_nb and row["notebook_id"] != pat_nb:
            raise HTTPException(status_code=403, detail=PAT_NB_SCOPE_MSG)
        if row["undone_at"] is not None:
            raise HTTPException(status_code=400, detail="这条改动已经撤销过了")
        action = row["action"]
        note_id = row["note_id"]
        ts = now_ms()
        if action == "create":
            conn.execute(
                "UPDATE notes SET deleted_at = ? WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
                (ts, note_id, user["id"]),
            )
        elif action == "delete":
            _restore_trashed_note(conn, note_id, user["id"])
        elif action == "restore":
            conn.execute(
                "UPDATE notes SET deleted_at = ? WHERE id = ? AND user_id = ? AND deleted_at IS NULL",
                (ts, note_id, user["id"]),
            )
        elif action in ("update", "replace", "append", "tag", "revert"):
            note = _owned_alive_note(conn, note_id, user["id"])
            if not force and row["after_updated_at"] is not None and int(note["updated_at"]) > int(row["after_updated_at"]):
                raise HTTPException(
                    status_code=409,
                    detail="这篇笔记在这之后又被修改过，直接还原会覆盖后续编辑（可传 force=true 强制还原）",
                )
            try:
                before = json.loads(row["before_json"] or "{}")
            except Exception:
                before = {}
            target_nb = str(before.get("notebookId") or note["notebook_id"] or "")
            if target_nb and not conn.execute(
                "SELECT id FROM notebooks WHERE id = ? AND user_id = ?", (target_nb, user["id"])
            ).fetchone():
                target_nb = note["notebook_id"]
            _snapshot_revision_if_changed(conn, note, user["id"])
            new_title = before.get("title", note["title"])
            new_content = before.get("content", note["content"])
            new_tags = json.dumps(before.get("tags", _tags_of(note["tags"])), ensure_ascii=False)
            conn.execute(
                "UPDATE notes SET title = ?, content = ?, tags = ?, notebook_id = ?, updated_at = ?, content_source = ?"
                " WHERE id = ? AND user_id = ?",
                (new_title, new_content, new_tags, target_nb, next_note_timestamp(note), NOTE_SRC_API, note_id, user["id"]),
            )
            _rebuild_links(conn, user["id"], note_id, new_content)
        else:
            raise HTTPException(status_code=400, detail="不支持撤销该类型的操作")
        conn.execute("UPDATE open_write_log SET undone_at = ? WHERE id = ? AND user_id = ?", (ts, log_id, user["id"]))
        conn.commit()
    finally:
        conn.close()
    _touch()
    return {"ok": True, "id": log_id, "action": action, "noteId": note_id, "undoneAt": ts}


def _pat_is_readonly(user: dict) -> bool:
    """这个身份是不是只读令牌。「是不是只读」只在这里判：拦截写请求（_require_pat_write）与
    远程 MCP 对只读令牌隐藏写工具（mcp_http.ReadOnlyTokenFilter）共用。"""
    return bool(user) and user.get("patScope") == "readonly"


def _require_pat_write(user: dict) -> dict:
    """只读令牌不得做任何改动，违者 403。开放 API 由 _user_from_pat 按请求方法调用；
    远程 MCP 在进程内直调、不经过 FastAPI 依赖，由 mcp_tools 调用同一函数。"""
    if _pat_is_readonly(user):
        raise HTTPException(status_code=403, detail=PAT_READONLY_MSG)
    return user


def _access_token_from_headers(headers) -> str:
    """个人令牌的取值点（AGENTS 12 收口，全仓唯一）：Authorization: Bearer <令牌> 优先，
    其次 X-Access-Token。开放 API 与远程 MCP（/mcp）都经这里取令牌——新增一种带令牌的写法只改这里。
    只认 Bearer：Basic 等其它 Authorization 原样忽略，反向代理转发的凭据不会被误当成令牌。"""
    auth = (headers.get("Authorization") or "").strip()
    if auth[:7].lower() == "bearer ":
        return auth[7:].strip()
    return (headers.get("X-Access-Token") or "").strip()


def _user_from_token(raw: str) -> dict:
    """个人令牌明文 → 用户 dict；缺失/无效 401，禁用或改密后 403。命中即顺带刷新 last_used_at。
    两个入口共用：开放 API 路由（_user_from_pat，FastAPI 依赖）与远程 MCP（mcp_http.McpTokenGuard）。"""
    raw = (raw or "").strip()
    if not raw:
        raise HTTPException(status_code=401, detail="缺少个人令牌（请求头 X-Access-Token 或 Authorization: Bearer）")
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT u.*, t.id AS token_id, t.name AS token_name, t.pass_stamp AS token_pass_stamp,"
            " t.scope AS token_scope, t.expires_at AS token_expires_at,"
            " t.notebook_id AS token_notebook_id FROM personal_tokens t"
            " JOIN users u ON u.id = t.user_id WHERE t.token_hash = ?",
            (_pat_hash(raw),),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=401, detail="令牌无效或已删除")
        # Round63：短期令牌到期即拒（401，与管理员删除同口径；开放 API 与远程 MCP 共用此入口）
        exp = row["token_expires_at"] if "token_expires_at" in row.keys() else None
        if exp is not None and int(exp) <= now_ms():
            raise HTTPException(status_code=401, detail="令牌已过期，请在「设置 → 访问令牌」重新生成")
        # 批1 热修（P1）：禁用用户即令牌全线 403（重新启用自动恢复）。
        if (row["status"] or "active") == "disabled":
            raise HTTPException(status_code=403, detail="账号已被禁用，令牌随之失效")
        # B6（2026-09-30 审计）：改密/被管理员重置后凭据指纹变化 → 旧 PAT 一律失效。
        # 故意不在本人改密时跟着续期：用户改密正是为了踢掉握着旧令牌的攻击者。
        # 存量令牌已在迁移里按当前凭据回填，不会被这次改动误杀；禁用/启用仍走上面的 status 闸。
        if row["token_pass_stamp"] != _pat_cred_stamp(row["salt"], row["pass_hash"]):
            raise HTTPException(status_code=403,
                                detail="该令牌已随密码变更失效，请在「设置 → 访问令牌」重新生成")
        try:
            conn.execute("UPDATE personal_tokens SET last_used_at = ? WHERE token_hash = ?",
                         (now_ms(), _pat_hash(raw)))
            conn.commit()
        except Exception as e:
            _quiet_log(f"令牌 last_used_at 更新失败：{e!r}")
        user = row_to_user(row)
        # Round54/63/64：令牌权限、标识与笔记本授权范围随用户字典一起走（全仓单源）
        user["patId"] = row["token_id"] if "token_id" in row.keys() else ""
        user["patName"] = row["token_name"] if "token_name" in row.keys() else ""
        user["patScope"] = _pat_scope(row["token_scope"] if "token_scope" in row.keys() else None)
        user["patNotebookId"] = (row["token_notebook_id"] or "").strip() if "token_notebook_id" in row.keys() else ""
        return user
    finally:
        conn.close()


def _user_from_pat(request: Request) -> dict:
    """个人令牌（请求头）→ 用户 dict。令牌怎么取见 _access_token_from_headers。
    Round54：只读令牌只能发只读请求。开放 API 的每个端点都用本依赖，所以写请求（POST / PUT /
    PATCH / DELETE）在这里就 403；「鉴权先行」的路由类会在读请求体之前先过这一关。"""
    user = _user_from_token(_access_token_from_headers(request.headers))
    if request.method in _UNSAFE_METHODS:
        _require_pat_write(user)
    return user


class TokenCreate(BaseModel):
    name: str = ""
    scope: str = "full"  # Round54：full = 可读写（默认）；readonly = 只读
    expiresInDays: Optional[int] = None  # Round63：有效期（天），不传/0 = 长期有效，范围 1..3650
    notebookId: str = ""  # Round64：空 = 全部笔记本；非空 = 仅限该指定笔记本读写


PAT_MAX_EXPIRE_DAYS = 3650


@app.post("/api/tokens")
def token_create(req: TokenCreate, user: dict = Depends(get_current_user)):
    """创建 PAT：明文仅本次响应返回一次（库里只存 SHA-256）。前缀 jk8_ 便于识别。"""
    scope = (req.scope or "full").strip() or "full"
    if scope not in PAT_SCOPES:
        raise HTTPException(status_code=400, detail="令牌权限仅支持 full（可读写）或 readonly（只读）")
    if req.expiresInDays is not None:
        if req.expiresInDays < 0 or req.expiresInDays > PAT_MAX_EXPIRE_DAYS:
            raise HTTPException(status_code=400, detail=f"令牌有效期需在 1 到 {PAT_MAX_EXPIRE_DAYS} 天之间（0 或留空为长期）")
    nb_id = (req.notebookId or "").strip()
    created = now_ms()
    expires_at = (created + int(req.expiresInDays) * 86400 * 1000) if req.expiresInDays else None
    token = "jk8_" + secrets.token_urlsafe(24)
    tid = uuid.uuid4().hex
    name = (req.name or "").strip()[:40] or "未命名令牌"
    conn = get_db()
    try:
        nb_name = ""
        if nb_id:
            nb_row = conn.execute(
                "SELECT id, name FROM notebooks WHERE id = ? AND user_id = ?",
                (nb_id, user["id"]),
            ).fetchone()
            if not nb_row:
                raise HTTPException(status_code=400, detail="指定的笔记本不存在")
            nb_name = nb_row["name"] or ""
        # 签发时把当时的凭据指纹钉在令牌行上（B6）：此后本人改密或被管理员重置，指纹一变
        # 这条令牌即刻失效——不给攻击者留「会话杀得掉、PAT 杀不掉」的窗口。
        urow = conn.execute("SELECT salt, pass_hash FROM users WHERE id = ?", (user["id"],)).fetchone()
        conn.execute(
            "INSERT INTO personal_tokens"
            " (id, user_id, name, token_hash, created_at, last_used_at, pass_stamp, scope, expires_at, notebook_id)"
            " VALUES (?,?,?,?,?,NULL,?,?,?,?)",
            (tid, user["id"], name, _pat_hash(token), created, _pat_cred_stamp(urow["salt"], urow["pass_hash"]),
             scope, expires_at, nb_id),
        )
        exp_note = f"，有效期 {int(req.expiresInDays)} 天" if req.expiresInDays else ""
        nb_note = f"，仅限笔记本「{nb_name}」" if nb_id else ""
        audit(conn, user, "pat.create", "token", tid, f"{name}（{PAT_SCOPE_TEXT[scope]}{exp_note}{nb_note}）")
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "id": tid, "name": name, "token": token, "scope": scope,
            "expiresAt": expires_at, "notebookId": nb_id, "notebookName": nb_name}


@app.get("/api/tokens")
def token_list(user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        ts = now_ms()
        rows = conn.execute(
            "SELECT t.id, t.name, t.created_at, t.last_used_at, t.scope, t.expires_at, t.notebook_id,"
            " nb.name AS notebook_name FROM personal_tokens t"
            " LEFT JOIN notebooks nb ON nb.id = t.notebook_id AND nb.user_id = t.user_id"
            " WHERE t.user_id = ? ORDER BY t.created_at DESC",
            (user["id"],),
        ).fetchall()
        return {"ok": True, "items": [
            {"id": r["id"], "name": r["name"], "createdAt": r["created_at"], "lastUsedAt": r["last_used_at"],
             "scope": _pat_scope(r["scope"]),
             "expiresAt": r["expires_at"],
             "expired": bool(r["expires_at"] is not None and int(r["expires_at"]) <= ts),
             "notebookId": (r["notebook_id"] or "").strip(),
             "notebookName": (r["notebook_name"] or "") if (r["notebook_id"] or "").strip() else "",
             "notebookMissing": bool((r["notebook_id"] or "").strip() and r["notebook_name"] is None)}
            for r in rows
        ]}
    finally:
        conn.close()


@app.get("/api/tokens/write-log")
def session_open_write_log(limit: int = 50, user: dict = Depends(get_current_user)):
    """设置页「外部 / MCP 最近改动与还原」列表。"""
    return _list_open_write_log(user, limit)


class OpenWriteUndoRequest(BaseModel):
    force: bool = False


@app.post("/api/tokens/write-log/{log_id}/undo")
def session_open_write_undo(log_id: str, req: OpenWriteUndoRequest = OpenWriteUndoRequest(),
                            user: dict = Depends(get_current_user)):
    """设置页一键还原一条开放 API / MCP 写操作。"""
    return _undo_open_write(user, log_id, force=bool(req.force))


@app.delete("/api/tokens/{token_id}")
def token_delete(token_id: str, user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        c = conn.execute("DELETE FROM personal_tokens WHERE id = ? AND user_id = ?", (token_id, user["id"]))
        if not c.rowcount:
            raise HTTPException(status_code=404, detail="令牌不存在")
        audit(conn, user, "pat.delete", "token", token_id)
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()


class OpenNoteCreate(BaseModel):
    title: str = ""
    content: str = ""
    tags: list = []
    notebookId: str = ""


class OpenNoteUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    tags: Optional[list] = None
    notebookId: Optional[str] = None  # A2：传了即移动笔记本（纯移动不算内容变更、不进版本快照）
    expectedUpdatedAt: Optional[int] = Field(default=None, strict=True)  # 读取时的 updatedAt；省略沿用盲写


class OpenNoteReplace(BaseModel):
    oldText: str
    newText: str
    replaceAll: bool = False
    expectedUpdatedAt: Optional[int] = Field(default=None, strict=True)


class OpenNoteAppend(BaseModel):
    text: str
    expectedUpdatedAt: Optional[int] = Field(default=None, strict=True)


class OpenNoteRevert(BaseModel):
    revisionId: Optional[int] = None  # 不传 = 回到上一版
    expectedUpdatedAt: Optional[int] = Field(default=None, strict=True)


@app.get("/api/open/v1/notes")
def open_list(limit: int = 50, notebook_id: str = "", user: dict = Depends(_user_from_pat)):
    pat_nb = _pat_nb_id(user)
    if pat_nb:
        if notebook_id and notebook_id != pat_nb:
            raise HTTPException(status_code=403, detail=PAT_NB_SCOPE_MSG)
        notebook_id = pat_nb
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT id, title, tags, created_at, updated_at FROM notes"
            f" WHERE user_id = ? AND deleted_at IS NULL AND {_ai_visible_sql()}"
            " AND (? = '' OR notebook_id = ?) ORDER BY updated_at DESC LIMIT ?",
            (user["id"], notebook_id, notebook_id, max(1, min(limit, 200))),
        ).fetchall()
        return {"ok": True, "items": [
            {"id": r["id"], "title": r["title"], "tags": _tags_of(r["tags"]),
             "createdAt": r["created_at"], "updatedAt": r["updated_at"]} for r in rows
        ]}
    finally:
        conn.close()


@app.get("/api/open/v1/notebooks")
def open_notebooks(user: dict = Depends(_user_from_pat)):
    """开放 API：笔记本列表（含各自存活笔记数），阶段2 供 MCP list_notebooks。"""
    pat_nb = _pat_nb_id(user)
    conn = get_db()
    try:
        sql = (
            "SELECT nb.id, nb.name, nb.created_at,"
            " (SELECT COUNT(*) FROM notes n WHERE n.notebook_id = nb.id AND n.deleted_at IS NULL"
            f" AND {_ai_visible_sql('n')}) AS cnt"
            " FROM notebooks nb WHERE nb.user_id = ? AND COALESCE(nb.ai_excluded, 0) = 0"
        )
        args: list = [user["id"]]
        if pat_nb:
            sql += " AND nb.id = ?"
            args.append(pat_nb)
        sql += " ORDER BY nb.created_at"
        rows = conn.execute(sql, args).fetchall()
        return {"ok": True, "items": [
            {"id": r["id"], "name": r["name"], "noteCount": r["cnt"], "createdAt": r["created_at"]}
            for r in rows
        ]}
    finally:
        conn.close()


@app.get("/api/open/v1/tags")
def open_tags(user: dict = Depends(_user_from_pat)):
    """开放 API：标签聚合（存活笔记的 tags JSON 汇总计数，按热度降序），阶段2 供 MCP list_tags。"""
    conn = get_db()
    try:
        counter = _user_tag_counts(conn, user["id"], notebook_id=_pat_nb_id(user))
        items = [{"tag": t, "count": c} for t, c in sorted(counter.items(), key=lambda kv: -kv[1])]
        return {"ok": True, "items": items}
    finally:
        conn.close()


def _open_readable_note(conn, note_id: str, user_or_id):
    """开放接口按 id 读笔记。设了「不参与 AI」（含所在笔记本）的笔记对外部应用视同不存在
    ——与已删除同一个回包，不暴露「有一篇但你读不了」。若传入 user dict 且令牌限定了
    笔记本范围，越界笔记本直接 403（AGENTS 12 收口）。"""
    uid = user_or_id["id"] if isinstance(user_or_id, dict) else user_or_id
    note = _owned_alive_note(conn, note_id, uid)
    if isinstance(user_or_id, dict):
        _require_pat_nb(user_or_id, note["notebook_id"])
    if _is_ai_excluded(note, conn):
        raise HTTPException(status_code=404, detail="笔记不存在")
    return note


def _open_note_view(note: dict, excluded: bool | None = None) -> dict:
    """开放接口回给调用方的笔记。「不参与 AI」（含所在笔记本）的笔记不回标题与正文（摘要一并去掉）：
    外部应用可以往里写（快捷指令往私密笔记追加内容），但不能借着回包把它读出来。"""
    if excluded or (excluded is None and note.get("aiExcluded")):
        return {k: v for k, v in note.items() if k not in ("title", "content", "aiSummary")}
    return note


@app.get("/api/open/v1/notes/{note_id}")
def open_get(note_id: str, section: int = 0, user: dict = Depends(_user_from_pat)):
    """读笔记全文；section=N（Round48）按大纲序号只读第 N 节（标题行到下一标题前，
    单次钳 2000 字）——供 MCP 等外部 agent 大纲导航，避免长笔记整篇进对方上下文。"""
    conn = get_db()
    try:
        note = _open_readable_note(conn, note_id, user)
        data = row_to_note(note)
        if section:
            outline = _extract_outline(str(data.get("content") or ""))
            if not outline:
                raise HTTPException(status_code=400, detail="该笔记没有标题大纲，请直接读全文")
            if section < 1 or section > len(outline):
                raise HTTPException(status_code=400, detail=f"section 超出范围（共 {len(outline)} 节）")
            content = str(data.get("content") or "")
            lines = content.split("\n")
            start = outline[section - 1]["line"]
            end = outline[section]["line"] if section < len(outline) else len(lines)
            data["heading"] = outline[section - 1]["title"]
            data["section"] = section
            data["totalChars"] = len(content)
            data["content"] = "\n".join(lines[start:end])[:AGENT_READ_CHARS]
        return {"ok": True, "note": data}
    finally:
        conn.close()


@app.get("/api/open/v1/notes/{note_id}/outline")
def open_note_outline(note_id: str, user: dict = Depends(_user_from_pat)):
    """笔记标题大纲（Round48）：全级别标题+连续节号+各节字数+开头 300 字预览。
    与 /section 配套——外部 agent 先看目录再按节精读，token 花在刀刃上。"""
    conn = get_db()
    try:
        note = _open_readable_note(conn, note_id, user)
        content = str(note["content"] or "")
        lines = content.split("\n")
        outline = _extract_outline(content)
        secs = []
        for idx, o in enumerate(outline):
            end = outline[idx + 1]["line"] if idx + 1 < len(outline) else len(lines)
            chars = sum(len(l) for l in lines[o["line"]:end])
            secs.append({"section": idx + 1, "level": o["level"], "title": o["title"], "chars": chars})
        return {"ok": True, "id": note["id"], "title": note["title"], "totalChars": len(content),
                "outline": secs, "head": content[:300]}
    finally:
        conn.close()


_OPEN_ATTACH_REF_RE = attachment_access.ATTACH_REF_RE  # 附件引用正则只在 attachment_access 定义一份
_OPEN_ATTACH_TEXT_EXTS = frozenset({
    ".txt", ".md", ".markdown", ".json", ".csv", ".tsv", ".yaml", ".yml", ".xml",
    ".log", ".ini", ".conf", ".py", ".js", ".ts", ".jsx", ".tsx", ".dart", ".html",
    ".css", ".sql", ".sh", ".ps1", ".c", ".h", ".cpp", ".go", ".rs", ".java",
})
_OPEN_ATTACH_MAX_BYTES = 10 * 1024 * 1024
_OPEN_ATTACH_MAX_CHARS = 16000


def _open_collect_note_attachments(conn, note, user: dict) -> list[dict]:
    """收集某篇可读笔记中引用的、且登记在本人名下的附件清单（绝不越权读取他人附件）。"""
    content = str(note["content"] or "")
    refs: list[str] = []
    seen: set[str] = set()
    for m in _OPEN_ATTACH_REF_RE.finditer(content):
        rel = f"{m.group(1)}/{m.group(2)}"
        if rel not in seen:
            seen.add(rel)
            refs.append(rel)
    if not refs:
        return []
    placeholders = ",".join("?" for _ in refs)
    rows = conn.execute(
        f"SELECT filename, path, size, mime, created_at FROM attachments"
        f" WHERE user_id = ? AND path IN ({placeholders})",
        (user["id"], *refs),
    ).fetchall()
    by_path = {r["path"]: r for r in rows}
    items = []
    for rel in refs:
        r = by_path.get(rel)
        if not r:
            continue
        ext = Path(r["path"]).suffix.lower()
        is_img = ext in ATTACH_IMAGE_EXTS
        is_text = ext in _OPEN_ATTACH_TEXT_EXTS
        is_pdf = ext == ".pdf"
        items.append({
            "filename": r["filename"] or Path(r["path"]).name,
            "path": r["path"],
            "url": f"/attachments/{r['path']}",
            "size": int(r["size"] or 0),
            "mime": r["mime"] or ATTACH_MIME.get(ext, "application/octet-stream"),
            "createdAt": r["created_at"],
            "isImage": is_img,
            "isText": is_text,
            "isPdf": is_pdf,
            "readable": is_text or is_pdf,
        })
    return items


@app.get("/api/open/v1/notes/{note_id}/attachments")
def open_note_attachments(note_id: str, user: dict = Depends(_user_from_pat)):
    """列出某篇笔记引用的附件清单（供开放 API / MCP list_attachments 使用）。"""
    conn = get_db()
    try:
        note = _open_readable_note(conn, note_id, user)
        return {"ok": True, "noteId": note["id"], "items": _open_collect_note_attachments(conn, note, user)}
    finally:
        conn.close()


def _extract_pdf_text(path: Path) -> str:
    try:
        import pypdfium2 as pdfium
    except ImportError:
        raise HTTPException(status_code=400, detail="服务端未安装 PDF 解析组件，无法提取该 PDF 文本") from None
    try:
        doc = pdfium.PdfDocument(str(path))
        try:
            parts = []
            for i in range(len(doc)):
                page = doc[i]
                tp = page.get_textpage()
                parts.append(tp.get_text_range() or "")
                tp.close()
                page.close()
            return "\n".join(parts)
        finally:
            doc.close()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="无法解析该 PDF 附件（可能已加密或损坏）") from None


@app.get("/api/open/v1/notes/{note_id}/attachments/{fname}/text")
def open_read_attachment(note_id: str, fname: str, offset: int = 0, max_chars: int = 8000,
                         user: dict = Depends(_user_from_pat)):
    """分片读取某篇笔记中引用的文本或 PDF 附件内容（开放 API / MCP read_attachment 共用）。"""
    if offset < 0:
        raise HTTPException(status_code=400, detail="offset 不能小于 0")
    cap = max(1, min(int(max_chars or 8000), _OPEN_ATTACH_MAX_CHARS))
    conn = get_db()
    try:
        note = _open_readable_note(conn, note_id, user)
        items = _open_collect_note_attachments(conn, note, user)
        item = next((x for x in items if x["filename"] == fname or x["path"] == fname
                     or Path(x["path"]).name == fname), None)
        if not item:
            raise HTTPException(status_code=404, detail="附件不存在或不属于该笔记")
        month, disk_name = item["path"].split("/", 1)
        if not attachment_access.valid_attach_path(month, disk_name):
            raise HTTPException(status_code=400, detail="附件路径无效")
        fp = ATTACH_DIR / month / disk_name
        try:
            fp.resolve().relative_to(ATTACH_DIR.resolve())
        except ValueError:
            raise HTTPException(status_code=400, detail="附件路径无效") from None
        if not fp.is_file():
            raise HTTPException(status_code=404, detail="附件文件已不存在")
        if fp.stat().st_size > _OPEN_ATTACH_MAX_BYTES:
            raise HTTPException(status_code=400, detail="附件超过 10MB，不支持在线读取")
        ext = fp.suffix.lower()
        if ext in _OPEN_ATTACH_TEXT_EXTS:
            raw = fp.read_bytes()
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("gb18030", errors="replace")
        elif ext == ".pdf":
            text = _extract_pdf_text(fp)
        else:
            raise HTTPException(
                status_code=400,
                detail="该附件为图片或二进制文件，不支持按文本读取；可通过 list_attachments 返回的 url 引用或下载",
            )
        total = len(text)
        chunk = text[offset:offset + cap]
        next_off = offset + len(chunk)
        truncated = next_off < total
        return {
            "ok": True,
            "filename": item["filename"],
            "mime": item["mime"],
            "totalChars": total,
            "offset": offset,
            "returnedChars": len(chunk),
            "truncated": truncated,
            "nextOffset": next_off if truncated else None,
            "content": chunk,
        }
    finally:
        conn.close()


@app.post("/api/open/v1/transcribe")
async def open_transcribe(request: Request, user: dict = Depends(_user_from_pat)):
    """语音转写（令牌版，Round49）：iOS 快捷指令等没有登录会话的客户端把录音换成文字，
    再经 POST /api/open/v1/notes 存成笔记。与 /api/ai/transcribe 同一主体、同一每日限额；
    放在开放 API 命名空间下——PAT 的权限面不因此扩到会话端点。
    请求体=音频原始字节；声明类型缺失或为 application/octet-stream 时按文件头识别容器。"""
    return await _transcribe_core(request, user, sniff=True)


def _open_note_target_nb(conn, user_id: str, notebook_id: str = "") -> str:
    nb = conn.execute("SELECT id FROM notebooks WHERE user_id = ? ORDER BY created_at LIMIT 1",
                      (user_id,)).fetchone()
    if notebook_id:
        check = conn.execute("SELECT id FROM notebooks WHERE id = ? AND user_id = ?",
                             (notebook_id, user_id)).fetchone()
        if check:
            return notebook_id
    if nb:
        return nb["id"]
    nid = uuid.uuid4().hex
    conn.execute("INSERT INTO notebooks (id, user_id, name, created_at) VALUES (?,?,?,?)",
                 (nid, user_id, "默认笔记本", now_ms()))
    return nid


@app.post("/api/open/v1/notes")
def open_create(req: OpenNoteCreate, user: dict = Depends(_user_from_pat)):
    pat_nb = _pat_nb_id(user)
    conn = get_db()
    try:
        if pat_nb:
            if req.notebookId and req.notebookId != pat_nb:
                raise HTTPException(status_code=403, detail=PAT_NB_TARGET_MSG)
            if not conn.execute("SELECT id FROM notebooks WHERE id = ? AND user_id = ?",
                                (pat_nb, user["id"])).fetchone():
                raise HTTPException(status_code=403, detail="该令牌授权的笔记本已不存在，请重新生成令牌")
            nb_id = pat_nb
        else:
            nb_id = _open_note_target_nb(conn, user["id"], req.notebookId)
        nid = uuid.uuid4().hex
        ts = now_ms()
        title = req.title or "无标题笔记"
        conn.execute(
            "INSERT INTO notes (id, user_id, notebook_id, title, content, tags, title_edited, created_at, updated_at,"
            " content_source) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (nid, user["id"], nb_id, title, req.content or "",
             json.dumps(req.tags or [], ensure_ascii=False), 1, ts, ts, NOTE_SRC_API),
        )
        _rebuild_links(conn, user["id"], nid, req.content or "")
        log_id = _record_open_write(conn, user, "create", nid, title, nb_id, {}, ts)
        conn.commit()
        note = row_to_note(conn.execute("SELECT * FROM notes WHERE id = ?", (nid,)).fetchone())
    finally:
        conn.close()
    _touch()  # 效率批：SSE 通知（open API 写入与其他设备同样需要实时刷新）
    fire_webhooks_for_user(user["id"], "note.created", note)
    return {"ok": True, "note": note, "writeLogId": log_id}


def _open_saved(conn, note_id: str, user: dict, **extra) -> dict:
    """在写锁内读回本次保存的内容和版本，再提交并通知。不能把下一位写入者的版本交给当前调用方。
    连接随之关闭（调用方的 finally 兜底出错路径；sqlite 重复关闭无害）。"""
    try:
        raw_row = conn.execute("SELECT * FROM notes WHERE id = ? AND user_id = ?",
                               (note_id, user["id"])).fetchone()
        excluded = _is_ai_excluded(raw_row, conn) if raw_row else False
        updated = row_to_note(raw_row)
        conn.commit()
    finally:
        conn.close()
    _touch()
    fire_webhooks_for_user(user["id"], "note.updated", updated)
    return {"ok": True, "note": _open_note_view(updated, excluded=excluded), **extra}


def _check_expected_updated_at(note, conn, expected_updated_at: Optional[int]) -> None:
    """开放 API / MCP 写工具共用的乐观锁校验（CAS，规则 12 唯一收口点）。
    传 expected_updated_at 时：① 先拦截「不参与 AI」的笔记回 404，防冲突探测；
    ② 与当前 updated_at 不符则回 409，不写入、不新增版本快照。省略（None）沿用盲写。"""
    if expected_updated_at is None:
        return
    if _is_ai_excluded(note, conn):
        raise HTTPException(status_code=404, detail="笔记不存在")
    if expected_updated_at != note["updated_at"]:
        raise HTTPException(
            status_code=409,
            detail="笔记已被修改，本次未保存。请重新读取最新内容，合并修改后再提交。",
        )


@app.put("/api/open/v1/notes/{note_id}")
def open_update(note_id: str, req: OpenNoteUpdate, user: dict = Depends(_user_from_pat)):
    conn = get_db()
    try:
        # R6 审计 P2：「读→快照→写」收进同一写锁 + 写语句补 user_id 守卫——
        # 旧实现归属/快照 SELECT 在任何 DML 之前不持锁，并发 sync 合法覆盖后本 UPDATE
        # 无条件顶掉新内容且被覆盖份永不进版本历史（与 sync/revision_restore 同型）。
        _begin_write(conn)
        note = _owned_alive_note(conn, note_id, user["id"])
        _require_pat_nb(user, note["notebook_id"])
        _check_expected_updated_at(note, conn, req.expectedUpdatedAt)
        before = _note_before_snapshot(note)
        if req.content is not None or req.title is not None or req.tags is not None:
            _snapshot_revision_if_changed(conn, note, user["id"])
        new_title = req.title if req.title is not None else note["title"]
        new_content = req.content if req.content is not None else note["content"]
        new_tags = json.dumps(req.tags, ensure_ascii=False) if req.tags is not None else note["tags"]
        # A2：notebookId 传了即移动笔记本（归属必须校验；MCP update_note 的 notebook_id 依赖）
        new_nb = note["notebook_id"]
        if req.notebookId is not None:
            _require_pat_nb(user, req.notebookId, target=True)
            if not conn.execute("SELECT id FROM notebooks WHERE id = ? AND user_id = ?",
                                (req.notebookId, user["id"])).fetchone():
                raise HTTPException(status_code=400, detail="目标笔记本不存在")
            new_nb = req.notebookId
        # Round51：正文或标题真被这次请求改了才记「外部应用」；只动标签/笔记本保留原来源
        content_changed = (new_content != note["content"] or new_title != note["title"])
        src = NOTE_SRC_API if content_changed else note["content_source"]
        next_ts = next_note_timestamp(note)
        c = conn.execute(
            "UPDATE notes SET title = ?, content = ?, tags = ?, notebook_id = ?, updated_at = ?, content_source = ?"
            " WHERE id = ? AND user_id = ?",
            (new_title, new_content, new_tags, new_nb, next_ts, src, note_id, user["id"]),
        )
        if not c.rowcount:
            raise HTTPException(status_code=404, detail="笔记不存在")
        _rebuild_links(conn, user["id"], note_id, new_content)
        log_action = "tag" if (not content_changed and new_nb == note["notebook_id"] and req.tags is not None) else "update"
        log_id = _record_open_write(conn, user, log_action, note_id, new_title, new_nb, before, next_ts)
        return _open_saved(conn, note_id, user, writeLogId=log_id)
    finally:
        conn.close()


@app.get("/api/open/v1/notes/{note_id}/revisions")
def open_revisions(note_id: str, user: dict = Depends(_user_from_pat)):
    """历史版本列表（Round54）：从新到旧，每篇最多保留 REVISIONS_KEEP 版。供外部 AI 先看有哪些版本，
    再用 revert 回到其中一版。"""
    conn = get_db()
    try:
        return {"ok": True, **_revision_list_data(conn, _open_readable_note(conn, note_id, user))}
    finally:
        conn.close()


@app.post("/api/open/v1/notes/{note_id}/replace")
def open_replace(note_id: str, req: OpenNoteReplace, user: dict = Depends(_user_from_pat)):
    """只改一段（Round54）：oldText 在正文里一字不差、且只出现一处，才替换成 newText，其余内容原样保留。
    找不到、或出现多处而没要求全部替换 → 400 并说明原因，笔记不动。"""
    conn = get_db()
    try:
        _begin_write(conn)
        # 「不参与 AI」的笔记当作不存在：只改一段得先读原文才能匹配，不能让它成为读出正文的旁门
        note = _open_readable_note(conn, note_id, user)
        _check_expected_updated_at(note, conn, req.expectedUpdatedAt)
        before = _note_before_snapshot(note)
        try:
            new_content, count = note_edit.plan_replace(note["content"] or "", req.oldText, req.newText, req.replaceAll)
        except note_edit.ReplaceError as e:
            raise HTTPException(status_code=400, detail=str(e))
        written_ts = _overwrite_note(conn, note, user["id"], content=new_content, source=NOTE_SRC_API)
        log_id = _record_open_write(conn, user, "replace", note_id, note["title"], note["notebook_id"], before, written_ts)
        return _open_saved(conn, note_id, user, replaced=count, writeLogId=log_id)
    finally:
        conn.close()


@app.post("/api/open/v1/notes/{note_id}/append")
def open_append(note_id: str, req: OpenNoteAppend, user: dict = Depends(_user_from_pat)):
    """在末尾追加一段（Round54）：服务端一步完成，不再「读全文再整篇写回」——期间的别处修改不会被盖掉。
    「不参与 AI」的笔记照常可以盲写（快捷指令往私密笔记里记），回包不带回标题正文。"""
    conn = get_db()
    try:
        _begin_write(conn)
        note = _owned_alive_note(conn, note_id, user["id"])
        _require_pat_nb(user, note["notebook_id"])
        _check_expected_updated_at(note, conn, req.expectedUpdatedAt)
        before = _note_before_snapshot(note)
        try:
            new_content = note_edit.plan_append(note["content"], req.text)
        except note_edit.ReplaceError as e:
            raise HTTPException(status_code=400, detail=str(e))
        written_ts = _overwrite_note(conn, note, user["id"], content=new_content, source=NOTE_SRC_API)
        log_id = _record_open_write(conn, user, "append", note_id, note["title"], note["notebook_id"], before, written_ts)
        return _open_saved(conn, note_id, user, writeLogId=log_id)
    finally:
        conn.close()


@app.post("/api/open/v1/notes/{note_id}/revert")
def open_revert(note_id: str, req: OpenNoteRevert, user: dict = Depends(_user_from_pat)):
    """回到历史版本（Round54）：revisionId 不传 = 回到上一版。恢复前先把当前内容留一版——恢复本身可以撤销。
    与会话端「历史版本 → 恢复」同一实现（_revision_restore）。"""
    conn = get_db()
    try:
        _begin_write(conn)
        note = _open_readable_note(conn, note_id, user)
        _check_expected_updated_at(note, conn, req.expectedUpdatedAt)
        before = _note_before_snapshot(note)
        rev = _revision_restore(conn, note, req.revisionId, user["id"])
        after_row = conn.execute("SELECT title, notebook_id, updated_at FROM notes WHERE id = ?", (note_id,)).fetchone()
        log_id = _record_open_write(
            conn, user, "revert", note_id,
            after_row["title"] if after_row else note["title"],
            after_row["notebook_id"] if after_row else note["notebook_id"],
            before, after_row["updated_at"] if after_row else None,
        )
        return _open_saved(conn, note_id, user, writeLogId=log_id,
                           restored={"id": rev["id"], "title": rev["title"], "createdAt": rev["created_at"]})
    finally:
        conn.close()


@app.delete("/api/open/v1/notes/{note_id}")
def open_delete(note_id: str, expected_updated_at: Optional[int] = None,
                expectedUpdatedAt: Optional[int] = None,
                user: dict = Depends(_user_from_pat)):
    conn = get_db()
    try:
        _begin_write(conn)
        note = _owned_alive_note(conn, note_id, user["id"])
        _require_pat_nb(user, note["notebook_id"])
        expected = expected_updated_at if expected_updated_at is not None else expectedUpdatedAt
        _check_expected_updated_at(note, conn, expected)
        before = _note_before_snapshot(note)
        # R6 审计 P2：补 user_id 守卫（与 restore/update 同批收口）
        c = conn.execute(
            "UPDATE notes SET deleted_at = ? WHERE id = ? AND user_id = ?", (now_ms(), note_id, user["id"])
        )
        if not c.rowcount:
            raise HTTPException(status_code=404, detail="笔记不存在")
        log_id = _record_open_write(conn, user, "delete", note_id, note["title"], note["notebook_id"], before, None)
        conn.commit()
    finally:
        conn.close()
    _touch()
    fire_webhooks_for_user(user["id"], "note.deleted", row_to_note(note))
    return {"ok": True, "writeLogId": log_id}


@app.post("/api/open/v1/notes/{note_id}/restore")
def open_restore(note_id: str, user: dict = Depends(_user_from_pat)):
    """回收站恢复（PAT 通道，A2）——与 open_delete 对称：delete_note 进回收站，
    restore_note 出来（AI 误删可即时撤销）。实现与会话侧同一单一数据源 _restore_trashed_note。"""
    conn = get_db()
    try:
        _begin_write(conn)
        trashed = conn.execute(
            "SELECT * FROM notes WHERE id = ? AND user_id = ? AND deleted_at IS NOT NULL",
            (note_id, user["id"]),
        ).fetchone()
        if not trashed:
            raise HTTPException(status_code=404, detail="回收站中没有这篇笔记")
        _require_pat_nb(user, trashed["notebook_id"])
        note = _restore_trashed_note(conn, note_id, user["id"])
        excluded = _is_ai_excluded(note, conn)
        log_id = _record_open_write(conn, user, "restore", note_id, note["title"], note["notebookId"], {}, note["updatedAt"])
        conn.commit()
    finally:
        conn.close()
    _touch()
    return {"ok": True, "note": _open_note_view(note, excluded=excluded), "writeLogId": log_id}


@app.get("/api/open/v1/write-log")
def open_write_log_list(limit: int = 50, user: dict = Depends(_user_from_pat)):
    """开放 API：查看本令牌可见范围的最近外部/MCP 写操作日志。"""
    return _list_open_write_log(user, limit)


@app.post("/api/open/v1/write-log/{log_id}/undo")
def open_write_log_undo(log_id: str, req: OpenWriteUndoRequest = OpenWriteUndoRequest(),
                        user: dict = Depends(_user_from_pat)):
    """开放 API：一键撤销一条外部/MCP 写操作（遵守只读与笔记本范围限制）。"""
    return _undo_open_write(user, log_id, force=bool(req.force))


# ---------- 管理员 MCP 工具开关（Round65：逐个停用/启用，列表隐藏 + 调用拦截单一收口） ----------

class McpToolsPatch(BaseModel):
    disabled: list[str]


@app.get("/api/admin/mcp/tools")
def admin_mcp_tools_get(user: dict = Depends(get_current_user)):
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可管理 MCP 工具开关")
    import mcp_tools
    mcp_tools.register_tools(mcp_tools.MCPServer("_probe"), lambda _ctx: None)
    disabled = set(CFG.get("mcp_disabled_tools") or [])
    items = [
        {**meta, "enabled": meta["name"] not in disabled}
        for meta in mcp_tools.describe_tools()
    ]
    return {"ok": True, "items": items, "disabled": sorted(disabled)}


@app.put("/api/admin/mcp/tools")
def admin_mcp_tools_put(req: McpToolsPatch, request: Request, user: dict = Depends(get_current_user)):
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可管理 MCP 工具开关")
    import mcp_tools
    valid = set(mcp_tools.TOOL_NAMES)
    bad = [x for x in req.disabled if x not in valid]
    if bad:
        raise HTTPException(status_code=400, detail=f"未知 MCP 工具：{', '.join(bad)}")
    cleaned = sorted(set(req.disabled))
    with AI_CFG_LOCK:
        _write_top_level_scalar("mcp_disabled_tools", json.dumps(cleaned, ensure_ascii=False))
        CFG["mcp_disabled_tools"] = cleaned
    conn = get_db()
    try:
        audit(conn, user, "mcp.tools.update", "mcp", "", f"disabled={len(cleaned)}")
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "disabled": cleaned}


# ---------- 远程 MCP（/mcp，2026-11-30）：官方 SDK 进程内，HTTP 层见 mcp_http.py ----------
# MCP 客户端直接连 http(s)://<简记地址>/mcp：令牌与开放 API 走同一个校验（_user_from_token），
# 工具与本地接入（mcp_server.py）共用同一份实现（mcp_tools.py），这里直接调上面的开放 API 函数。
# SDK 没装时 attach 只记一条告警，其余功能照常。
import mcp_http
MCP_MOUNTED = mcp_http.attach(
    app, token_from_headers=_access_token_from_headers, user_from_token=_user_from_token,
    api_of=mcp_http.in_process_api_of(sys.modules[__name__]), version=APP_VERSION,
    is_readonly=_pat_is_readonly,
    disabled_tools=lambda: set(CFG.get("mcp_disabled_tools") or ()),
    skill_text=lambda: _skill_text())


# ---------- Webhook（笔记增/改/删时 POST 通知，HMAC 签名） ----------

class WebhookUpdate(BaseModel):
    url: str = ""  # 空 = 清除


@app.get("/api/webhook")
def webhook_get(user: dict = Depends(get_current_user)):
    conn = get_db()
    try:
        row = conn.execute("SELECT url, secret FROM webhooks WHERE user_id = ?", (user["id"],)).fetchone()
        return {"ok": True, "url": row["url"] if row else "", "hasSecret": bool(row and row["secret"])}
    finally:
        conn.close()


@app.put("/api/webhook")
def webhook_put(req: WebhookUpdate, user: dict = Depends(get_current_user)):
    url = req.url.strip()
    if url and not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Webhook 地址必须以 http(s):// 开头")
    if url and not _lp_url_is_safe(url, allow_private_lan=True):
        # 保存时预检给即时反馈（投递时 _safe_fetch 每跳还会再查一道）。
        # 拦回环 127.*/::1 与链路本地 169.254.*（云元数据）；局域网网段放行（审计 #6）。
        raise HTTPException(status_code=400, detail="Webhook 地址不可用（禁回环/链路本地地址）")
    conn = get_db()
    created_secret = ""
    try:
        if url:
            row = conn.execute("SELECT secret FROM webhooks WHERE user_id = ?", (user["id"],)).fetchone()
            if row and row["secret"]:
                secret = row["secret"]
            else:
                secret = secrets.token_hex(16)
                created_secret = secret
            conn.execute(
                "INSERT INTO webhooks (user_id, url, secret, updated_at) VALUES (?,?,?,?)"
                " ON CONFLICT(user_id) DO UPDATE SET url = excluded.url, updated_at = excluded.updated_at",
                (user["id"], url, secret, now_ms()),
            )
        else:
            conn.execute("DELETE FROM webhooks WHERE user_id = ?", (user["id"],))
        audit(conn, user, "webhook.save", "webhook", user["id"], url or "(清除)")
        conn.commit()
    finally:
        conn.close()
    # 明文仅在首次生成时返回一次；库中已有密钥永不回显。
    return {"ok": True, "secret": created_secret or None,
            "secretShownOnce": bool(created_secret)}


@app.post("/api/webhook/test")
def webhook_test(user: dict = Depends(get_current_user)):
    sent = fire_webhooks_for_user(user["id"], "test", {"title": "（测试通知）", "tags": [], "updatedAt": now_ms()})
    if not sent:
        raise HTTPException(status_code=400, detail="尚未配置 Webhook 地址：请先填写并保存，再发送测试")
    return {"ok": True, "msg": f"测试通知已发出（异步投递，结果见 data/webhook.log）"}


# 阶段2：Webhook 投递失败指数退避重试（秒）。重试期间写 RETRY 日志；三次仍失败才落最终 FAIL。
WEBHOOK_RETRY_DELAYS = (30, 120, 600)

# 审计 R5-B4：Webhook 派发从「每事件裸开线程 + 每次重试再裸开 Timer」改为**有界队列 +
# 固定 worker + 单个重试调度线程**。旧写法在批量导入时一个事件一个线程、各自开库连接打上游，
# 几百篇笔记瞬间起几百线程 = 线程风暴；且 Timer 链每跳又是一个新线程。
# 刻意不复用 AI 的 _BG_QUEUE：那条队列跑的是内存态 AI 调用，webhook 每次最多阻塞 8s（HTTP
# 超时），混用会让慢 webhook 把整条 AI 增强队列拖死；所以给派发单独一条有界队列。
# 代价如实说明：常驻线程数 = WEBHOOK_WORKERS + 1 调度线程，进程退出时仍在队列/堆里的
# 在投事件会丢（与 daemon 线程一致的尽力而为语义）；崩溃本就无持久化队列，此处不做磁盘队列。
WEBHOOK_WORKERS = 4
_WEBHOOK_QUEUE: "queue.Queue" = queue.Queue(maxsize=2000)   # (url, secret, body, event, user_id, attempt)
_WEBHOOK_DELAY: list = []                                    # 重试堆：(due_ms, seq, item)
_WEBHOOK_DELAY_LOCK = threading.Condition()
_webhook_seq = itertools.count()


def _webhook_log(event: str, mark: str, url: str, detail: str) -> None:
    try:
        logp = DATA_DIR / "webhook.log"
        with open(logp, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now().isoformat()} {event} {url} {mark} {detail[:200]}\n")
    except Exception:
        pass  # 连日志都写不进时放弃（投递是尽力而为，不影响主流程）


def _webhook_enqueue(item) -> None:
    """把一次投递（首发或到期重试）放入有界队列；满则丢弃并留痕——绝不为反压而阻塞。"""
    try:
        _WEBHOOK_QUEUE.put_nowait(item)
    except queue.Full:
        _webhook_log(item[3], "DROP", item[0], "派发队列已满，丢弃本次通知（不反压保存）")


def _webhook_deliver(url: str, secret: str, body: bytes, event: str, user_id: str, attempt: int):
    """worker 里执行一次投递。失败需要重试 → 只把 (due, item) 压进延迟堆并唤醒调度线程，
    worker 自身绝不 sleep（否则长退避会占满固定线程池）。"""
    try:
        # 投递前重查配置：用户已删除/更换 webhook 就弃投旧地址
        chk = get_db()
        try:
            cur = chk.execute("SELECT url FROM webhooks WHERE user_id = ?", (user_id,)).fetchone()
        finally:
            chk.close()
        if not cur or cur["url"] != url:
            _webhook_log(event, "SKIP", url, "配置已变更/删除，放弃本次投递")
            return
        sig = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        # _safe_fetch：SSRF 逐跳复检 + DNS 重绑复检（拦回环/链路本地/云元数据，放行局域网），30x 手动跟随
        with _safe_fetch(url, data=body, method="POST", timeout=8, allow_private_lan=True,
                         headers={"Content-Type": "application/json",
                                  "X-Jianji-Signature": "sha256=" + sig}) as resp:
            resp.read(1024)
        if attempt:
            _webhook_log(event, "OK-RETRY", url, f"第 {attempt + 1} 次尝试成功")
    except ValueError as e:
        _webhook_log(event, "FAIL", url, str(e))  # 目标不安全属终局失败，重试无意义
    except Exception as e:
        if attempt < len(WEBHOOK_RETRY_DELAYS):
            delay = WEBHOOK_RETRY_DELAYS[attempt]
            _webhook_log(event, "RETRY", url, f"第 {attempt + 1} 次失败，{delay}s 后重试：{e}")
            with _WEBHOOK_DELAY_LOCK:
                heapq.heappush(_WEBHOOK_DELAY, (now_ms() + int(delay * 1000),
                                                next(_webhook_seq),
                                                (url, secret, body, event, user_id, attempt + 1)))
                _WEBHOOK_DELAY_LOCK.notify()
        else:
            _webhook_log(event, "FAIL", url, f"重试 {attempt} 次后仍失败：{e}")


def _webhook_worker_loop():
    while True:
        # 每轮先绑定队列实例：get 与 task_done 必须落在同一个对象上（R6 审计）。
        q = _WEBHOOK_QUEUE
        try:
            url, secret, body, event, user_id, attempt = q.get()
            try:
                _webhook_deliver(url, secret, body, event, user_id, attempt)
            except Exception as e:
                _webhook_log(event, "FAIL", url, f"worker 未预期异常：{e!r}")
            finally:
                q.task_done()
        except Exception:
            # R6 兜底：取件/task_done 自身的异常不得杀死 worker——线程一死 webhook
            # 派发就静默停摆到下次重启（实测 CPython 3.13+ 的 Queue 计数重构在
            # 高并发小队列下可让 task_done 误判 "called too many times"，测试套件
            # 两轮复现）。短暂退避防忙旋；deliver 的业务异常已在内层接住。
            time.sleep(0.05)


def _webhook_dispatcher_loop():
    """单线程：到点把延迟堆里到期的重试放回工作队列。线程数与并发投递、重试链长度无关。"""
    while True:
        try:
            with _WEBHOOK_DELAY_LOCK:
                now = now_ms()
                while _WEBHOOK_DELAY and _WEBHOOK_DELAY[0][0] <= now:
                    _webhook_enqueue(heapq.heappop(_WEBHOOK_DELAY)[2])
                wait = 1.0
                if _WEBHOOK_DELAY:
                    wait = max(0.0, (_WEBHOOK_DELAY[0][0] - now_ms()) / 1000.0)
                _WEBHOOK_DELAY_LOCK.wait(wait)
        except Exception as e:
            # R6 兜底（审计车道6 P3）：调度线程同样不允许裸奔死亡——重试链停在堆里
            # 的表现为「重试永远不来」，比崩溃更隐蔽。
            LOGGER.warning("webhook 重试调度线程异常（已恢复运行）：%r", e)
            time.sleep(0.5)


for _i in range(WEBHOOK_WORKERS):
    threading.Thread(target=_webhook_worker_loop, daemon=True, name=f"webhook-worker-{_i}").start()
threading.Thread(target=_webhook_dispatcher_loop, daemon=True, name="webhook-dispatcher").start()


def fire_webhooks_for_user(user_id: str, event: str, note: dict) -> int:
    """向该用户配置的 Webhook 异步投递事件（有界队列 + 固定 worker，失败指数退避重试，绝不阻塞保存）。

    返回已排队的目标数：0 表示该用户没配 Webhook。调用方（/api/webhook/test）要用它
    区分「已发出」与「根本没配置」——否则用户点了测试只看到成功话术，失败却只写在
    data/webhook.log 里，违反「反馈必须和触发在同一可见性域」。"""
    conn = get_db()
    try:
        rows = conn.execute("SELECT url, secret FROM webhooks WHERE user_id = ?", (user_id,)).fetchall()
    finally:
        conn.close()
    if not rows:
        return 0
    body = json.dumps({
        "event": event,
        "note": {"id": note.get("id"), "title": note.get("title"),
                 "tags": note.get("tags", []), "updatedAt": note.get("updatedAt")},
    }, ensure_ascii=False).encode("utf-8")
    for r in rows:
        _webhook_enqueue((str(r["url"]), str(r["secret"] or ""), body, event, user_id, 0))
    return len(rows)


# 2026-09-20 移除 POST /api/bootstrap（旧 localStorage 一次性迁移）：历史使命已完成，
# 正库早已多用户化；该端点只在空库可用，留着只增加攻击面。需要重建环境时用
# register + POST /api/notes/sync 搭 fixture（见 tests/test_api.py TestZ_BootstrapAndBridge）。


# ==================== 效率批：AI 自动周报（2026-09-20） ====================

def _week_key(d: datetime.datetime | None = None) -> str:
    """ISO 周键，如 2026-W38。既做去重主键也进笔记标题。"""
    d = d or datetime.datetime.now()
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def _week_start_ms(d: datetime.datetime | None = None) -> int:
    """本周周一 00:00 的毫秒时间戳。"""
    d = d or datetime.datetime.now()
    monday = d - datetime.timedelta(days=d.weekday())
    return int(datetime.datetime(monday.year, monday.month, monday.day).timestamp() * 1000)


def _md_brief(content: str, limit: int = 90) -> str:
    """笔记内容压成一行纯文本（去 Markdown 标记 + 截断），供周报提示词聚合。"""
    s = re.sub(r"[#>*`~\[\]()!|-]", "", str(content or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


WEEKLY_REPORT_MAX_NOTES = 100
WEEKLY_REPORT_MAX_DIGEST_CHARS = 16000


def _generate_weekly_report(conn, user: dict, now: datetime.datetime | None = None):
    """给单个用户生成本次触发所属的 AI 周报笔记。

    聚合窗口 = 上周一 00:00 → 触发时刻：周一早上触发时恰好覆盖整个上一自然周；
    若拖到周内晚些时候才补跑，多算的只是本周初的少量更新，可接受。
    幂等：weekly_reports 已有 (week, user) 行即跳过。返回生成的笔记 dict；无事可做返回 None。
    """
    now = now or datetime.datetime.now()
    wk = _week_key(now)
    if conn.execute("SELECT 1 FROM weekly_reports WHERE week = ? AND user_id = ?",
                    (wk, user["id"])).fetchone():
        return None
    start = _week_start_ms(now) - 7 * 24 * 3600 * 1000  # 上周一 00:00
    rows = conn.execute(
        "SELECT title, content, ai_summary, updated_at FROM notes"
        f" WHERE user_id = ? AND deleted_at IS NULL AND {_ai_visible_sql()}"  # Round51/63：不参与 AI 的笔记/笔记本不纳入
        " AND updated_at >= ? AND updated_at <= ?"
        " AND id NOT IN (SELECT note_id FROM weekly_reports WHERE user_id = ?)"
        " ORDER BY updated_at DESC LIMIT ?",
        (user["id"], start, int(now.timestamp() * 1000), user["id"], WEEKLY_REPORT_MAX_NOTES),
    ).fetchall()
    if not rows:
        return None
    lines = []
    for r in rows:
        d = datetime.datetime.fromtimestamp(r["updated_at"] / 1000).strftime("%m-%d")
        brief = (r["ai_summary"] or _md_brief(r["content"]))[:90]
        line = f"- {r['title']}（{d} 更新）：{brief}"
        if sum(len(x) + 1 for x in lines) + len(line) > WEEKLY_REPORT_MAX_DIGEST_CHARS:
            break
        lines.append(line)
    digest = "\n".join(lines)
    if not digest:
        return None
    cfg = _chat_cfg_for(user["id"])
    if not _chat_ready(cfg):
        return None  # 本人生效上游（个人或全局）不可用：本周跳过，不报错
    prompt = (
        "下面是用户本周更新的笔记清单（标题 + 摘要/开头）。请写一篇中文周报 Markdown，"
        "结构固定为：## 本周概览（2-3 句总览）→ ## 主要内容（按主题归纳，引用笔记标题）→ "
        "## 待办与想法（仅当笔记里明确出现待办/计划线索时列，没有则写「本周笔记中未发现明确待办」）。"
        "只依据清单内容归纳，不要编造。\n\n" + digest
    )
    payload = {
        "model": cfg["model"],
        "stream": False,
        "temperature": 0.3,
        "max_tokens": 1500,
        "messages": [
            {"role": "system", "content": _ai_with_instructions(
                "你是用户的笔记周报助手，输出简洁实用的 Markdown 周报。", _ai_instructions_for(user["id"]))},
            {"role": "user", "content": prompt},
        ],
    }
    # 定时任务也必须走全局并发闸和每日额度；繁忙/额度满时留给下一轮重试。
    if not _AI_SEM.acquire(blocking=False):
        return None
    receipt = _AiCharge(user["id"])
    try:
        if not _ai_try_count_usage_quiet(conn, user["id"], receipt=receipt):
            return None
        with _ai_stream_upstream(cfg, payload) as resp:
            obj = json.loads(resp.read().decode("utf-8", "replace"))
        try:
            report_md = str(obj["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError) as e:
            raise RuntimeError(f"周报上游返回结构异常：{e}")
        if not report_md:
            raise RuntimeError("周报上游未返回正文")

        # 归档笔记本「周报」：没有就自动建（与其他自动落点策略一致）
        nb = conn.execute("SELECT id FROM notebooks WHERE user_id = ? AND name = '周报'",
                          (user["id"],)).fetchone()
        if nb:
            nb_id = nb["id"]
        else:
            nb_id = uuid.uuid4().hex
            conn.execute("INSERT INTO notebooks (id, user_id, name, created_at) VALUES (?,?,?,?)",
                         (nb_id, user["id"], "周报", now_ms()))
        title = f"周报 {wk}"
        nid = uuid.uuid4().hex
        ts = now_ms()
        conn.execute(
            "INSERT INTO notes (id, user_id, notebook_id, title, content, tags, title_edited, created_at, updated_at,"
            " content_source) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (nid, user["id"], nb_id, title, report_md,
             json.dumps(["周报"], ensure_ascii=False), 1, ts, ts, NOTE_SRC_AI),
        )
        _rebuild_links(conn, user["id"], nid, report_md)
        conn.execute("INSERT INTO weekly_reports (week, user_id, note_id, created_at) VALUES (?,?,?,?)",
                     (wk, user["id"], nid, ts))
        conn.commit()
        receipt.day = None
        return row_to_note(conn.execute("SELECT * FROM notes WHERE id = ?", (nid,)).fetchone())
    except Exception:
        conn.rollback()
        receipt.refund(conn)
        raise
    finally:
        _AI_SEM.release()


def _weekly_reports_tick(now: datetime.datetime | None = None):
    """定时器单轮：到点则为每个有更新的用户生成周报。任何异常只影响本轮，不杀线程。"""
    now = now or datetime.datetime.now()
    cfg = ai_cfg()
    # enabled 是全局总开关；chat-ready 判定下放到每用户（Round45：个人配置可独立于
    # 全局可用——全局没配但自带 Key 的用户也要能收到周报）
    if not cfg.get("weekly_report_enabled"):
        return
    if now.weekday() != int(cfg.get("weekly_report_day", 0) or 0):
        return
    if now.hour < int(cfg.get("weekly_report_hour", 8) or 0):
        return
    conn = get_db()
    try:
        users = conn.execute("SELECT * FROM users WHERE COALESCE(status, 'active') = 'active'").fetchall()
    finally:
        conn.close()
    for row in users:
        user = row_to_user(row)
        try:
            conn = get_db()
            try:
                note = _generate_weekly_report(conn, user, now)
            finally:
                conn.close()
            if note:
                _touch()
                fire_webhooks_for_user(user["id"], "note.created", note)
        except Exception as e:
            # 单用户失败（如 AI 服务抖动）不影响其他用户；下一轮幂等重试。
            # 必须留痕——旧代码 except: continue 全静默，AI 抖动一整周都无人发现（审计 #24）
            try:
                logp = DATA_DIR / "weekly-report.log"
                with open(logp, "a", encoding="utf-8") as f:
                    f.write(f"{datetime.datetime.now().isoformat()} {user.get('name', '?')} 周报生成失败：{str(e)[:200]}\n")
            except Exception:
                pass
            continue


def _start_weekly_reports():
    """每 30 分钟醒一次：到配置的星期+小时后触发（服务当天晚开也能补上；错过整天则等下周）。"""
    def loop():
        while True:
            time.sleep(1800)
            try:
                _weekly_reports_tick()
            except Exception as e:
                _quiet_log(f"周报轮询 tick 失败：{e!r}")
    threading.Thread(target=loop, daemon=True, name="weekly-reporter").start()


_start_weekly_reports()

# Round62：挂载 AI 定时任务接口与后台调度线程（复用主应用鉴权与 lifespan 优雅退出）。
ai_tasks.attach(app, sys.modules[__name__], start_scheduler=True)
# Round61：挂载管理员整实例备份与迁移网页接口（仅管理员可访问，不原位覆盖恢复）。
instance_backup_api.attach(app, sys.modules[__name__])


# ==================== 静态前端挂载（M1b 单服务） ====================
# 目录根写死 frontend/（继承 frontend_server.py 的 P0 教训：绝不能指到项目根，
# 那会把 backend/data.db、config.yaml、.git/ 挂上 HTTP）。目录缺失拒绝启动。
FRONTEND_DIR = (RES_DIR / "frontend") if FROZEN else (APP_DIR.parent / "frontend")
if not FRONTEND_DIR.is_dir():
    raise RuntimeError(f"找不到前端目录 {FRONTEND_DIR}，拒绝启动（防止误挂项目根）")

# ==================== 技能包（Round54）====================
# 给 AI 客户端的「简记使用说明」只有一份文件：frontend/skills/jianji/SKILL.md。
#   · 应用作为静态文件直接提供 /skills/jianji/SKILL.md（前端目录整体打包，三条分发渠道都不用改）；
#   · /skills/jianji.zip 现场打包成「jianji/SKILL.md」——Claude 网页版/桌面版上传技能包要求文件夹名等于技能名；
#   · MCP 资源 skill://jianji/SKILL.md 读的也是它（mcp_tools.build_server）。
SKILL_NAME = "jianji"
SKILL_FILE = FRONTEND_DIR / "skills" / SKILL_NAME / "SKILL.md"


def _skill_text() -> str:
    """技能说明全文（含开头的 name / description）。文件缺失回空串——不让一份说明文件拖垮 MCP。"""
    try:
        return SKILL_FILE.read_text(encoding="utf-8-sig")
    except OSError:
        return ""


@app.get("/skills/jianji.zip")
def skill_zip():
    """下载技能包（zip 里是 jianji/SKILL.md）。公开的说明文件，不需要登录。"""
    text = _skill_text()
    if not text:
        raise HTTPException(status_code=404, detail="技能包不存在")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{SKILL_NAME}/SKILL.md", text)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="jianji.zip"',
                             "Cache-Control": "no-cache"})

app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")


def uvicorn_launch_options() -> dict:
    """uvicorn.run 的固定启动参数——生产入口与守卫测试共用这一份（改这里两处同时生效）。

    proxy_headers=False（2026-12-24 安全更正）：uvicorn 自带的代理头处理默认是「直连来源是
    127.0.0.1 就采信 X-Forwarded-For / X-Forwarded-Proto」，而且在本文件的 client_ip / _is_https
    之前就把 request.client 和 scheme 改掉了——安全专项 #8（2026-11-24）「XFF 只信登记过的反代」
    因此在真实服务上从未生效：经本机隧道 / 端口转发暴露时，直连来源正是回环，伪造 XFF 即可无限
    轮换「来源 IP」绕过登录锁定（当时只用 ASGI 测试客户端验证，不经过 uvicorn，没发现）。
    关掉之后，来源与协议只由本文件按 trusted_proxy 判定，docs/https.md 写的行为才真正落地：
    已登记的反代照常采信；没登记的同机反代，所有用户都记成 127.0.0.1（日志会提示登记）。"""
    return {"proxy_headers": False}


def _cli_entry() -> int:
    """exe 多合一子命令（装机后机器上没有 Python，应急工具必须跟着 exe 走）：
      jianji.exe                 启动服务（默认）
      jianji.exe --backup        手动跑一次每日备份（含离机同步）
      jianji.exe --reset-password --user 名字 --pass 新密码   应急改密直改库
      jianji.exe --set-listen-host 127.0.0.1|0.0.0.0          安装器配置监听范围
    """
    args = sys.argv[1:]
    if args and args[0] == "--backup":
        import backup_db
        return backup_db.main(db_path=DB_PATH,
                              out_dir=DATA_DIR / "backup", log_path=DATA_DIR / "backup.log",
                              cfg_path=CONFIG_PATH)
    if args and args[0] == "--reset-password":
        import reset_password
        return reset_password.main(args[1:])
    if args and args[0] == "--set-listen-host":
        if len(args) != 2:
            _boot_log("配置监听地址失败：缺少或多余参数")
            return 2
        try:
            _set_listen_host(args[1])
        except (OSError, ValueError) as e:
            _boot_log(f"配置监听地址失败：{type(e).__name__}: {e}")
            return 2
        _boot_log(f"监听地址已配置为 {args[1]}")
        return 0
    host = str(CFG.get("host") or "0.0.0.0")
    try:
        import uvicorn
        _boot_log(f"启动 {host}:{CFG['port']}（frozen={FROZEN}，APP_DIR={APP_DIR}）")
        kwargs = uvicorn_launch_options()
        if FROZEN or sys.stdout is None or sys.stderr is None:
            # windowed exe 与 watchdog 的 pythonw 都没有控制台：uvicorn 默认 log_config
            # 探测 stdout/stderr.isatty 会因 None 直接退出。跳过控制台 formatter，日志落 server.log。
            import logging
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            logging.basicConfig(
                level=logging.INFO, filename=str(DATA_DIR / "server.log"),
                format="%(asctime)s %(levelname)s %(name)s: %(message)s")
            kwargs["log_config"] = None
            kwargs["access_log"] = False  # 逐请求访问日志不落盘（server.log 只留启动/告警，防膨胀）
        # 请求停顿超时（2026-12-12）：连上后一直不发、或请求发一半停住的连接，30 秒后断开。
        # uvicorn 自身没有这个选项；说明见 server_guard.py。
        # 优雅停机（2026-12-20）：收到 SIGTERM 时先立即唤醒活跃 SSE 长连接，其余在途写请求最多等 5s 完成。
        GRACEFUL_SHUTDOWN_TIMEOUT_SEC = 5
        _reset_sse_shutdown()
        server_guard.on_shutdown(_signal_sse_shutdown)
        kwargs["http"] = server_guard.stall_guarded()
        kwargs["timeout_graceful_shutdown"] = GRACEFUL_SHUTDOWN_TIMEOUT_SEC
        uvicorn.run(app, host=host, port=CFG["port"], **kwargs)
    except OSError as e:
        # 端口被占等：写日志再退，双击没反应时用户/客服有处可查
        _boot_log(f"启动失败：{type(e).__name__}: {e}")
        raise SystemExit(1)
    except Exception as e:
        import traceback
        _boot_log(f"异常退出：{type(e).__name__}: {e}\n{traceback.format_exc()}")
        raise
    return 0


if __name__ == "__main__":
    sys.exit(_cli_entry())
