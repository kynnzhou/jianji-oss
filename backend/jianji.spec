# -*- coding: utf-8 -*-
# 简记 EXE 打包（P2）：onedir 目录式（启动快、杀软误报低于 onefile、可覆盖升级不动数据）。
# 构建：backend/ 下执行  python -m PyInstaller --clean --noconfirm jianji.spec
# 产物：dist/jianji/jianji.exe + _internal/（frontend 资源随包）
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

hiddenimports = ["backup_db", "reset_password"] + collect_submodules("uvicorn")
version_file = os.environ.get("JIANJI_VERSION_FILE", "")
if version_file and not Path(version_file).is_file():
    raise SystemExit("JIANJI_VERSION_FILE does not exist: " + version_file)

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=[],
    datas=[("../frontend", "frontend"), ("../VERSION", "."),
           ("../LICENSE", "."), ("../THIRD-PARTY-NOTICES.md", "."),
           ("../licenses", "licenses")],
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    # mcp（官方 SDK）2026-11-30 起随主服务分发：远程接入 /mcp 在进程内用它（mcp_http.attach）。
    # 此前把它排除在外，是因为那时只有独立的 mcp_server.py 子进程才 import 它。
    excludes=["pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="jianji",
    debug=False,
    strip=False,
    upx=False,
    console=False,  # 无黑窗：常驻由计划任务拉起，现场看 data/server.log
    version=version_file or None,
)

coll = COLLECT(exe, a.binaries, a.datas, name="jianji")
