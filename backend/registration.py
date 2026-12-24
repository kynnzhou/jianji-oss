# -*- coding: utf-8 -*-
"""注册方式的规则与落库——纯逻辑，不碰请求对象，也不 import main（便于无环境测试）。

三档注册方式（registration_mode，存在 config.yaml 顶层，管理控制台可切，默认 invite）：
  invite   仅邀请：非空库只认管理员发的邀请链接，或由管理员建号（Round68 之前的老行为）
  approve  需管理员审核：任何人都能提交申请（用户名 + 密码 + 验证码 + 一句说明），
           进入待审核列表；管理员通过后账号即建好，申请人用申请时设的密码登录
  open     自由注册：任何人填用户名 + 密码 + 验证码后直接建号
三档共同不变的部分：空库的第一位注册者直接成为管理员；管理员建号与邀请链接注册不需要验证码。

防刷的频率限制沿用登录失败锁定的口径（落库、按窗口内最早一次锚定、锁定期内不顺延），
但记在单独的表里——login_attempts 的「每 IP」统计不分动作，混进去会让注册次数吃掉登录的额度。
"""
from __future__ import annotations

import re

MODES = ("invite", "approve", "open")
DEFAULT_MODE = "invite"

WINDOW_MS = 10 * 60 * 1000          # 与登录失败锁定同一个窗口
KIND_REGISTER = "register"
KIND_CAPTCHA = "captcha"
# 注册：每个来源地址 10 次 / 10 分钟，本机与局域网来源放宽到 30；全服务器合计 100 次。
# 邀请链接、首位管理员注册也计入（都还没登录）——内网一次给几十个人开通也够用。
REG_MAX_PER_IP_PUBLIC = 10
REG_MAX_PER_IP_TRUSTED = 30
REG_MAX_TOTAL = 100
# 取验证码：每来源 30 次、全服务器 300 次 / 10 分钟（出图约 10ms CPU，封顶防被刷）
CAPTCHA_MAX_PER_IP = 30
CAPTCHA_MAX_TOTAL = 300

PENDING_CAP = 100                   # 待审核上限：满了暂时拒收新申请（先消化队列）
PENDING_TTL_MS = 7 * 24 * 3600 * 1000      # 申请 7 天没人处理自动过期
REJECTED_TTL_MS = 7 * 24 * 3600 * 1000     # 被拒的申请留 7 天：申请人登录时能看到「未通过 + 原因」
NOTE_MAX = 200                      # 申请说明字数上限
REASON_MAX = 200                    # 拒绝原因字数上限
THROTTLE_RETAIN_MS = 24 * 3600 * 1000       # 频率记录只看 10 分钟窗口，留一天足够排查

_STATUS_PENDING = "pending"
_STATUS_REJECTED = "rejected"

_WS_RE = re.compile(r"\s+")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def normalize_mode(raw) -> str:
    """配置或请求里的注册方式 → 三档之一；认不出一律回到「仅邀请」（最严的那档）。"""
    value = str(raw or "").strip().lower()
    return value if value in MODES else DEFAULT_MODE


def clean_text(raw, limit: int) -> str:
    """申请说明 / 拒绝原因的规整：空白（含换行）折叠成单空格、去控制字符、截断。
    先折叠再去控制字符——反过来会把换行直接删掉，英文单词会粘在一起。"""
    text = _CTRL_RE.sub("", _WS_RE.sub(" ", str(raw or ""))).strip()
    return text[:limit]


def public_policy(mode: str, has_users: bool) -> dict:
    """登录页要的三件事：现在是哪一档、库里有没有账号、这次注册要不要验证码。

    hasUsers 与 /api/health 回的是同一个已公开的事实（Android 连服务器前就在读它）——登录页要靠它区分
    「新装实例建第一个管理员」和「已有账号、只接受邀请」两种情形，免得多取一次接口。
    空库永远不需要验证码——第一位注册者就是管理员本人。"""
    mode = normalize_mode(mode)
    return {"mode": mode, "hasUsers": bool(has_users), "captcha": mode != "invite" and bool(has_users)}


