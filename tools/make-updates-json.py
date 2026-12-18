# -*- coding: utf-8 -*-
"""CI（GitHub Actions release workflow）专用：生成并签名 updates.json。

输入：三平台产物文件 + 版本号 + 发布说明文件 + 清单签名私钥（env UPDATE_SIGN_KEY，
base64 种子，与 tools/gen-update-keys.py 配对）。
输出：<out>/updates.json 与 <out>/updates.json.sig（ed25519 对清单原始字节的
detached 签名，base64）。契约详见 docs/updates-json.md。

下载地址规则：直连 = https://github.com/<repo>/releases/download/<tag>/<name>，tag 默认
v<version>（正式发版二者一致）；测试标签（如 v1.0.15-test7 挂 1.0.14 产物）必须用 --tag
传真实标签名，否则 URL 404。每个镜像前缀 M（空格分隔，如 https://ghproxy.net）生成
M + 直连 附加到 urls 尾部。
镜像只是不可信管道——客户端逐源下载后统一 SHA-256 校验，清单另有 ed25519 验签，
所以任何镜像篡改都会被拒（docs/updates-json.md「三层防线」）。
"""
import argparse
import base64
import datetime
import hashlib
import json
import os
from pathlib import Path

from nacl.signing import SigningKey

ARTIFACTS = {
    "windows_setup": "JianJi-Setup-{v}.exe",
    "fnos_fpk": "JianJi-fnOS-{v}.fpk",
    "android_apk": "Jianji-Android-{v}.apk",
    "android_aab": "Jianji-Android-{v}.aab",
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True, help="如 1.0.15（不带 v 前缀）")
    ap.add_argument("--tag", default="", help="Release 标签名（默认 v<version>；测试标签须传真实名）")
    ap.add_argument("--repo", required=True, help="公开仓，如 zhouke/jianji-release")
    ap.add_argument("--dist", required=True, help="Windows 产物目录（installer/）")
    ap.add_argument("--apk", required=True)
    ap.add_argument("--aab", required=True)
    ap.add_argument("--notes-file", required=True, help="发布说明文本（UTF-8）")
    ap.add_argument("--out", required=True, help="updates.json 输出目录")
    ap.add_argument("--mirrors", default="", help="镜像前缀，空格分隔")
    args = ap.parse_args()

    key_b64 = os.environ.get("UPDATE_SIGN_KEY", "").strip()
    if not key_b64:
        raise SystemExit("缺少环境变量 UPDATE_SIGN_KEY（base64 ed25519 种子）")
    sk = SigningKey(base64.b64decode(key_b64))

    version = args.version.strip()
    tag = args.tag.strip() or f"v{version}"
    notes = Path(args.notes_file).read_text(encoding="utf-8").strip()
    mirrors = [m.strip().rstrip("/") for m in args.mirrors.split() if m.strip()]

    def urls_for(name: str) -> list:
        direct = f"https://github.com/{args.repo}/releases/download/{tag}/{name}"
        return [direct] + [f"{m}/{direct}" for m in mirrors]

    files = {}
    paths = {
        "windows_setup": Path(args.dist) / ARTIFACTS["windows_setup"].format(v=version),
        "fnos_fpk": Path(args.dist) / ARTIFACTS["fnos_fpk"].format(v=version),
        "android_apk": Path(args.apk),
        "android_aab": Path(args.aab),
    }
    for key, path in paths.items():
        if not path.is_file():
            raise SystemExit(f"缺少产物：{path}")
        data = path.read_bytes()
        name = ARTIFACTS[key].format(v=version)
        files[key] = {
            "name": name,
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
            "urls": urls_for(name),
        }

    manifest = {
        "manifest_version": 1,
        "version": version,
        "channel": "stable",
        "published_at": datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
        "notes": notes,
        "files": files,
    }

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    (out_dir / "updates.json").write_bytes(raw)
    sig = sk.sign(raw).signature
    (out_dir / "updates.json.sig").write_bytes(base64.b64encode(sig) + b"\n")
    print(f"updates.json + updates.json.sig 已生成：{out_dir}（version={version}，{len(mirrors)} 个镜像前缀）")


if __name__ == "__main__":
    main()
