# -*- coding: utf-8 -*-
"""应用内自动更新的服务端下载器（R7 三期·L2 半自动）。

设计要点（docs/updates-json.md 契约的延续）：
- 下载**只从已验签清单的 urls** 发起（key 白名单映射清单 files，绝不接受任意 URL——防滥用/SSRF）；
- 按源顺序限时切换（停滞即换下一源），镜像仅是不可信管道；怎么从一个源取回文件（先探测、能分段就
  4 段并行、被限流退回单连接）在 update_fetch.py，这里只管选源、落盘位置与状态；
- 流式落盘到 DATA_DIR/updates/（瞬时物：装完即弃，卸载即失可重下，不占 etc 备份区）；
- 落盘后本地重算 SHA-256 与清单比对，不符删文件换下一源；全部失败落明确错误状态（红线 10）；
- 同一时间只允许一个下载任务（模块级锁 + 状态机），重复触发返回进行中状态；
- 三端共用：安卓/Web 从 NAS 快通道拉已就绪的包，不再各自直连 GitHub。

后台线程执行（FastAPI 端点用 threadpool 调 start；进度经 status() 轮询）。
"""
import hashlib
import json
import threading
import time
from pathlib import Path

import update_check
import update_fetch

SIZE_SLACK = 10 * 1024 * 1024  # 清单 size + 10MB 余量封顶（防异常大响应写满磁盘）

_STATUS = {"state": "idle", "key": "", "received": 0, "total": 0,
           "source": "", "error": "", "file": "", "startedAt": 0, "finishedAt": 0}
_LOCK = threading.Lock()
_thread = None

UPDATES_DIR = None  # 由 init_updates_dir(DATA_DIR) 注入（避免模块导入期依赖 main）


def init_updates_dir(data_dir: str) -> None:
    global UPDATES_DIR
    UPDATES_DIR = Path(data_dir) / "updates"
    UPDATES_DIR.mkdir(parents=True, exist_ok=True)


def cleanup_stale(files) -> dict:
    """清单外清理（1.0.26 实机问询收口）：updates/ 只保留当前已验签清单声明的产物。

    文件名与清单 name 一致的保留——当前版本已就绪文件不删，「重试秒就绪」复用特性
    不丢（1.0.22 教训）；其余删除，旧版本残留自然收敛（目录与数据库/每日备份同卷，
    不得无上界增长）。调用方必须在清单验签成功后传入 files；结构异常或目录未初始化
    时不动任何文件。删不掉的文件（占用/权限）跳过不阻塞，下次检查再试。"""
    if UPDATES_DIR is None or not isinstance(files, dict):
        return {"removed": [], "kept": 0}
    allowed = {str(f.get("name")) for f in files.values()
               if isinstance(f, dict) and f.get("name")}
    if not allowed:
        return {"removed": [], "kept": 0}
    removed = []
    try:
        entries = list(UPDATES_DIR.iterdir())
    except OSError:
        # Round37 实机（1.0.34 验收期）：升级窗口偶发属主漂移把 updates/ 目录整个变成
        # root，容器用户连列目录都会 PermissionError——清理是尽力而为，绝不能把检查
        # 端点拖成 500（回调里的守护性 chown 会把属主纠回来，下次检查再清）。
        return {"removed": [], "kept": len(allowed), "cleanup": "skipped"}
    for p in entries:
        if not p.is_file() or p.name in allowed:
            continue
        try:
            p.unlink(missing_ok=True)
            removed.append(p.name)
        except OSError:
            pass
    return {"removed": removed, "kept": len(allowed)}


def status() -> dict:
    with _LOCK:
        st = dict(_STATUS)
    # ok 信封：Web apiFetch 要求 data.ok 为真（缺失时 200 也会被当失败——1.0.26 实测
    # 「下载触发失败：HTTP 200」即此）；Dart 端只读 state 字段，多出的键无害。
    st["ok"] = True
    return st


def _set(**kw) -> None:
    with _LOCK:
        _STATUS.update(kw)