def install_schema(conn) -> None:
    """建表（幂等）。registration_requests 每个用户名最多一行：新的申请覆盖旧的
    （待审核的 / 被拒的都覆盖）；审核通过时这一行搬进 users 并删除。"""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS registration_requests ("
        " id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, pass_hash TEXT NOT NULL, salt TEXT DEFAULT '',"
        " note TEXT DEFAULT '', ip TEXT DEFAULT '', created_at INTEGER NOT NULL, expires_at INTEGER,"
        " status TEXT NOT NULL DEFAULT 'pending', decided_at INTEGER, decided_by TEXT, reason TEXT DEFAULT '')"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS throttle_attempts ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, client_ip TEXT NOT NULL,"
        " created_at INTEGER NOT NULL)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_throttle_attempts_kind_created ON throttle_attempts(kind, created_at)")


def limits(kind: str, trusted: bool) -> tuple:
    """(每来源上限, 全服务器上限)。trusted = 本机 / 局域网来源（同登录锁定的放宽口径）。"""
    if kind == KIND_CAPTCHA:
        return CAPTCHA_MAX_PER_IP, CAPTCHA_MAX_TOTAL
    return (REG_MAX_PER_IP_TRUSTED if trusted else REG_MAX_PER_IP_PUBLIC), REG_MAX_TOTAL


def _remaining(conn, where_sql: str, args, limit: int, now: int) -> int:
    """窗口内的记录数达到上限时，返回还要等多久（毫秒）；没到上限返回 0。
    锚定窗口内最早一条：限流期间继续尝试不顺延等待时间（同 _window_lock）。"""
    if limit <= 0:
        return 0
    row = conn.execute(
        f"SELECT COUNT(*) AS c, MIN(created_at) AS first_at FROM throttle_attempts"
        f" WHERE {where_sql} AND created_at >= ?", (*args, now - WINDOW_MS)).fetchone()
    if not row or int(row["c"] or 0) < limit:
        return 0
    return max(0, int(row["first_at"] or 0) + WINDOW_MS - now)


def throttle_state(conn, kind: str, ip: str, trusted: bool, now: int, slack: int = 0) -> int:
    """这个来源在这类动作上还要等多久（毫秒，0 = 可以继续）。只读，不记数。

    slack：额外放宽几次。「记了一笔之后」再判时传 1——这一笔自己算在额度内，
    到达上限的那一次应当放行，超出的下一条才拦（额度 10 = 10 次都能用）。"""
    per_ip, total = limits(kind, trusted)
    return max(
        _remaining(conn, "kind = ? AND client_ip = ?", (kind, ip), per_ip + slack, now),
        _remaining(conn, "kind = ?", (kind,), total + slack, now),
    )


def record_throttle(conn, kind: str, ip: str, now: int) -> None:
    conn.execute("INSERT INTO throttle_attempts (kind, client_ip, created_at) VALUES (?,?,?)",
                 (kind, str(ip or ""), now))


