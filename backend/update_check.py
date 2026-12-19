# -*- coding: utf-8 -*-
"""应用内更新检查（R7 二期）：拉公开仓 updates.json → ed25519 验签 → 版本比对。

链路契约见 docs/updates-json.md §三：jsDelivr CDN → GitHub raw（→ Release 附件预留），
逐源同时取清单与 .sig；ed25519 验签失败 = 清单被篡改，弃用该源换下一源；全部失败抛
UpdateCheckError（调用方转成可渲染的失败结构，失败必须可见——红线 10）。
Web 端验签在服务端（契约 §五：前端以后端下发的 update-check 响应为准，后端内置同一公钥）。
结果缓存：成功 1h / 失败 5min——更新检查是低频操作，多用户点击不应重复外呼。
"""
import base64
import binascii
import json
import re
import time
import urllib.request

import deploy_kind
from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

# 与仓库根 update-signing.public.key 一致（audit-regressions.test.ps1 断言两处一致）；
# 轮换路径见 docs/updates-json.md §五。
PUBKEY_HEX = "48ccd9ac0449030c62cdbe9d04673682cb6ced8ba9d8e50851dc59fd23a69762"

# 清单地址（公开仓 main 分支 latest/ 目录；国内无代理优先走短缓存加速镜像与多节点 jsDelivr，raw 垫底）
MANIFEST_URLS = [
    "https://gh-proxy.com/https://raw.githubusercontent.com/kynnzhou/jianji-release/main/latest/updates.json",
    "https://gh-proxy.org/https://raw.githubusercontent.com/kynnzhou/jianji-release/main/latest/updates.json",
    "https://fastly.jsdelivr.net/gh/kynnzhou/jianji-release@main/latest/updates.json",
    "https://gcore.jsdelivr.net/gh/kynnzhou/jianji-release@main/latest/updates.json",
    "https://testingcf.jsdelivr.net/gh/kynnzhou/jianji-release@main/latest/updates.json",
    "https://cdn.jsdelivr.net/gh/kynnzhou/jianji-release@main/latest/updates.json",
    "https://raw.githubusercontent.com/kynnzhou/jianji-release/main/latest/updates.json",
]
SIG_SUFFIX = ".sig"
TIMEOUT_SEC = 5
MAX_RESPONSE_BYTES = 256 * 1024
OK_TTL_SEC = 3600
FAIL_TTL_SEC = 300

_cache = {"ts": 0.0, "ok": False, "payload": None}


class UpdateCheckError(Exception):
    """全部来源均不可用或清单全部未通过验签（message 汇总各源原因，面向日志）。"""


def _fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "jianji-update-check"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
        if resp.status != 200:
            raise OSError(f"HTTP {resp.status}")
        data = resp.read(MAX_RESPONSE_BYTES + 1)
        if len(data) > MAX_RESPONSE_BYTES:
            raise OSError("响应体积异常")
        return data


def _semver_tuple(version: str):
    """'1.0.15' → (1, 0, 15)；非数字段忽略，取前三个数字段比较。"""
    parts = re.findall(r"\d+", version or "")
    if not parts:
        return (0, 0, 0)
    nums = [int(p) for p in parts[:3]]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def fetch_verified_manifest() -> dict:
    """逐源取（清单, 签名）并验签；任一源通过返回 manifest dict，全部失败 raise。"""
    errors = []
    for base in MANIFEST_URLS:
        host = base.split("/")[2]
        try:
            raw = _fetch(base)
            sig = _fetch(base + SIG_SUFFIX)
        except Exception as exc:  # 网络/HTTP 错误 → 换下一源
            errors.append(f"{host}: {exc}")
            continue
        try:
            VerifyKey(bytes.fromhex(PUBKEY_HEX)).verify(raw, base64.b64decode(sig.strip()))
        except (BadSignatureError, binascii.Error, ValueError) as exc:
            errors.append(f"{host}: 验签失败（清单可能被篡改）{exc}")
            continue
        try:
            manifest = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(f"{host}: 清单解析失败 {exc}")
            continue
        if not (isinstance(manifest, dict) and manifest.get("version") and isinstance(manifest.get("files"), dict)):
            errors.append(f"{host}: 清单结构异常")
            continue
        return manifest
    raise UpdateCheckError("；".join(errors) or "无可用更新源")


def check(current_version: str, force: bool = False) -> dict:
    """执行一次检查并返回可渲染结果（含缓存；本函数不抛异常，失败也是合法结构）。"""
    now = time.time()
    context = {
        "current": current_version,
        "serverPlatform": deploy_kind.current(),
        "checkedAt": int(now),
    }
    channel = deploy_kind.current_update_channel(context["serverPlatform"])
    if channel == "store":
        # 商店没有版本查询接口。即使强制检查也不取公开清单，不复用其缓存或推断 latest。
        return {**context, "ok": True, "updateChannel": channel, "updateAvailable": False, "files": {}}

    if (
        not force
        and _cache["payload"] is not None
        and now - _cache["ts"] < (OK_TTL_SEC if _cache["ok"] else FAIL_TTL_SEC)
    ):
        return dict(_cache["payload"], cached=True)

    try:
        manifest = fetch_verified_manifest()
        latest = str(manifest["version"])
        payload = {
            **context,
            "ok": True,
            "latest": latest,
            "updateAvailable": _semver_tuple(latest) > _semver_tuple(current_version),
            "notes": str(manifest.get("notes") or ""),
            "publishedAt": str(manifest.get("published_at") or ""),
            "files": {
                key: {
                    "name": item.get("name"),
                    "size": item.get("size"),
                    "urls": [u for u in (item.get("urls") or []) if isinstance(u, str)],
                }
                for key, item in manifest["files"].items()
                if isinstance(item, dict)
            },
        }
        _cache.update(ts=now, ok=True, payload=payload)
        return dict(payload, cached=False)
    except (UpdateCheckError, json.JSONDecodeError, KeyError, TypeError) as exc:
        payload = {
            **context,
            "ok": False,
            "error": str(exc)[:400],
        }
        _cache.update(ts=now, ok=False, payload=payload)
        return dict(payload, cached=False)
