# -*- coding: utf-8 -*-
"""生成 updates.json 清单签名的 ed25519 密钥对（R7 更新系统一期）。

私钥 → 仓库根 update-signing.key（.gitignore 已排除；内容粘贴进 GitHub 私有仓
secrets 的 UPDATE_SIGN_KEY，同时并入 keystore 备份 zip 流程离机保存）。
公钥 → update-signing.public.key（可入库；三端客户端内置它验签清单）。

用法（不污染项目 venv）：uvx --with pynacl python tools\\gen-update-keys.py
重跑会覆盖生成新密钥——密钥轮换就是这么做的，但轮换后需同步更新 secrets 与
客户端内置公钥（随下一次客户端更新下发），并让旧公钥兼容一个过渡期。
"""
import base64
from pathlib import Path

from nacl.signing import SigningKey

ROOT = Path(__file__).resolve().parent.parent

sk = SigningKey.generate()
seed = sk.encode()                      # 32 字节种子即私钥本体
verify_key = sk.verify_key.encode()     # 32 字节公钥

priv_b64 = base64.b64encode(seed).decode("ascii")
pub_hex = verify_key.hex()

(ROOT / "update-signing.key").write_text(priv_b64 + "\n", encoding="ascii")
(ROOT / "update-signing.public.key").write_text(pub_hex + "\n", encoding="ascii")
print("UPDATE_SIGN_KEY（secrets 用，base64）:", priv_b64)
print("公钥（客户端内置，hex）    :", pub_hex)
print("已写入 update-signing.key / update-signing.public.key（仓库根，前者已 gitignore）")