def minutes_ceiling(ms: int) -> int:
    return -(-max(0, int(ms)) // 60000)


def purge(conn, now: int) -> dict:
    """清理：过期的申请（待审核的到期、被拒的到期）与过老的频率记录。返回各自删掉的行数。"""
    expired = conn.execute("DELETE FROM registration_requests WHERE expires_at IS NOT NULL AND expires_at < ?",
                           (now,)).rowcount
    stale = conn.execute("DELETE FROM throttle_attempts WHERE created_at < ?",
                         (now - THROTTLE_RETAIN_MS,)).rowcount
    return {"registration_requests": max(0, expired), "throttle_attempts": max(0, stale)}


# ---------------- 待审核的申请 ----------------

def _live(row, now: int):
    """这一行申请现在还算不算数（没到期）。"""
    return row if row and (row["expires_at"] or 0) > now else None


def find_request(conn, name: str, now: int):
    """按用户名取还有效的申请（待审核的或被拒的）；没有或已过期返回 None。"""
    if not name:
        return None
    return _live(conn.execute("SELECT * FROM registration_requests WHERE name = ?", (name,)).fetchone(), now)


def name_reserved(conn, name: str, now: int) -> bool:
    """这个用户名正被一份待审核的申请占着——别人（含受邀人）不能抢注。"""
    row = find_request(conn, name, now)
    return bool(row) and row["status"] == _STATUS_PENDING


def pending_count(conn, now: int) -> int:
    return conn.execute(
        "SELECT COUNT(*) AS c FROM registration_requests WHERE status = ? AND expires_at > ?",
        (_STATUS_PENDING, now)).fetchone()["c"]


def list_pending(conn, now: int, limit: int = 200) -> list:
    rows = conn.execute(
        "SELECT * FROM registration_requests WHERE status = ? AND expires_at > ?"
        " ORDER BY created_at, id LIMIT ?", (_STATUS_PENDING, now, limit)).fetchall()
    return [request_public(r) for r in rows]


def upsert_request(conn, name: str, salt: str, pass_hash: str, note: str, ip: str, now: int, rid: str) -> None:
    """提交申请：同名旧申请（待审核 / 被拒）一并覆盖，保证一个用户名只有一份。
    口令在这里就按正式账号的同款参数算好哈希——通过时原样搬进 users，申请人用申请时设的密码登录。"""
    conn.execute(
        "INSERT INTO registration_requests"
        " (id, name, pass_hash, salt, note, ip, created_at, expires_at, status, decided_at, decided_by, reason)"
        " VALUES (?,?,?,?,?,?,?,?,?,NULL,NULL,'')"
        " ON CONFLICT(name) DO UPDATE SET id = excluded.id, pass_hash = excluded.pass_hash, salt = excluded.salt,"
        " note = excluded.note, ip = excluded.ip, created_at = excluded.created_at, expires_at = excluded.expires_at,"
        " status = 'pending', decided_at = NULL, decided_by = NULL, reason = ''",
        (rid, name, pass_hash, salt, clean_text(note, NOTE_MAX), str(ip or ""), now, now + PENDING_TTL_MS,
         _STATUS_PENDING),
    )


def request_public(row) -> dict:
    """管理台看到的申请（不含口令哈希）。"""
    return {
        "id": row["id"], "name": row["name"], "note": row["note"] or "", "ip": row["ip"] or "",
        "createdAt": row["created_at"], "expiresAt": row["expires_at"],
    }


def get_pending(conn, rid: str, now: int):
    """取一份还有效的待审核申请（审核通过 / 拒绝都用它）；不存在、已处理或已过期返回 None。"""
    if not rid:
        return None
    row = conn.execute("SELECT * FROM registration_requests WHERE id = ?", (rid,)).fetchone()
    return row if _live(row, now) and row["status"] == _STATUS_PENDING else None


def reject_request(conn, rid: str, reason: str, admin_id: str, now: int) -> None:
    """拒绝：不删行，改成「已拒绝」再留 7 天——申请人用账号密码登录时能看到结果和原因。"""
    conn.execute(
        "UPDATE registration_requests SET status = ?, decided_at = ?, decided_by = ?, reason = ?, expires_at = ?"
        " WHERE id = ?",
        (_STATUS_REJECTED, now, admin_id or "", clean_text(reason, REASON_MAX), now + REJECTED_TTL_MS, rid))


def login_status_message(row) -> str:
    """申请人登录时看到的那句话（仅当密码输对才返回）。"""
    if row["status"] == _STATUS_PENDING:
        return "账号正在等待管理员审核，通过后才能登录"
    reason = (row["reason"] or "").strip()
    if reason:
        return "申请未通过审核：" + reason
    return "申请未通过审核，如有疑问请联系管理员"
