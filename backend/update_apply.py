# -*- coding: utf-8 -*-
"""应用内一键升级（Round66，Docker 部署形态）：管理员点一下 → updater 侧车拉新镜像原地重建容器。

信任与安全模型（docs/updates-json.md 的延续）：
- 目标版本只取自已验签清单（update_check.fetch_verified_manifest），端点不接受任意版本号；
- jianji 主容器全程不碰 docker.sock（保持非 root / 只读根 / 零特权），危险操作全部在 updater；
- 与 updater 走 compose 内网 + 共享密钥（本模块首启生成 data/updater-secret，updater 只读同一卷）；
- updater 拉镜像失败或新容器不健康会自动回滚旧镜像；事实以共享状态文件为准——重建期间
  本进程会被替换，前端轮询 /api/health 等 appVersion 变化，状态端点新旧容器读同一文件。
"""
import json
import os
import secrets
import time
import urllib.request
from pathlib import Path

import update_check

UPDATER_URL_ENV = "JIANJI_UPDATER_URL"  # compose 注入 http://updater:8082（仅 Docker 部署）
TRIGGER_TIMEOUT_SEC = 10
SECRET_FILE = "updater-secret"
STATUS_FILE = "updater-status.json"
RUNNING_FRESH_SEC = 30 * 60  # running 状态超过 30 分钟无进度 = 更新器孤儿（按失败呈现）

_apply_dir = None  # init_apply_dir(DATA_DIR) 注入（避免模块导入期依赖 main）


def init_apply_dir(data_dir: str) -> None:
    global _apply_dir
    _apply_dir = Path(data_dir)


def _secret_path() -> Path:
    return _apply_dir / SECRET_FILE


def _status_path() -> Path:
    return _apply_dir / STATUS_FILE


def configured() -> bool:
    """是否具备一键更新条件：compose 注入了 updater 地址（Docker 部署形态专用）。"""
    return bool((os.environ.get(UPDATER_URL_ENV) or "").strip())


def ensure_secret() -> str:
    """首启生成共享密钥（updater 只读同一卷）；已存在则原样复用。"""
    p = _secret_path()
    try:
        s = p.read_text(encoding="utf-8").strip()
        if s:
            return s
    except OSError:
        pass
    s = secrets.token_urlsafe(32)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(s + "\n", encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"无法写入 updater 共享密钥文件：{exc}")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return s


def _read_status() -> dict | None:
    try:
        raw = json.loads(_status_path().read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
    except (OSError, ValueError):
        return None


def _write_status(**kw) -> dict:
    st = {"state": "unknown", "target": "", "stage": "", "detail": "",
          "startedAt": 0, "updatedAt": 0}
    st.update(_read_status() or {})
    st.update(kw)
    st["updatedAt"] = int(time.time())
    try:
        tmp = _status_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, _status_path())
    except OSError:
        pass  # 状态写失败不拦主流程（updater 侧也会写同一文件）
    return st


def status() -> dict:
    """前端轮询的合并视图（ok 信封：Web apiFetch 要求 data.ok 为真）。"""
    st = _read_status()
    if not st:
        return {"ok": True, "state": "idle", "supported": configured()}
    st = dict(st, supported=configured())
    if st.get("state") == "running":
        age = time.time() - int(st.get("updatedAt") or 0)
        if age > RUNNING_FRESH_SEC:
            st["state"] = "failed"
            st["detail"] = (st.get("detail") or "").rstrip("。") + "。更新器长时间无响应，已按失败处理。"
    st["ok"] = True
    return st


def start(current_version: str) -> dict:
    """管理员触发一键升级：目标版本=已验签清单最新版。失败也返回可渲染结构（红线 10）。"""
    if not configured():
        return {"ok": False, "state": "unsupported",
                "detail": "此部署未启用一键更新（部署文件缺少 updater 服务或 JIANJI_UPDATER_URL）"}
    try:
        manifest = update_check.fetch_verified_manifest()
    except update_check.UpdateCheckError as exc:
        return {"ok": False, "state": "failed", "detail": f"取更新清单失败：{exc}"}
    target = str(manifest.get("version") or "")
    if update_check._semver_tuple(target) <= update_check._semver_tuple(current_version):
        return {"ok": True, "state": "up-to-date", "target": target, "detail": "已是最新版本，无需更新"}
    cur = _read_status() or {}
    if cur.get("state") == "running" and \
            time.time() - int(cur.get("updatedAt") or 0) < RUNNING_FRESH_SEC:
        return {**cur, "ok": True, "detail": (cur.get("detail") or "") + "（更新已在进行中，请勿重复触发）"}
    _write_status(state="running", target=target, stage="notify",
                  detail="正在通知更新器…", startedAt=int(time.time()))
    body = json.dumps({"secret": ensure_secret(), "version": target}).encode("utf-8")
    req = urllib.request.Request(
        (os.environ[UPDATER_URL_ENV] or "").strip().rstrip("/") + "/update",
        data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TRIGGER_TIMEOUT_SEC) as resp:
            if resp.status != 202:
                raise OSError(f"HTTP {resp.status}")
    except Exception as exc:
        st = _write_status(state="failed", target=target, stage="notify",
                           detail=f"通知更新器失败：{exc}")
        return {**st, "ok": False}
    return {**_write_status(state="running", target=target, stage="pull",
                            detail="更新器已接单，正在拉取新镜像…"), "ok": True}
