# -*- coding: utf-8 -*-
"""生成 updates.json 清单签名的 Ed25519 密钥对。

私钥必须显式指定到仓库外的安全路径；公钥写入仓库根，客户端用它验证更新清单。
请确保私钥路径仅本人可访问，并单独完成安全备份。

用法（不污染项目 venv）：
  uvx --with pynacl python tools/gen-update-keys.py --private-key <仓库外的安全路径>

密钥轮换时还需更新客户端内置公钥并安排旧公钥兼容过渡期。
"""
import argparse
import base64
from pathlib import Path

from nacl.signing import SigningKey

ROOT = Path(__file__).resolve().parent.parent

parser = argparse.ArgumentParser(description="生成更新清单签名密钥")
parser.add_argument("--private-key", required=True, help="仓库外保存私钥的文件路径")
args = parser.parse_args()
private_path = Path(args.private_key).expanduser().resolve()
if private_path == ROOT or ROOT in private_path.parents:
    raise SystemExit("拒绝将私钥写入源码仓库目录")
if private_path.exists():
    raise SystemExit("私钥目标已存在；为避免覆盖，请另选路径")

sk = SigningKey.generate()
seed = sk.encode()
verify_key = sk.verify_key.encode()
private_path.parent.mkdir(parents=True, exist_ok=True)
private_path.write_text(base64.b64encode(seed).decode("ascii") + "\n", encoding="ascii")
(ROOT / "update-signing.public.key").write_text(verify_key.hex() + "\n", encoding="ascii")
print("公钥已写入仓库根目录；私钥已写入所指定的仓库外路径。")
