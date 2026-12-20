# -*- coding: utf-8 -*-
"""fnOS 备份 sidecar 的每日循环（R7 审计 D6-006 收口，2026-10-02 数据丢失事故直接响应）。

由 compose 的 backup 服务以同镜像启动（entrypoint 覆盖为本文件），每日 03:17 调
backup_db.main 做 SQLite 在线备份。**备份落 etc 区（/etc/jianji/backup）而非 var 卷**——
2026-10-02 实机事故：应用卸载/重装会清 var 卷（数据库与同卷备份同灭），etc 区
（@appconf）在卸载中幸存，是 NAS 上唯一可靠的持久区。

轮转沿用 backup_db.KEEP=14（每日一份保留两周）；启动后先延迟 60s 备份一次
（装完当天即有第一份），之后进入每日定点循环；任何异常只记日志不退出。
"""
import os
import signal
import threading
import time
from pathlib import Path

import backup_db

DB = "/var/lib/jianji/data.db"
OUT_DIR = "/etc/jianji/backup"
LOG = "/etc/jianji/backup.log"
CFG = "/etc/jianji/config.yaml"
DAILY_AT = (3, 17)  # 每日 03:17，与 Windows 计划任务口径一致
_STOP = threading.Event()


def _wait_or_stop(seconds: float) -> bool:
    """可被 SIGTERM/SIGINT 立刻唤醒的等待；返回 True 表示收到退出信号。"""
    return _STOP.wait(max(0.0, seconds))


def _install_signal_handlers() -> None:
    def _on_signal(signum, _frame):
        _STOP.set()
        log(f"收到退出信号（{signum}），停止备份循环")

    for sig_name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _on_signal)
            except (OSError, ValueError):
                pass


def _run_once(tag: str) -> None:
    try:
        # 与主程序 DATA_DIR 的回退顺序一致。每日备份仍写入独立的 etc 卷。
        runtime = Path(os.environ.get('JIANJI_RUNTIME_DIR') or Path(DB).parent)
        data = Path(os.environ.get('JIANJI_DATA_DIR') or runtime / 'data')
        backup_db.main(db_path=DB, out_dir=OUT_DIR, log_path=LOG, cfg_path=CFG,
                       migration_dir=data / 'backup')
    except Exception as exc:  # 备份失败不退出循环，失败明细进 backup.log（失败可见）
        print(f"[{tag}] backup failed: {exc}", flush=True)


UPDATES_DIR = "/var/lib/jianji/updates"  # 服务端代下载的更新包（三端共用 NAS 中转）
KEEP_UPDATES_DAYS = 7  # 装上 7 天后的包必删；当前版本对应的包重装场景有用，保留
VERSION_FILE = "/opt/jianji/VERSION"  # 镜像内 VERSION（Dockerfile COPY 进来的）


def log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] [backup-loop] {msg}"
    try:
        Path(LOG).parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    print(line, flush=True)


def _current_version() -> str:
    try:
        return Path(VERSION_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _clean_updates() -> None:
    """清理服务端代下载的更新包（用户问询后补的卫生机制）：保留当前版本，
    其余超过 KEEP_UPDATES_DAYS 天即删——否则每版 30-60MB 永久堆积。"""
    try:
        root = Path(UPDATES_DIR)
        if not root.is_dir():
            return
        version = _current_version()
        now = time.time()
        for f in root.iterdir():
            if not f.is_file():
                continue
            if version and version in f.name:  # 当前版本对应的包保留（重装场景有用）
                continue
            if now - f.stat().st_mtime > KEEP_UPDATES_DAYS * 86400:
                f.unlink(missing_ok=True)
                log(f"清理过期更新包：{f.name}")
    except Exception as exc:
        log(f"清理更新包失败（不阻塞备份）：{exc}")


def main() -> None:
    _STOP.clear()
    _install_signal_handlers()
    if _wait_or_stop(60):  # 等主服务完成首次初始化（冷备/迁移）再打第一份
        return
    _run_once("boot")
    if _STOP.is_set():
        return
    _clean_updates()
    while not _STOP.is_set():
        lt = time.localtime()
        target = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday,
                              DAILY_AT[0], DAILY_AT[1], 0, 0, 0, -1))
        if target <= time.time():
            target += 86400
        if _wait_or_stop(target - time.time()):
            break
        _run_once("daily")
        if _STOP.is_set():
            break
        _clean_updates()


if __name__ == "__main__":
    main()
