# -*- coding: utf-8 -*-
"""跑 release.ps1 -VerifyOnly 全门禁（干净树），完整输出落 release-verify.log。"""
import subprocess

r = subprocess.run(
    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "release.ps1", "-VerifyOnly"],
    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600,
)
out = (r.stdout or "") + (r.stderr or "")
with open("release-verify.log", "w", encoding="utf-8") as f:
    f.write(out)
print("exit", r.returncode)
print("\n".join(out.splitlines()[-25:]))
