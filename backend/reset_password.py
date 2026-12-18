# -*- coding: utf-8 -*-
"""简记 · 应急改密 CLI（2026-09-20，随密保找回体系移除而新增）。

密保找回已下线，忘密的两条路：
  · 普通用户：请管理员在「用户管理 → 重置密码」里重置（admin 会话即可，无需本脚本）；
  · 管理员自己忘密：在**服务器本机**运行本脚本直改数据库（绕过一切鉴权，所以只能本地跑）。

用法（在 backend 目录或用绝对路径）：
  .venv/Scripts/python.exe reset_password.py --user ZhouKe
  .venv/Scripts/python.exe reset_password.py --user ZhouKe --pass 新密码123      # 非交互
  .venv/Scripts/python.exe reset_password.py --user ZhouKe --db D:/bak/data.db  # 指定库文件

行为：
  · 新密码走 main.new_pass_fields（PBKDF2-HMAC-SHA256，自描述格式）——与线上注册/改密同源；
  · 改密成功后**清空该用户全部会话**（强制重新登录）；
  · 密码长度校验与线上一致（≥8 位）。
"""
import argparse
import getpass
import os
import sys
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="简记应急改密（本地直改数据库）")
    ap.add_argument("--user", required=True, help="用户名（users.name）")
    ap.add_argument("--pass", dest="new_pass", default="", help="新密码（缺省则交互式输入，输入不回显）")
    ap.add_argument("--db", default="", help="data.db 路径（缺省用 backend/data.db）")
    args = ap.parse_args(argv)  # argv=None 走 sys.argv（EXE 的 --reset-password 子命令传参进来）

    # 先定库再 import main：DB_PATH 在 import 时按 NOTES_APP_DB 解析，
    # init_db() 也会在 import 时对目标库跑建表/迁移（幂等，无害）。
    if args.db:
        p = Path(args.db)
        if not p.is_file():
            print(f"[错误] 数据库文件不存在: {p}")
            return 2
        os.environ["NOTES_APP_DB"] = str(p.resolve())

    sys.path.insert(0, str(Path(__file__).parent))
    import main  # noqa: E402

    plain = args.new_pass or getpass.getpass(f"用户「{args.user}」的新密码（≥{main.MIN_PASS_LEN} 位，输入不回显）: ")
    try:
        main.check_pass_len(plain)
    except Exception as e:
        print(f"[错误] {getattr(e, 'detail', e)}")
        return 2
    if not args.new_pass and plain != getpass.getpass("再输入一遍确认: "):
        print("[错误] 两次输入不一致")
        return 2

    conn = main.get_db()
    try:
        row = conn.execute("SELECT id, name, role FROM users WHERE name = ?", (args.user,)).fetchone()
        if not row:
            print(f"[错误] 用户不存在: {args.user}（可用 --user 精确匹配 users.name）")
            return 2
        salt, pass_hash = main.new_pass_fields(plain)
        with conn:  # 事务：改哈希 + 清会话要么都成要么都不成
            conn.execute("UPDATE users SET pass_hash = ?, salt = ? WHERE id = ?", (pass_hash, salt, row["id"]))
            n = conn.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],)).rowcount
        print(f"[OK] 已重置「{row['name']}」（role={row['role']}，库={main.DB_PATH}）的密码，"
              f"并清除其 {n} 个登录会话。请用新密码重新登录。")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
