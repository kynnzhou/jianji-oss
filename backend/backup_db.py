# -*- coding: utf-8 -*-
"""简记数据库备份 —— 由计划任务 NotesAppBackup 每日调用，或 `jianji.exe --backup`。

为什么用 SQLite 的在线 .backup API 而不是直接拷文件：
  · 不需要停服务，也不会拷到「写了一半」的中间态；
  · 与 WAL 模式兼容（直接 copy data.db 会漏掉 -wal 里尚未 checkpoint 的事务）。

产物：<DATA>/backup/data-YYYYmmdd-HHMMSS.db，保留最近 KEEP 份自动轮转。
每份备份都跑 integrity_check，校验不过就删掉并记失败（宁可没有备份，也不要一份坏的）。
日志：<DATA>/backup.log
EXE 分发（P1）：路径全部参数化，main.py 的 --backup 子命令传入安装目录；
独立运行（开发机计划任务）走 backend/data 默认值。
"""
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

BACKEND = Path(__file__).resolve().parent
DB = BACKEND / "data.db"
OUT_DIR = BACKEND / "data" / "backup"
LOG = BACKEND / "data" / "backup.log"
CFG = BACKEND / "config.yaml"
KEEP = 14  # 每日一份 → 保留两周
# 启动冷备（main.py._backup_before_migration，每次带结构迁移的启动产一份整库拷贝）的保留份数。
# 它是「这次迁移坏了能退回去」的后悔药，不是人工存档点，只保最近 7 份；
# 开发期一天能堆 80+ 份，不与 data-*.db 一起轮转就会无限增长（2026-09-29 实测 443 份/83MB）。
KEEP_PRE_MIGRATION = 7

_LOG_PATH = LOG  # main() 按参数改写


def log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        _LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        # Round66：日志写失败不得拖垮备份本体——2026-12-19 用户实机：backup.log 属主
        # 漂移为 root 后，每次备份打开日志即 PermissionError，每日备份静默断供两个半月。
        pass
    print(line)


def _cfg_str(key: str, cfg_path: Path) -> str:
    """从 config.yaml 读一个字符串键（无 pyyaml 依赖，正则兜底；缺失/注释→空串）。"""
    try:
        txt = cfg_path.read_text(encoding="utf-8")
        m = re.search(r"^" + re.escape(key) + r":\s*\"?([^\"\n]+?)\"?\s*(?:#.*)?$", txt, re.M)
        return (m.group(1).strip() if m else "")
    except Exception:
        return ""


def sync_offsite(out_dir: Path, cfg_path: Path) -> str:
    """批2-C：备份离机——把本地 backup 目录增量同步到网络共享（NAS）。
    仅追加不删除（robocopy /E /XO：拷新增+更新，远端多余文件不动），防误配路径反噬本地。
    未配置 backup_remote_dir 时静默跳过（本机单盘备份照旧）。robocopy 退出码 0-7 均算成功。"""
    remote = _cfg_str("backup_remote_dir", cfg_path)
    if not remote:
        return "离机同步：未配置 backup_remote_dir，跳过（备份仅存本机）"
    try:
        r = subprocess.run(
            ["robocopy", str(out_dir), remote, "data-*.db",
             "/E", "/XO", "/R:2", "/W:5", "/NFL", "/NDL", "/NJH", "/NJS"],
            capture_output=True, text=True, timeout=600)
        if r.returncode <= 7:
            return f"离机同步：完成 → {remote}（robocopy rc={r.returncode}）"
        return f"离机同步：失败（robocopy rc={r.returncode}）{r.stdout[-200:]}"
    except Exception as e:
        return f"离机同步：异常 {type(e).__name__}: {e}"


def _snapshot_key(path: Path):
    # 只轮转程序生成的文件。无后缀的第一份最早，同秒编号 10 在 9 之后。
    match = re.fullmatch(r"(?:data|pre-migration)-([0-9]{8})-([0-9]{6})(?:-([1-9][0-9]*))?\.db", path.name)
    if match:
        return match[1], match[2], int(match[3] or 1)


