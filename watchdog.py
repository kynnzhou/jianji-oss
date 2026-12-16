# -*- coding: utf-8 -*-
"""简记启动探测脚本 —— 仅 dev 一次性使用，生产行为以 tools/jianji-watchdog.ps1 为准。

调用方与频率（2026-09-30 审计核对，旧注释的「由计划任务 NotesAppWatchdog 每 5 分钟调用」
两句都不实：本机没有任何叫 NotesAppWatchdog 的任务，脚本也不是常驻轮询）：
  * 唯一调用点是 启动简记.bat / restart.bat —— 每次手工启动时跑一遍「端口没开就拉起 main.py」；
  * 生产侧的看门狗是 tools/jianji-watchdog.ps1，由计划任务 JianjiWatchdog 每分钟调用一次
    （频率见 tools/jianji-scheduled-tasks.ps1 的 RepetitionInterval -Minutes 1）。

⚠️ 镜像声明：本文件与 tools/jianji-watchdog.ps1 承担同一职责（dev 源码运行 / 生产冻结 exe
两份实现、无共享模块），改动必须双向评估并同步另一边。当前已知差异（刻意保留）：
  * 被看护对象：PS 版按 jianji.exe 路径匹配存活实例，本脚本按「venv python 跑 main.py」的命令行匹配；
  * 健康判据：PS 版打 /api/health（HTTP 200 才算健康），本脚本只做裸 TCP connect ——
    dev 一次性拉起只需要知道「有没有人占着这个端口」，不要求接口已就绪；
  * PS 版另有 BootGraceSeconds 宽限期与 watchdog-status.json 状态文件，供服务管理界面读，
    dev 侧无 UI，不镜像。
"""
import os
import re
import socket
import subprocess
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
VENV_PY = BASE / "backend" / ".venv" / "Scripts" / "python.exe"
VENV_PYW = BASE / "backend" / ".venv" / "Scripts" / "pythonw.exe"
CONFIG_PATH = BASE / "backend" / "config.yaml"
LOG_DIR = BASE / "data"
DEFAULT_PORT = 8008

# PowerShell 全路径：dev 机器上 PATH 里的 powershell 可能被别的东西抢位。
POWERSHELL_EXE = (
    Path(os.environ.get("SystemRoot", r"C:\Windows"))
    / "System32"
    / "WindowsPowerShell"
    / "v1.0"
    / "powershell.exe"
)


def read_port() -> int:
    """从 backend/config.yaml 读 port，非法或缺失回落 8008。

    与 tools/jianji-watchdog.ps1 的 Get-JianjiPort 互为镜像实现（同样的正则、同样的
    1..65535 合法性判据、同样的 8008 兜底）。此前这里硬编码 8008：改 config.yaml 的
    端口后 dev 侧探测的仍是旧端口，「已经在跑」被误判成「没在跑」→ 重复拉起。
    """
    try:
        text = CONFIG_PATH.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return DEFAULT_PORT
    match = re.search(r"^\s*port\s*:\s*([0-9]+)", text, re.MULTILINE)
    if match:
        port = int(match.group(1))
        if 1 <= port <= 65535:
            return port
    return DEFAULT_PORT