def start(key: str, current_version: str, sync: bool = False) -> dict:
    """触发下载；已有任务进行中则原样返回状态。sync=True 在调用线程直跑（测试用），
    默认后台线程执行（进度经 status() 轮询）。同步函数（端点用 threadpool 调）。"""
    global _thread
    if UPDATES_DIR is None:
        raise RuntimeError("updates dir not initialised")
    with _LOCK:
        if _STATUS["state"] == "downloading":
            # Round31：线程僵死自动解锁——1.0.28 实机：下载线程卡死后 state 永远停在
            # downloading（1.4h 无进展也无 error），重试被幂等返回挡住，只能重启后端。
            # 超过 15 分钟无进展视为线程已死，置 error 并放行重新触发。
            # 注意：持锁期间不能调 status()（非重入锁会死锁），就地拼 ok 信封。
            started = int(_STATUS.get("startedAt") or 0)
            if started and time.time() - started > 900:
                _STATUS.update(state="error", finishedAt=int(time.time()),
                               error="下载停滞超过 15 分钟（已自动解除卡死，可重试）")
            else:
                st = dict(_STATUS)
                st["ok"] = True
                return st
        _STATUS.update(state="downloading", key=key, received=0, total=0,
                       source="", error="", file="", startedAt=int(time.time()),
                       finishedAt=0)
    if sync:
        _run(key, current_version)
        return status()
    _thread = threading.Thread(target=_run, args=(key, current_version), daemon=True)
    _thread.start()
    return status()


def _manifest_for(key: str, current_version: str) -> dict:
    """取验签清单并返回指定 key 的 file 条目；无更新也可下载（重装/校验场景）。"""
    manifest = update_check.fetch_verified_manifest()
    files = manifest.get("files") or {}
    entry = files.get(key)
    if not isinstance(entry, dict) or not entry.get("urls"):
        raise ValueError(f"清单中不存在产物 {key}")
    # Round30：清单刚验签成功（新鲜保证不误删刚下载的新包）→ 顺手清单外清理
    cleanup_stale(files)
    return entry


def _run(key: str, current_version: str) -> None:
    try:
        entry = _manifest_for(key, current_version)
        expected_size = int(entry.get("size") or 0)
        expected_sha = str(entry.get("sha256") or "").lower()
        dest = UPDATES_DIR / str(entry.get("name") or f"{key}.bin")
        _set(total=expected_size)  # 手机端据此渲染真实百分比
        # 已就绪文件复用（1.0.22 真机：服务端慢源磨完后手机早已放弃，重试不该再从零下 60MB）
        if expected_sha and dest.exists():
            try:
                if _sha_of(dest) == expected_sha:
                    _set(state="ready", file=str(dest), received=expected_size,
                         finishedAt=int(time.time()))
                    return
            except OSError:
                pass  # 文件不可读：按无复用处理，走全量下载
        urls = [u for u in entry["urls"] if isinstance(u, str) and u.startswith("https://")]
        # Round31：源顺序轮换——1.0.28 实机：首个镜像 ghproxy.net 半死，每次都先磨满
        # 首源时限才轮到可用源。按全局计数轮换起点，慢源被自然错开。
        if urls:
            _src_rr = getattr(_run, "_src_rr", 0) + 1
            _run._src_rr = _src_rr
            off = _src_rr % len(urls)
            urls = urls[off:] + urls[:off]
        errors = []
        for url in urls:
            source = url.split("/")[2] if "://" in url else url
            _set(source=source, received=0)
            try:
                sha = _download(url, dest, expected_size + SIZE_SLACK, expected_size)
            except Exception as exc:
                errors.append(f"{source}: {exc}")
                # 半截文件续不上、还占着数据盘，别留在 updates/ 里（下一个源从头下）
                try:
                    dest.unlink(missing_ok=True)
                except OSError:
                    pass
                continue
            if expected_sha and sha != expected_sha:
                errors.append(f"{source}: SHA-256 校验不符（已弃用该源）")
                dest.unlink(missing_ok=True)
                continue
            _set(state="ready", file=str(dest), received=expected_size, finishedAt=int(time.time()))
            return
        _set(state="error", error="；".join(errors) or "无可用下载源", finishedAt=int(time.time()))
    except Exception as exc:
        _set(state="error", error=str(exc)[:400], finishedAt=int(time.time()))


def _sha_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _download(url: str, dest: Path, max_bytes: int, expected_size: int = 0) -> str:
    """下载到 dest（覆盖），返回 hex SHA-256；超时 / 超限 / 大小不符 / 源停滞抛异常。
    取回办法（探测、分段并行、退回单连接）只有一份，在 update_fetch.py。"""
    return update_fetch.download(
        url, dest, max_bytes, expected_size,
        on_progress=lambda received: _set(received=received))
