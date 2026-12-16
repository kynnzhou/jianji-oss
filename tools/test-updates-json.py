# -*- coding: utf-8 -*-
"""R7 更新系统验证：临时密钥签名 -> 公钥验签 -> 篡改必拒。"""
import base64
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import nacl.signing

ROOT = Path(__file__).resolve().parent.parent

with TemporaryDirectory(prefix="jianji-updates-json-test-") as temp_dir:
    tmp = Path(temp_dir)

    # 假产物
    dist = tmp / "installer"
    dist.mkdir()
    for name in ("JianJi-Setup-9.9.9.exe", "JianJi-fnOS-9.9.9.fpk"):
        (dist / name).write_bytes(b"fake-" + name.encode())
    apk = tmp / "Jianji-Android-9.9.9.apk"
    aab = tmp / "Jianji-Android-9.9.9.aab"
    apk.write_bytes(b"fake-apk")
    aab.write_bytes(b"fake-aab")

    signing_key = nacl.signing.SigningKey.generate()
    pub_hex = signing_key.verify_key.encode().hex()
    env = dict(os.environ, UPDATE_SIGN_KEY=base64.b64encode(signing_key.encode()).decode("ascii"), PYTHONUTF8="1")
    out = tmp / "out"
    notes = dist / "notes.txt"
    notes.write_text("9.9.9 测试发布说明\n- 修复若干", encoding="utf-8")
    cmd = [
        sys.executable, "-X", "utf8", str(ROOT / "tools" / "make-updates-json.py"),
        "--version", "9.9.9", "--repo", "zhouke/jianji-release",
        "--dist", str(dist), "--apk", str(apk), "--aab", str(aab),
        "--notes-file", str(notes), "--out", str(out),
        "--mirrors", "https://ghproxy.net https://gh-proxy.com",
    ]
    result = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8")
    print(result.stdout.strip())
    if result.returncode != 0:
        print("STDERR:", result.stderr)
        raise SystemExit("make-updates-json 失败")

    raw = (out / "updates.json").read_bytes()
    sig = base64.b64decode((out / "updates.json.sig").read_text(encoding="ascii").strip())
    manifest = json.loads(raw)
    verify_key = nacl.signing.VerifyKey(bytes.fromhex(pub_hex))
    verify_key.verify(raw, sig)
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
        verify_key.verify(tampered, sig)
        raise SystemExit("篡改清单竟然验签通过——安全防线失效！")
    except nacl.exceptions.BadSignatureError:
        print("验签（篡改清单）: 正确拒绝")

print("ROUNDTRIP_ALL_PASS")