def port_up(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(1.0)
            return s.connect_ex(("127.0.0.1", port)) == 0
    except OSError:
        return False


def _spawn(args, cwd):
    subprocess.Popen(
        args,
        cwd=str(cwd),
        creationflags=subprocess.CREATE_NO_WINDOW,  # Windows only：无窗口后台
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def find_live_app_command_lines():
    """返回疑似「本项目的 main.py 实例」的进程描述串；返回 None 表示守卫本身不可用。

    存活实例守卫，移植自 tools/jianji-watchdog.ps1 的 Get-LiveJianjiProcess（2026-09-30
    审计 P0 同源问题）：init_db() 在 main.py 模块导入期就执行（建表/迁移 + FTS 全量重建），
    远早于端口绑定，所以「端口没监听」并不等于「没有实例在跑」。慢启动或假死期间再拉起一个
    实例 = 两个进程并发跑迁移。PS 版宁可少拉起也不并发；这里同理，查到实例就不 spawn。
    匹配口径与 PS 版不同是因为被看护对象不同：PS 版比对 jianji.exe 的完整路径，dev 版被看护
    的是「本仓库 venv 的 python 跑 main.py」，所以要两个信号同时命中才算（本机实测存在其它
    项目的 python 进程，只比 main.py 会误判）：命令行或可执行文件路径里含本仓库 .venv。
    """
    if not POWERSHELL_EXE.exists():
        return None
    query = (
        "Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='pythonw.exe'\" "
        "| ForEach-Object { \"{0}`t{1}`t{2}\" -f $_.ProcessId, $_.ExecutablePath, $_.CommandLine }"
    )
    try:
        proc = subprocess.run(
            [str(POWERSHELL_EXE), "-NoProfile", "-NonInteractive", "-Command", query],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    venv_dir = str(BASE / "backend" / ".venv").lower().replace("/", "\\")
    hits = []
    for raw in (proc.stdout or "").splitlines():
        fields = [f.strip() for f in raw.split("\t")]
        if len(fields) < 3:
            continue
        pid, exe_path, cmdline = fields[0], fields[1], " ".join(fields[2:])
        if "main.py" not in cmdline.lower():
            continue  # 本脚本自己的命令行（... watchdog.py）走不到这里，不会把自己数进去
        haystacks = (cmdline.lower().replace("/", "\\"), exe_path.lower().replace("/", "\\"))
        if any(venv_dir in hay for hay in haystacks if hay):
            hits.append(f"pid={pid} {exe_path or cmdline}")
    return hits


def _log(message: str) -> None:
    try:
        LOG_DIR.mkdir(exist_ok=True)
        with open(LOG_DIR / "watchdog.log", "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")
    except OSError:
        pass  # 日志写不进去不该让启动探测再报错——拉起动作已经发生/已放弃


def _emit(message: str) -> None:
    """同一句话也打到控制台：本脚本由 启动简记.bat / restart.bat 在前台窗口调用。

    「没拉起」必须和「拉起」落在同一个可见性域里 —— 否则脚本静默 return，
    .bat 照旧打印「[OK] 已请求启动简记」，用户只看到页面打不开（红线⑩）。
    """
    _log(message)
    try:
        print(message)
    except (UnicodeEncodeError, ValueError):
        pass  # 控制台编码不接受中文时退回只写日志，绝不因为提示把启动流程打断


def main() -> None:
    if not VENV_PY.exists():
        return  # 环境缺失：等人工修复，不刷屏
    port = read_port()
    pyw = VENV_PYW if VENV_PYW.exists() else VENV_PY  # 优先 pythonw：彻底无窗口
    if port_up(port):
        return  # 端口已监听：无需动作（PS 版此时会写 healthy 状态文件，dev 侧没有 UI）
    live = find_live_app_command_lines()
    if live:
        # 失败路径必须可见：不拉起是有代价的决定，用户只看到「页面打不开」。
        _emit(
            f"跳过拉起：检测到 {len(live)} 个存活实例但 :{port} 未监听（疑似启动中或假死），"
            f"并发拉起会重复跑 init_db 迁移。实例：{'; '.join(live[:3])}。"
            f"如确需重启，请先结束残留的 python/pythonw 进程再运行「启动简记.bat」。"
        )
        return
    if live is None:
        # 守卫不可用（无 PowerShell / 查询失败）：退回旧行为继续尝试拉起，但要留痕——
        # 这与 PS 版「读不到路径就当存活」的保守取向相反，因为 dev 侧这里是唯一的启动入口，
        # 把它 fail-close 掉等于本机简记起不来。
        _emit(f"存活实例守卫不可用（PowerShell 查询失败），按无存活实例处理并尝试拉起 :{port}")
    try:
        # M1b 单服务：main.py（uvicorn）同进程出页面+API。
        # 静态根写死 frontend/ 的 P0 教训已内置在 main.py 挂载里（目录缺失拒绝启动）。
        _spawn([str(pyw), "main.py"], BASE / "backend")
    except Exception as exc:  # noqa: BLE001 拉起失败必须留痕，否则表现为「双击没反应」
        _emit(f"拉起失败 :{port} —— {exc.__class__.__name__}: {exc}")
        return
    _log(f"拉起: app:{port}")


if __name__ == "__main__":
    main()