def _publish(snapshot: Path, out: Path) -> Path:
    # 同秒重试或与计划任务并发时，绝不能打开、覆盖或删除另一份好备份。
    stem = f"data-{time.strftime('%Y%m%d-%H%M%S')}"
    # 轮转后前面的编号可能已空出，不能复用，否则新包会被当成最旧的一份。
    index = 1 + max((key[2] for p in out.glob(f'{stem}*.db') if (key := _snapshot_key(p))), default=0)
    while True:
        target = out / (f"{stem}.db" if index == 1 else f"{stem}-{index}.db")
        try:
            if os.name == 'nt':
                snapshot.rename(target)  # Windows 的 rename 遇到现存文件会失败
            else:
                os.link(snapshot, target)  # 同卷原子发布，临时目录退出时清理原链接
            return target
        except FileExistsError:
            index += 1


def main(db_path=None, out_dir=None, log_path=None, cfg_path=None, *, migration_dir=None) -> int:
    global _LOG_PATH
    db = Path(db_path) if db_path else DB
    out = Path(out_dir) if out_dir else OUT_DIR
    _LOG_PATH = Path(log_path) if log_path else LOG
    cfgp = Path(cfg_path) if cfg_path else CFG

    if not db.exists():
        log(f"跳过：找不到 {db}")
        return 1

    # 临时快照和 WAL 边车都在轮转范围外，只有校验通过的完整文件才进入备份目录。
    try:
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as work:
            snapshot = Path(work) / 'snapshot.db'
            with closing(sqlite3.connect(db.absolute().as_uri() + '?mode=ro', uri=True)) as src, \
                    closing(sqlite3.connect(snapshot)) as dst:
                src.backup(dst)
            try:
                with closing(sqlite3.connect(snapshot.as_uri() + '?mode=ro', uri=True)) as chk:
                    integrity = chk.execute("PRAGMA integrity_check").fetchone()[0]
                    n_users = chk.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                    n_notes = chk.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
            except sqlite3.Error as exc:
                log(f"失败：备份无法打开校验 {exc}")
                return 3
            if integrity != 'ok':
                log(f"失败：integrity_check={integrity}")
                return 4
            target = _publish(snapshot, out)
    except (OSError, sqlite3.Error) as exc:
        log(f"失败：备份过程异常 {type(exc).__name__}: {exc}")
        return 2

    # 容器的迁移快照与每日备份可能分卷，各自只轮转对应文件。原生版默认同目录。
    migrations = Path(migration_dir) if migration_dir is not None else out
    removed = 0
    for folder, pattern, keep in ((out, "data-*.db", KEEP),
                                  (migrations, "pre-migration-*.db", KEEP_PRE_MIGRATION)):
        owned = ((key, p) for p in folder.glob(pattern)
                 if (key := _snapshot_key(p)) and not p.is_symlink() and p.is_file())
        files = [p for _, p in sorted(owned)]
        for stale in files[:max(0, len(files) - keep)]:   # 删最旧的，保留最新 keep 份
            # 快照继承源库 WAL 模式，可能带空 -wal/-shm 边车，一并收掉
            for extra in (stale, Path(str(stale) + "-wal"), Path(str(stale) + "-shm")):
                extra.unlink(missing_ok=True)
            removed += 1

    size_kb = target.stat().st_size // 1024
    log(f"成功：{target.name} {size_kb}KB users={n_users} notes={n_notes} integrity=ok"
        f"（现存 data={len(list(out.glob('data-*.db')))} "
        f"pre-migration={len(list(migrations.glob('pre-migration-*.db')))}，清理 {removed} 份）")
    log(sync_offsite(out, cfgp))  # 批2-C：本机备份成功后再离机同步（失败只记日志，不影响本次备份结果）
    return 0


if __name__ == "__main__":
    sys.exit(main())
