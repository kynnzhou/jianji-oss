# -*- coding: utf-8 -*-
"""R7 更新系统验证：make-updates-json 签名 -> 公钥验签 -> 篡改必拒 的往返实测。"""
import base64
import json
import subprocess
import sys
from pathlib import Path

import nacl.signing

ROOT = Path(__file__).resolve().parent.parent
TMP = ROOT / ".build" / "update-json-test"
TMP.mkdir(parents=True, exist_ok=True)

# 假产物
dist = TMP / "installer"
dist.mkdir(exist_ok=True)
for name in ("JianJi-Setup-9.9.9.exe", "JianJi-fnOS-9.9.9.fpk"):
    (dist / name).write_bytes(b"fake-" + name.encode())
apk = TMP / "Jianji-Android-9.9.9.apk"
aab = TMP / "Jianji-Android-9.9.9.aab"
apk.write_bytes(b"fake-apk")
aab.write_bytes(b"fake-aab")

key = (ROOT / "update-signing.key").read_text(encoding="ascii").strip()
pub_hex = (ROOT / "update-signing.public.key").read_text(encoding="ascii").strip()

env = dict(os_env := __import__("os").environ, UPDATE_SIGN_KEY=key, PYTHONUTF8="1")
cmd = [
    sys.executable, "-X", "utf8", str(ROOT / "tools" / "make-updates-json.py"),
    "--version", "9.9.9", "--repo", "zhouke/jianji-release",
    "--dist", str(dist), "--apk", str(apk), "--aab", str(aab),
    "--notes-file", str(dist / "notes.txt"), "--out", str(TMP / "out"),
    "--mirrors", "https://ghproxy.net https://gh-proxy.com",
]
(dist / "notes.txt").write_text("9.9.9 测试发布说明\n- 修复若干", encoding="utf-8")
r = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8")
print(r.stdout.strip())
if r.returncode != 0:
    print("STDERR:", r.stderr)
    raise SystemExit("make-updates-json 失败")

out = TMP / "out"
raw = (out / "updates.json").read_bytes()
sig = base64.b64decode((out / "updates.json.sig").read_text(encoding="ascii").strip())
manifest = json.loads(raw)

vk = nacl.signing.VerifyKey(bytes.fromhex(pub_hex))
vk.verify(raw, sig)  # 篡改/错钥会抛 BadSignatureError
print("验签（原始清单）: PASS")

files = manifest["files"]
assert files["android_apk"]["urls"][0].endswith("releases/download/v9.9.9/Jianji-Android-9.9.9.apk"), files["android_apk"]["urls"]
assert files["android_apk"]["urls"][1] == "https://ghproxy.net/" + files["android_apk"]["urls"][0]
assert len(files["windows_setup"]["sha256"]) == 64
assert manifest["notes"].startswith("9.9.9")
print("镜像 URL 生成 / 哈希字段 / 说明提取: PASS")

# 篡改必拒：改一个字节
tampered = raw.replace(b"9.9.9", b"9.9.10")
try:
    vk.verify(tampered, sig)
    raise SystemExit("篡改清单竟然验签通过——安全防线失效！")
except Exception:
    print("验签（篡改清单）: 正确拒绝")

import shutil
shutil.rmtree(TMP, ignore_errors=True)
print("ROUNDTRIP_ALL_PASS")
