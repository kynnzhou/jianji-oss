"""简记后端 API 测试（数据库升级后固化）

运行：backend\\.venv\\Scripts\\python -m unittest tests.test_api -v
（或双击 backend\\run_tests.bat）
用 NOTES_APP_DB 环境变量隔离测试库，用 JIANJI_DATA_DIR 隔离数据目录，
两者都不碰 backend/data.db 与 backend/data/（备份、附件、日志）。

2026-08-22 审计后调整：
- 客户端从 starlette TestClient 换成零依赖的 tests/asgi_client.AsgiClient
  （starlette 1.x 的 TestClient 要 httpx2，本项目没装 → 整套测试曾静默失效）。
- 新增 TestStaticRoot 守卫用例（锁静态目录暴露）；TestY_BridgeAuthz 桥越权守卫
  随 Obsidian 同步桥整体移除（2026-09-20 方案 A）。
"""
import hashlib
import importlib
import datetime
import inspect
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

TEST_DB = Path(tempfile.gettempdir()) / "jianji-test.db"
TEST_DB2 = Path(tempfile.gettempdir()) / "jianji-test2.db"
TEST_VAULT = Path(tempfile.gettempdir()) / "jianji-test-vault"
TEST_DATA = Path(tempfile.gettempdir()) / "jianji-test-data"

os.environ["NOTES_APP_DB"] = str(TEST_DB)
# 数据目录也必须隔离：DATA_DIR 决定启动冷备、附件目录与 webhook/server 日志的落点。
# 只隔离库不隔离目录，实测跑一次单测会往真实 backend/data/backup 落 2 个 pre-migration
# 快照、往真实 backend/data/attachments 落测试 PNG（2026-09-29 清理时坐实）——而且发生在
# `import main` 的 init_db 阶段，早于任何用例内的打桩，所以只能在这里拦。
TEST_DATA.mkdir(parents=True, exist_ok=True)
os.environ["JIANJI_DATA_DIR"] = str(TEST_DATA)
if TEST_DB.exists():
    TEST_DB.unlink()

import main  # noqa: E402
from tests.asgi_client import AsgiClient as TestClient  # noqa: E402

# 测试期隔离 AI 配置与后台 OCR。普通用例不连接真实上游；专项 OCR 用例同步调用原函数并 mock 上游。
def _isolate_test_ai(host, config_path):
    host.CONFIG_PATH = config_path
    host.AI_CFG.clear()
    real_ocr_async = host._ocr_async
    submit = host._OCR_EXECUTOR.submit

    def submit_without_background_ocr(fn, *args, **kwargs):
        if fn is real_ocr_async:
            return submit(lambda: None)
        return submit(fn, *args, **kwargs)

    host._OCR_EXECUTOR.submit = submit_without_background_ocr
    host._ocr_upstream = lambda _cfg, _data, _mime: ""


_REAL_OCR_ASYNC = main._ocr_async
_isolate_test_ai(main, TEST_DATA / "config.test.yaml")


class TestTestHarnessIsolation(unittest.TestCase):
    def test_reapplied_ocr_stub_drops_only_background_ocr(self):
        from types import SimpleNamespace

        class Executor:
            def __init__(self):
                self.submitted = []

            def submit(self, fn, *args, **kwargs):
                self.submitted.append((fn, args, kwargs))
                return len(self.submitted)

        ocr = lambda *_args: None
        other = lambda *_args: None
        executor = Executor()
        host = SimpleNamespace(CONFIG_PATH=None, AI_CFG={"api_key": "host-secret"},
                               _ocr_async=ocr, _OCR_EXECUTOR=executor, _ocr_upstream=None)
        config_path = TEST_DATA / "guard-config.yaml"

        _isolate_test_ai(host, config_path)
        host._OCR_EXECUTOR.submit(ocr, "attachment")
        host._OCR_EXECUTOR.submit(other, "task")

        self.assertEqual(host.CONFIG_PATH, config_path)
        self.assertEqual(host.AI_CFG, {})
        self.assertEqual(executor.submitted[0][1:], ((), {}))
        self.assertEqual(executor.submitted[1], (other, ("task",), {}))

# 测试期把 PBKDF2 迭代数降到 1000：真实配置 600k 单次约 160ms，全套几十次登录会从
# 2 秒拖到十几秒。真实配置值本身由 TestV_PasswordHashing.test_58 单独断言。
main.PBKDF2_ITERATIONS = 1000
# 第十三轮·B1：argon2 生产档（RFC_9106_LOW_MEMORY：64MiB/t3）单次 ~70ms，测试换轻档
# （t1/19MiB——仍真 argon2id，只是参数小；needs_rehash 与 _PH 自洽，语义不变）。
from argon2 import PasswordHasher  # noqa: E402
main._PH = PasswordHasher(time_cost=1, memory_cost=19456, parallelism=1)


def sha256(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


ADMIN_H = None  # test_02 设置：周可（admin）的鉴权头；后续测试按字母序依赖它注册新用户


class TestAuth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)

    def test_01_routes_registered(self):
        routes = {r.path for r in main.app.routes}
        for p in ("/api/health", "/api/auth/login", "/api/auth/register", "/api/notes",
                  "/api/notes/sync", "/api/export/all"):
            self.assertIn(p, routes, f"路由缺失: {p}")
        health = self.client.get("/api/health").json()
        self.assertEqual(health["appVersion"], (BACKEND.parent / "VERSION").read_text(encoding="utf-8").strip())
        self.assertEqual(health["schemaVersion"], main.DB_SCHEMA_VERSION)
        conn = main.get_db()
        try:
            stored = conn.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()["value"]
        finally:
            conn.close()
        self.assertEqual(int(stored), main.DB_SCHEMA_VERSION)

    def test_02_register_first_is_admin_and_login(self):
        global ADMIN_H
        salt = secrets.token_hex(16)
        r = self.client.post("/api/auth/register", json={
            "name": "周可", "pass": "pass1234",
            "securityQuestion": "q", "securityAnswerHash": "h"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["user"]["role"], "admin")
        r = self.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(d["token"] and d["user"]["name"] == "周可")
        ADMIN_H = {"X-Auth-Token": d["token"]}
        self.assertEqual(self.client.post("/api/auth/login", json={"name": "周可", "pass": "wrong"}).status_code, 401)

    def test_03_notes_roundtrip_chinese_and_tags(self):
        salt = secrets.token_hex(16)
        self.client.post("/api/auth/register", json={
            "name": "笔记用户", "pass": "pass1234",
            "securityQuestion": "", "securityAnswerHash": ""}, headers=ADMIN_H)
        token = self.client.post("/api/auth/login", json={"name": "笔记用户", "pass": "pass1234"}).json()["token"]
        H = {"X-Auth-Token": token}
        r = self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "nb1", "name": "工作", "createdAt": 1}],
            "upsertNotes": [{"id": "n1", "notebookId": "nb1", "title": "会议纪要", "content": "中文内容",
                             "tags": ["工作", "重要"], "titleEdited": True, "obsidianPath": "",
                             "createdAt": 1, "updatedAt": 2}],
            "deleteNotebookIds": [], "deleteNoteIds": []}, headers=H)
        self.assertEqual(r.status_code, 200)
        d = self.client.get("/api/notes", headers=H).json()
        self.assertEqual(d["notes"][0]["content"], "中文内容")
        self.assertEqual(d["notes"][0]["tags"], ["工作", "重要"])

    def test_04_cyrb53_legacy_login(self):
        """老数据 cyrb53 hash（前端降级算法）→ 明文登录，Python 重算匹配"""
        conn = main.get_db()
        try:
            conn.execute(
                "INSERT INTO users (id,name,role,obsidian,salt,pass_hash,security_question,security_answer_hash,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                ("old1", "老用户", "user", 1, "s1", "ce509553b02b9ffe", "", "", 1))  # cyrb53('s1:pass123')
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.client.post("/api/auth/login", json={"name": "老用户", "pass": "pass123"}).status_code, 200)
        self.assertEqual(self.client.post("/api/auth/login", json={"name": "老用户", "pass": "bad"}).status_code, 401)

    def test_05_change_pass_plain_and_forgot(self):
        """改密（明文 newPass）。密保找回体系 2026-09-20 移除：forgot 端点已 404。"""
        salt = secrets.token_hex(16)
        self.client.post("/api/auth/register", json={
            "name": "改密用户", "pass": "old1pass12"}, headers=ADMIN_H)
        token = self.client.post("/api/auth/login", json={"name": "改密用户", "pass": "old1pass12"}).json()["token"]
        H = {"X-Auth-Token": token}
        r = self.client.post("/api/auth/change-pass", json={"oldPass": "old1pass12", "newPass": "np456789"}, headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.post("/api/auth/login", json={"name": "改密用户", "pass": "np456789"}).status_code, 200)
        self.assertEqual(self.client.post("/api/auth/login", json={"name": "改密用户", "pass": "old1pass12"}).status_code, 401)
        # 密保找回端点已移除 → 404（忘密走 admin 重置 / reset_password.py CLI）
        self.assertIn(self.client.post("/api/auth/forgot", json={
            "name": "改密用户", "answer": "旺财", "newPass": "fg987654"}).status_code, (404, 405),
            "M1b 挂载后未知 POST 为 405，语义同为端点已除")
        # 错误旧密码 → 401（前端映射为「当前密码错误」）
        self.assertEqual(self.client.post("/api/auth/change-pass",
                         json={"oldPass": "wrong", "newPass": "x123"}, headers=H).status_code, 401)

    def test_05b_cyrb53_user_change_pass(self):
        """局域网场景：库里是 cyrb53 hash（前端降级产物）→ 明文改密后端双格式验证旧密码"""
        conn = main.get_db()
        try:
            conn.execute(
                "INSERT INTO users (id,name,role,obsidian,salt,pass_hash,security_question,security_answer_hash,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                ("cy1", "局域网用户", "user", 1, "s1", "ce509553b02b9ffe", "", "", 1))  # cyrb53('s1:pass123')
            conn.commit()
        finally:
            conn.close()
        tok = self.client.post("/api/auth/login", json={"name": "局域网用户", "pass": "pass123"}).json()["token"]
        r = self.client.post("/api/auth/change-pass", json={"oldPass": "pass123", "newPass": "new789999"},
                             headers={"X-Auth-Token": tok})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.post("/api/auth/login", json={"name": "局域网用户", "pass": "new789999"}).status_code, 200)

    def test_05c_security_endpoints_removed(self):
        """密保找回体系 2026-09-20 移除：set-security / forgot 端点均 404；
        注册请求多带的密保字段被忽略（老客户端兼容），不再落库。"""
        salt = secrets.token_hex(16)
        self.client.post("/api/auth/register", json={
            "name": "密保用户", "pass": "pass1234",
            "securityQuestion": "宠物", "securityAnswerHash": sha256("jianji-security:旺财")}, headers=ADMIN_H)
        tok = self.client.post("/api/auth/login", json={"name": "密保用户", "pass": "pass1234"}).json()["token"]
        H = {"X-Auth-Token": tok}
        self.assertIn(self.client.post("/api/auth/set-security",
                         json={"question": "宠物名", "answer": "旺财"}, headers=H).status_code, (404, 405))
        self.assertIn(self.client.post("/api/auth/forgot",
                         json={"name": "密保用户", "answer": "旺财", "newPass": "sec123456"}).status_code, (404, 405))
        # 多传的密保字段未落库（列保留但不再写入；第四轮起注册 INSERT 整列移除 → NULL）
        conn = main.get_db()
        try:
            row = conn.execute("SELECT security_question, security_answer_hash FROM users WHERE name = '密保用户'").fetchone()
            self.assertIsNone(row["security_question"])
            self.assertIsNone(row["security_answer_hash"])
        finally:
            conn.close()

    def test_10_pass_min_length(self):
        """密码最小长度（2026-08-24 审计后新增）：后端四个设密入口统一 ≥8 位，前端可被绕过所以后端为准"""
        c2 = TestClient(main.app)
        # 注册：短密码 → 400
        r = c2.post("/api/auth/register", json={"name": "短密甲", "pass": "1234567"}, headers=ADMIN_H)
        self.assertEqual(r.status_code, 400, "注册 7 位密码被拒")
        self.assertIn("至少 8 位", r.json()["detail"])
        # 注册：8 位 → 成功（边界值）；多带的密保字段被忽略（2026-09-20 下线）
        r = c2.post("/api/auth/register", json={"name": "短密乙", "pass": "12345678",
                                                "securityQuestion": "宠物", "securityAnswer": "旺财"}, headers=ADMIN_H)
        self.assertEqual(r.status_code, 200, "8 位密码边界值通过")
        uid = c2.post("/api/auth/login", json={"name": "短密乙", "pass": "12345678"}).json()["token"]
        # 改密：短新密码 → 400
        r = c2.post("/api/auth/change-pass", json={"oldPass": "12345678", "newPass": "abc"},
                    headers={"X-Auth-Token": uid})
        self.assertEqual(r.status_code, 400, "改密 3 位新密码被拒")
        # 找回端点已移除（2026-09-20）→ 404；忘密走 admin 重置 / reset_password.py
        self.assertIn(c2.post("/api/auth/forgot", json={"name": "短密乙", "answer": "旺财", "newPass": "1234567"}).status_code, (404, 405))
        # 管理员重置：短密码 → 400
        target = c2.post("/api/auth/login", json={"name": "短密乙", "pass": "12345678"}).json()["user"]["id"]
        r = c2.put(f"/api/users/{target}", json={"pass": "abc"}, headers=ADMIN_H)
        self.assertEqual(r.status_code, 400, "管理员重置 3 位密码被拒")
        # 第十三轮·B1：旧 passHash 通道已关闭——只带 passHash/salt（无明文 pass）→ 400
        r = c2.post("/api/auth/register", json={"name": "哈希丙", "passHash": "deadbeef", "salt": "h"}, headers=ADMIN_H)
        self.assertEqual(r.status_code, 400, "旧 passHash 通道已关闭，缺明文 pass 应被拒")
        # 登录不受影响（登录不设新密码）
        self.assertEqual(c2.post("/api/auth/login", json={"name": "短密乙", "pass": "12345678"}).status_code, 200)


class TestUserAdmin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)

    def test_06_admin_manage_and_protection(self):
        # 用 test_02 的周可（admin）鉴权头做管理操作
        admin_id = self.client.get("/api/me", headers=ADMIN_H).json()["user"]["id"]
        r = self.client.post("/api/auth/register", json={
            "name": "普通甲", "pass": "pa1pass123", "securityQuestion": "", "securityAnswerHash": ""}, headers=ADMIN_H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["user"]["role"], "user")
        uid = r.json()["user"]["id"]
        self.assertEqual(self.client.delete(f"/api/users/{uid}", headers=ADMIN_H).status_code, 200)
        self.assertEqual(self.client.delete(f"/api/users/{admin_id}", headers=ADMIN_H).status_code, 400)  # 不能删自己

    def test_09_user_cannot_change_own_password_via_put(self):
        """PUT /api/users/<自己> 不得绕过 change-pass 的旧密码校验（2026-08-22 审计修复）。

        修复前：普通用户可以 PUT 自己的 passHash+salt 直接换密码，不需要旧密码 →
        任何拿到会话 token 的人都能改密并把账号原主锁在门外。
        """
        self.client.post("/api/auth/register", json={
            "name": "自助改密用户", "pass": "orig1pass1",
            "securityQuestion": "", "securityAnswerHash": ""}, headers=ADMIN_H)
        d = self.client.post("/api/auth/login", json={"name": "自助改密用户", "pass": "orig1pass1"}).json()
        H = {"X-Auth-Token": d["token"]}
        uid = d["user"]["id"]

        r = self.client.put(f"/api/users/{uid}", json={"pass": "hacked"}, headers=H)
        self.assertEqual(r.status_code, 403, "普通用户不得经 PUT 直接改自己口令")
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "自助改密用户", "pass": "hacked"}).status_code, 401, "新口令不得生效")
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "自助改密用户", "pass": "orig1pass1"}).status_code, 200, "原口令必须仍然有效")
        # 密保字段已随找回体系移除（2026-09-20）：多带的字段被忽略，响应 200 但不落库
        self.assertEqual(self.client.put(f"/api/users/{uid}",
                         json={"securityAnswerHash": "x"}, headers=H).status_code, 200)
        # 正规路径不受影响
        self.assertEqual(self.client.post("/api/auth/change-pass",
                         json={"oldPass": "orig1pass1", "newPass": "good2pass"}, headers=H).status_code, 200)
        # 用户名收归管理员（2026-10-06 方案 A）：普通用户自助改名 → 403
        self.assertEqual(self.client.put(f"/api/users/{uid}", json={"name": "自助改密用户2"}, headers=H).status_code, 403)
        # 管理员重置他人密码仍然可以（名字未变——改名已收归管理员）
        self.assertEqual(self.client.put(f"/api/users/{uid}",
                         json={"pass": "byadmin123"}, headers=ADMIN_H).status_code, 200)
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "自助改密用户", "pass": "byadmin123"}).status_code, 200)


    def test_09b_rename_admin_only(self):
        """用户名=登录凭据的一半，收归管理员（2026-10-06 方案 A）。

        普通用户自助改名 → 403 且名字不变；admin 改他人 → 200 且新名可登录；
        admin 改自己 → 200。与密码治理同构：盗号者改不了密码也不能改名搅乱身份。
        """
        # 独立运行（-k 过滤）时 test_02 未跑、库里无 admin：自建，保证「普通用户」真是普通用户
        global ADMIN_H
        if ADMIN_H is None:
            r0 = self.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            self.assertEqual(r0.status_code, 200)
            d0 = self.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"}).json()
            ADMIN_H = {"X-Auth-Token": d0["token"]}
        self.client.post("/api/auth/register", json={
            "name": "改名守卫用户", "pass": "rename-pw-1"}, headers=ADMIN_H)
        d = self.client.post("/api/auth/login", json={"name": "改名守卫用户", "pass": "rename-pw-1"}).json()
        H = {"X-Auth-Token": d["token"]}
        uid = d["user"]["id"]

        # 普通用户自助改名 → 403，名字保持原样
        r = self.client.put(f"/api/users/{uid}", json={"name": "仿冒管理员"}, headers=H)
        self.assertEqual(r.status_code, 403, "普通用户不得自助改名")
        me = self.client.get("/api/me", headers=H).json()
        self.assertEqual(me["user"]["name"], "改名守卫用户", "名字必须未被改动")

        # admin 改他人 → 200，新名可登录、旧名失效
        self.assertEqual(self.client.put(f"/api/users/{uid}",
                         json={"name": "管理员赐名"}, headers=ADMIN_H).status_code, 200)
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "改名守卫用户", "pass": "rename-pw-1"}).status_code, 401, "旧名不得再登录")
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "管理员赐名", "pass": "rename-pw-1"}).status_code, 200, "新名可登录")

        # admin 改自己 → 200（设置页自助按钮仅对 admin 可见）；改完还原，后续测试依赖「周可」
        admin_id = self.client.get("/api/me", headers=ADMIN_H).json()["user"]["id"]
        self.assertEqual(self.client.put(f"/api/users/{admin_id}",
                         json={"name": "周可临时名"}, headers=ADMIN_H).status_code, 200)
        self.assertEqual(self.client.put(f"/api/users/{admin_id}",
                         json={"name": "周可"}, headers=ADMIN_H).status_code, 200)

    def test_09c_display_name(self):
        """Round41 登录名/显示名分离：显示名自己可改（空串清除、可重复、≤40 字）、
        admin 可改他人；登录名全程不动（原名仍可登录）；审计留 user.display_rename。
        -k 单跑时 test_02 未执行 → 自建 admin 兜底（沿 test_09b 模式）。"""
        global ADMIN_H
        if ADMIN_H is None:
            r0 = self.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            self.assertEqual(r0.status_code, 200)
            d0 = self.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"}).json()
            ADMIN_H = {"X-Auth-Token": d0["token"]}
        self.client.post("/api/auth/register", json={
            "name": "显示名用户", "pass": "display-pw-1"}, headers=ADMIN_H)
        d = self.client.post("/api/auth/login", json={"name": "显示名用户", "pass": "display-pw-1"}).json()
        H = {"X-Auth-Token": d["token"]}
        uid = d["user"]["id"]
        self.assertIsNone(d["user"]["displayName"], "初始 displayName 应为 null")

        # 自己设显示名 → /api/me 返回；登录名不动
        self.assertEqual(self.client.put(f"/api/users/{uid}",
                         json={"displayName": "小显示"}, headers=H).status_code, 200)
        me = self.client.get("/api/me", headers=H).json()["user"]
        self.assertEqual(me["displayName"], "小显示")
        self.assertEqual(me["name"], "显示名用户", "登录名不得被显示名请求改动")

        # 显示名允许重复（正统做法）；40 字上限
        self.client.post("/api/auth/register", json={
            "name": "显示名第二人", "pass": "display-pw-2"}, headers=ADMIN_H)
        d2 = self.client.post("/api/auth/login", json={
            "name": "显示名第二人", "pass": "display-pw-2", "mode": "token"}).json()
        self.assertEqual(self.client.put(f"/api/users/{d2['user']['id']}",
                         json={"displayName": "小显示"}, headers={"X-Auth-Token": d2["token"]}).status_code, 200)
        self.assertEqual(self.client.put(f"/api/users/{uid}",
                         json={"displayName": "x" * 41}, headers=H).status_code, 400)

        # 空串清除 → displayName 回 None；登录名不变、原名仍可登录
        self.assertEqual(self.client.put(f"/api/users/{uid}",
                         json={"displayName": ""}, headers=H).status_code, 200)
        me = self.client.get("/api/me", headers=H).json()["user"]
        self.assertIsNone(me["displayName"])
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "显示名用户", "pass": "display-pw-1"}).status_code, 200)

        # admin 改他人显示名 → 200 + 审计 user.display_rename；普通用户改他人 → 403（既有守卫）
        self.assertEqual(self.client.put(f"/api/users/{uid}",
                         json={"displayName": "管理员赐显示名"}, headers=ADMIN_H).status_code, 200)
        self.assertEqual(self.client.put(f"/api/users/{d2['user']['id']}",
                         json={"displayName": "越权"}, headers=H).status_code, 403)
        audit = self.client.get("/api/audit?target=" + uid, headers=ADMIN_H).json()
        self.assertTrue(any(a["action"] == "user.display_rename" for a in audit.get("items", [])),
                        "审计须有 user.display_rename")


class TestStaticRoot(unittest.TestCase):
    """静态服务根目录守卫（2026-08-22 审计修复）。

    修复前 http.server 挂的是项目根，导致 http://<host>:8008/backend/data.db
    可无任何鉴权下载整个数据库（含全部口令哈希、会话 token、笔记明文）。
    修复方式是把静态根收窄到 frontend/，因此这里锁住「frontend/ 里只有前端三件套」。
    """

    def test_30_frontend_dir_has_only_frontend_assets(self):
        root = BACKEND.parent / "frontend"
        self.assertTrue(root.is_dir(), "frontend/ 必须存在：启动脚本与 watchdog 都依赖它")
        allowed = {".html", ".css", ".js", ".json", ".png"}  # 阶段三：PWA（manifest/图标）属合法前端静态资源
        # 2026-12-25 湖山界面：登录页插画（lake.webp）与页标（lake-sun.svg）只放行这两个文件名——
        # frontend/ 根目录是无鉴权对外发布的静态根，别的 .webp / .svg 仍算越界
        named = {"lake.webp", "lake-sun.svg"}
        offenders = sorted(p.name for p in root.iterdir()
                           if p.is_file() and p.suffix.lower() not in allowed and p.name not in named)
        self.assertEqual(offenders, [], f"frontend/ 只应放前端静态资源，发现 {offenders}")
        # 阶段1：vendor/ 放本地第三方库（hljs 等零构建依赖）；
        # Round28 W1：vendor/katex/（公式渲染本地库）为白名单子目录，内含 js/css/woff2。
        # Round54：skills/ 放给 AI 客户端的使用说明技能包（设置页下载、MCP 资源、静态地址三处出口读的都是它）。
        subdirs = sorted(p.name for p in root.iterdir() if p.is_dir())
        self.assertEqual(subdirs, ["skills", "vendor"], f"frontend/ 只允许 vendor/ 与 skills/ 两个子目录，发现 {subdirs}")
        # skills/ 是白名单子目录：只许 jianji/SKILL.md 这一个文件——别的东西往这里放等于无鉴权对外发布
        skill_files = sorted(str(p.relative_to(root / "skills")).replace("\\", "/")
                             for p in (root / "skills").rglob("*") if p.is_file())
        self.assertEqual(skill_files, ["jianji/SKILL.md"], f"skills/ 只放 jianji/SKILL.md，发现 {skill_files}")
        self.assertFalse((root / "skills" / "jianji" / "SKILL.md").read_bytes().startswith(b"\xef\xbb\xbf"), "UTF-8 不带 BOM")
        vendor_files = [p for p in (root / "vendor").iterdir() if p.is_file()]
        vendor_offenders = sorted(p.name for p in vendor_files if p.suffix.lower() not in (".js", ".woff2"))
        self.assertEqual(vendor_offenders, [], f"vendor/ 只放 .js/.woff2 本地资源，发现 {vendor_offenders}")
        katex = root / "vendor" / "katex"
        self.assertTrue(katex.is_dir(), "vendor/katex/ 公式渲染本地库缺失（shared.js katexEnhance 依赖）")
        katex_kinds = {p.suffix.lower() for p in katex.rglob("*") if p.is_file()}
        self.assertEqual(katex_kinds, {".js", ".css", ".woff2"},
                         f"vendor/katex/ 只放 .js/.css/.woff2，发现 {sorted(katex_kinds)}")
        self.assertTrue((root / "index.html").is_file())
        self.assertTrue((root / "style.css").is_file())

    def test_32_index_html_is_the_single_source_of_script_order(self):
        """index.html 的 <script> 序列是拆分后加载顺序的唯一权威来源。
        新增 .js 却忘了挂进 index.html → 页面会静默少一块功能（前端测试也会跟着漏测）。
        sw.js 是 Service Worker（由浏览器脚本注册加载，不走 <script>），不在比对范围。
        vendor/ 下的本地库（hljs 等）也必须挂载在 index.html 里（阶段1）。"""
        root = BACKEND.parent / "frontend"
        html = (root / "index.html").read_text(encoding="utf-8")
        listed = re.findall(r'<script\s+src="([^"]+)"></script>', html)
        # share.js 由 share.html 挂载、admin.js 由 admin.html 挂载（分享页/控制台专属，
        # 不在 index.html 的加载序列里）；sw.js 自注册
        # Round67：mobile.js 由 mobile.html（「手机上用」扫码落地页）挂载，同理不进 index 的序列
        # Round68：admin-registration.js 由 admin.html（控制台「注册」栏）挂载，同理；auth-registration.js
        # 是登录卡片上的，挂在 index.html 里
        # 2026-12-25 湖山界面：admin-details.js（用户详情抽屉，自 admin.js 拆出）由 admin.html 挂载，同理
        # 2026-12-25 R74–R76 Vue 渐进迁移：vendor/jianji-ui/workspace.js 由 index.html 挂载，admin.js 由 admin.html 挂载
        # Round28 W1：vendor/katex/（公式渲染）与 Round31 W2 新模块一并计入磁盘清单
        on_disk = sorted([p.name for p in root.glob("*.js") if p.name not in ("sw.js", "share.js", "admin.js", "mobile.js", "admin-registration.js", "admin-details.js")] +
                         ["vendor/" + p.name for p in (root / "vendor").glob("*.js")] +
                         ["vendor/jianji-ui/" + p.name for p in (root / "vendor" / "jianji-ui").glob("*.js") if p.name != "admin.js"] +
                         ["vendor/katex/" + p.name for p in (root / "vendor" / "katex").glob("*.js")])
        self.assertEqual(sorted(listed), on_disk,
                         f"index.html 挂载的脚本与磁盘 .js 不一致：挂载={sorted(listed)} 磁盘={on_disk}")
        # 登记为「控制台专属」的脚本必须真的挂在 admin.html 上——排除元组不能变成漏挂的掩护
        admin_html = (root / "admin.html").read_text(encoding="utf-8")
        for page_script in ("admin.js", "admin-registration.js", "admin-details.js", "vendor/jianji-ui/admin.js"):
            self.assertIn(f'<script src="{page_script}"', admin_html, f"admin.html 必须挂载 {page_script}")
        self.assertNotIn("vendor/jianji-ui/workspace.js", admin_html, "admin.html 不得引入工作区 Vue 包")
        for single_page in ("share.html", "mobile.html"):
            page_html = (root / single_page).read_text(encoding="utf-8")
            self.assertNotIn("vendor/jianji-ui/", page_html, f"{single_page} 不得引入 Vue 包")
        self.assertEqual(listed[0], "boot.js", "主题预置必须在 head 最先同步加载（防暗色白闪）")
        self.assertEqual(listed[1], "vendor/hljs.min.js", "本地库先于应用脚本加载（core.js 在其后面第一位）")
        self.assertEqual(listed[2], "vendor/katex/katex.min.js", "KaTeX 本地库在 shared.js 之前（katexEnhance 可选依赖）")
        self.assertEqual(listed[3], "vendor/jianji-ui/workspace.js", "工作区 Vue 界面包（R74–R76）在 shared.js 之前加载")
        self.assertEqual(listed[4], "shared.js", "跨页单源原语（R7 审计 D3-002）先于 core.js")
        # 2026-11 安全专项修复：公式/图表增强自 shared.js 拆出（单文件 300 行上限），必须紧跟其后
        self.assertEqual(listed[listed.index("shared.js") + 1], "markdown-extras.js",
                         "markdown-extras.js 依赖 shared.js 的 esc，必须紧随其后加载")
        cm6 = listed.index("cm6-pure.js")
        self.assertEqual(listed[cm6:cm6 + 4], ["cm6-pure.js", "cm6-live.js", "cm6-ta.js", "cm6-editor.js"],
                         "Round35 B1：CM6 门面四件套按依赖序加载（pure→live→ta→editor；vendor/cm6 产物由门面异步注入，不走 script 标签）")
        self.assertEqual(listed[cm6 + 4], "core.js", "core.js 紧随门面四件套（纯函数，被其余文件依赖）")
        # 剪藏书签接收端：定义在 users.js（loginAs 里调用）之后、任何业务脚本之前即可，且不得缺席
        self.assertLess(listed.index("users.js"), listed.index("clip-bridge.js"), "clip-bridge.js 必须入列加载")
        self.assertEqual(listed[-3], "efficiency.js",
                         "efficiency.js 倒数第三加载（命令面板/SSE/补全，DOMContentLoaded 在 events.js init 之后）")
        self.assertEqual(listed[-2], "events-toolbar.js",
                         "events-toolbar.js 必须最后加载（Round28 W1 编辑器浮层，运行时解析 execFormat 等跨文件符号）")
        self.assertEqual(listed[-1], "tail.js", "SW 注册收尾（2026-09-21 随 CSP 外置）")
        self.assertNotIn("app.js", [p.name for p in root.glob("*.js")], "app.js 已拆分，不应再存在")

    def test_32b_shared_globals_are_defined(self):
        """M1 回归：跨文件共享的全局（API_BASE 等）消费点存在时定义必须在——
        2026-09-23 曾把 const API_BASE 随旧同源逻辑一并删除，5 个 raw fetch 调用点全炸。"""
        root = BACKEND.parent / "frontend"
        api_src = (root / "api.js").read_text(encoding="utf-8")
        users = [p.name for p in root.glob("*.js")
                 if p.name != "api.js" and "API_BASE" in p.read_text(encoding="utf-8")]
        if users:
            self.assertIn("const API_BASE", api_src,
                          f"{users} 仍引用 API_BASE，api.js 必须保留定义")

    def test_33_static_server_is_no_cache_and_root_locked(self):
        """M1b 单服务合并：静态职责并入 main.py——根写死 frontend/ + no-cache + CSP。

        2026-08-22 教训（原 frontend_server.py 时代）：裸 http.server 不发 Cache-Control，
        缓存里的旧 index.html 会去请求已删除的脚本 → 整页无 JS，像「改了没生效」。
        合并后该职责由 main.py 的 _cache_headers_mw + StaticFiles 挂载继承，
        frontend_server.py 已退役（不得复活）。
        """
        root = BACKEND.parent
        self.assertFalse((root / "frontend_server.py").exists(), "M1b 后 frontend_server.py 应已退役")
        src = (root / "backend" / "main.py").read_text(encoding="utf-8")
        self.assertIn("no-cache", src, "静态响应必须下发 Cache-Control: no-cache")
        self.assertIn('APP_DIR.parent / "frontend"', src, "静态根必须写死为仓库内 frontend/ 目录")
        self.assertIn("拒绝启动", src, "frontend/ 缺失必须拒绝启动（防误挂项目根）")
        self.assertIn("StaticFiles(directory=str(FRONTEND_DIR)", src, "静态挂载点必须存在")
        self.assertNotIn("CORSMiddleware", src, "同源合并后 CORS 中间件不得复活")

        def code_only(text, comment_prefixes):
            """剔掉注释行 —— 注释里提到 http.server 是在解释历史，不算实际调用。"""
            return "\n".join(
                line for line in text.split("\n")
                if not any(line.strip().upper().startswith(p) for p in comment_prefixes)
            )

        for name, prefixes in (("启动简记.bat", ("REM", "::")),
                               ("restart.bat", ("REM", "::")),
                               ("watchdog.py", ("#",))):
            text = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("frontend_server.py", code_only(text, prefixes),
                             f"{name} 不得再拉起已退役的 frontend_server.py")
            self.assertNotIn("http.server", code_only(text, prefixes),
                             f"{name} 的实际命令里不应再出现 http.server（会同时丢掉 no-cache 与根目录约束）")

    def test_31_no_sensitive_files_reachable_from_static_root(self):
        root = BACKEND.parent / "frontend"
        for pattern in ("*.db", "*.db-wal", "*.db-shm", "*.yaml", "*.yml", "*.py", "*.bat", "*.log"):
            self.assertEqual(list(root.rglob(pattern)), [],
                             f"frontend/ 内不得出现 {pattern}（会被 http.server 直接对外提供）")
        for leaked in ("backend", ".git", "data", "tests"):
            self.assertFalse((root / leaked).exists(), f"frontend/{leaked} 不应存在")


class TestV_PasswordHashing(unittest.TestCase):
    """口令与密保哈希：PBKDF2 + 登录无感迁移 + 停止下发哈希
    （2026-08-22 第三批：把 cyrb53 与单轮 SHA-256 清出库存）"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)

    def _stored(self, name):
        conn = main.get_db()
        try:
            r = conn.execute("SELECT pass_hash, salt, security_answer_hash FROM users WHERE name = ?",
                             (name,)).fetchone()
        finally:
            conn.close()
        return r

    def test_50_register_with_plaintext_stores_argon2(self):
        r = self.client.post("/api/auth/register", json={
            "name": "明文注册用户", "pass": "plain-pw-1",
            "securityQuestion": "宠物", "securityAnswer": "旺财"}, headers=ADMIN_H)
        self.assertEqual(r.status_code, 200)
        row = self._stored("明文注册用户")
        self.assertTrue(row["pass_hash"].startswith("$argon2"), f"应存 argon2id，实际 {row['pass_hash'][:20]}")
        self.assertEqual(row["salt"], "", "盐已内嵌在哈希串里，salt 列对新记录应留空")
        self.assertIsNone(row["security_answer_hash"], "密保字段随找回体系移除，不再落库")
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "明文注册用户", "pass": "plain-pw-1"}).status_code, 200)

    def test_51_legacy_cyrb53_login_upgrades_transparently(self):
        """cyrb53（非加密、53 位）账号登录后必须被无感重算成 argon2id"""
        conn = main.get_db()
        try:
            conn.execute("INSERT INTO users (id,name,role,obsidian,salt,pass_hash,security_question,"
                         "security_answer_hash,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                         ("mig1", "待升级cyrb53", "user", 1, "s1", "ce509553b02b9ffe", "", "", 1))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self._stored("待升级cyrb53")["pass_hash"], "ce509553b02b9ffe", "前置：库里是 cyrb53")
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "待升级cyrb53", "pass": "pass123"}).status_code, 200, "老账号仍应能登录")
        row = self._stored("待升级cyrb53")
        self.assertTrue(row["pass_hash"].startswith("$argon2"), "登录成功后应已升级为 argon2id")
        self.assertEqual(row["salt"], "")
        # 升级后原口令继续可用，错误口令仍被拒
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "待升级cyrb53", "pass": "pass123"}).status_code, 200)
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "待升级cyrb53", "pass": "wrong"}).status_code, 401)

    def test_52_legacy_single_round_sha256_upgrades(self):
        salt = secrets.token_hex(16)
        conn = main.get_db()
        try:
            conn.execute("INSERT INTO users (id,name,role,obsidian,salt,pass_hash,security_question,"
                         "security_answer_hash,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                         ("mig2", "待升级sha256", "user", 1, salt, sha256(salt + ":oldpw1"), "", "", 1))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "待升级sha256", "pass": "oldpw1"}).status_code, 200)
        self.assertTrue(self._stored("待升级sha256")["pass_hash"].startswith("$argon2"),
                        "单轮 SHA-256 也应被升级")

    def test_53_change_pass_and_admin_reset_use_argon2(self):
        self.client.post("/api/auth/register", json={
            "name": "改密argon2", "pass": "first-pw"}, headers=ADMIN_H)
        d = self.client.post("/api/auth/login", json={"name": "改密argon2", "pass": "first-pw"}).json()
        H = {"X-Auth-Token": d["token"]}
        self.assertEqual(self.client.post("/api/auth/change-pass",
                         json={"oldPass": "first-pw", "newPass": "second-pw"}, headers=H).status_code, 200)
        self.assertTrue(self._stored("改密argon2")["pass_hash"].startswith("$argon2"))
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "改密argon2", "pass": "second-pw"}).status_code, 200)
        # 管理员用明文重置他人口令
        uid = d["user"]["id"]
        self.assertEqual(self.client.put(f"/api/users/{uid}", json={"pass": "admin-set-pw"},
                                         headers=ADMIN_H).status_code, 200)
        self.assertTrue(self._stored("改密argon2")["pass_hash"].startswith("$argon2"))
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "改密argon2", "pass": "admin-set-pw"}).status_code, 200)
        # 普通用户仍不得经 PUT 改自己口令（明文分支同样受限）
        H2 = {"X-Auth-Token": self.client.post("/api/auth/login",
              json={"name": "改密argon2", "pass": "admin-set-pw"}).json()["token"]}
        self.assertEqual(self.client.put(f"/api/users/{uid}", json={"pass": "self-hack"},
                                         headers=H2).status_code, 403)

    def test_56_responses_no_longer_leak_hashes(self):
        """登录响应 / /api/me / /api/users 都不应再带 passHash / salt / securityAnswerHash；
        密保字段 2026-09-20 随找回体系一并停发。"""
        leaky = ("passHash", "salt", "securityAnswerHash", "securityQuestion")
        d = self.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"}).json()
        for k in leaky:
            self.assertNotIn(k, d["user"], f"登录响应的 user 不应含 {k}")
        H = {"X-Auth-Token": d["token"]}
        for k in leaky:
            self.assertNotIn(k, self.client.get("/api/me", headers=H).json()["user"], f"/api/me 不应含 {k}")
        for u in self.client.get("/api/users", headers=H).json()["users"]:
            for k in leaky:
                self.assertNotIn(k, u, f"/api/users 不应含 {k}（admin 拿的是全部用户）")
        # 仍需保留前端要用的字段
        self.assertIn("role", d["user"])

    def test_57_malformed_pbkdf2_strings_rejected(self):
        for bad in ("pbkdf2$", "pbkdf2$abc$de$ff", "pbkdf2$1000$zz$ff",
                    "pbkdf2$99999999999$aa$bb", "pbkdf2$0$aa$bb", "pbkdf2$-5$aa$bb"):
            self.assertFalse(main.verify_pbkdf2(bad, "pw"), f"畸形串 {bad!r} 不应通过校验")

    def test_58_iteration_count_is_embedded_and_configured(self):
        self.assertGreaterEqual(main.CFG["pbkdf2_iterations"], 600000,
                                "配置的迭代数不应低于 OWASP 现行推荐 600k")
        old = main.PBKDF2_ITERATIONS
        try:
            main.PBKDF2_ITERATIONS = 500
            low = main.make_pbkdf2("pw")
            self.assertTrue(low.startswith("pbkdf2$500$"), "迭代数应写进哈希串")
            self.assertTrue(main.verify_pbkdf2(low, "pw"), "低迭代数的历史串仍应可验证")
            main.PBKDF2_ITERATIONS = 1000
            self.assertTrue(main.needs_rehash(low), "PBKDF2 串应升级到 argon2 → 判定需重算")
            self.assertTrue(main.needs_rehash(main.make_pbkdf2("pw")), "PBKDF2（即便当前迭代数）也应升级到 argon2")
            self.assertFalse(main.needs_rehash(main.make_argon2("pw")), "当前 argon2id 格式不需重算")
            self.assertTrue(main.needs_rehash("ce509553b02b9ffe"), "cyrb53 应判定需重算")
            self.assertTrue(main.needs_rehash(sha256("s:pw")), "单轮 SHA-256 应判定需重算")
        finally:
            main.PBKDF2_ITERATIONS = old


class TestW_SyncAndHardening(unittest.TestCase):
    """增量保存 + 会话过期 + 登录锁定 + 全量覆盖护栏 + WAL/CORS
    （2026-08-22 第二批修复的回归防线）"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        cls.client.post("/api/auth/register", json={
            "name": "增量用户", "pass": "pv1pass123",
            "securityQuestion": "", "securityAnswerHash": ""}, headers=ADMIN_H)
        d = cls.client.post("/api/auth/login", json={"name": "增量用户", "pass": "pv1pass123"}).json()
        cls.H = {"X-Auth-Token": d["token"]}

    def _notes(self):
        return {n["id"]: n for n in self.client.get("/api/notes", headers=self.H).json()["notes"]}

    def test_39_future_clock_cannot_block_later_edits(self):
        future = main.now_ms() + 365 * 24 * 3600 * 1000
        first = self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "future-nb", "name": "时钟测试", "createdAt": 1}],
            "upsertNotes": [{"id": "future-note", "notebookId": "future-nb", "title": "首次",
                             "content": "未来时钟", "tags": [], "createdAt": future,
                             "updatedAt": future}]}, headers=self.H)
        self.assertEqual(first.status_code, 200)
        stored = self._notes()["future-note"]
        self.assertLessEqual(stored["updatedAt"], main.now_ms())
        second = self.client.post("/api/notes/sync", json={
            "upsertNotes": [{"id": "future-note", "notebookId": "future-nb", "title": "后来",
                             "content": "正常时钟", "tags": [], "createdAt": 1,
                             "updatedAt": main.now_ms() + 1000}]}, headers=self.H)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(self._notes()["future-note"]["content"], "正常时钟")

    def test_40_sync_upsert_leaves_untouched_notes_alone(self):
        """核心保证：只上传改过的那篇，没提到的笔记必须原样不动。
        此前 PUT /api/notes 先删后插 —— 另一台设备的改动会被整体抹掉。"""
        r = self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "wnb", "name": "本", "createdAt": 1}],
            "upsertNotes": [
                {"id": "wa", "notebookId": "wnb", "title": "A", "content": "a1", "tags": [],
                 "createdAt": 1, "updatedAt": 10},
                {"id": "wb", "notebookId": "wnb", "title": "B", "content": "b1", "tags": [],
                 "createdAt": 1, "updatedAt": 10},
            ]}, headers=self.H)
        self.assertEqual(r.status_code, 200)
        r = self.client.post("/api/notes/sync", json={
            "upsertNotes": [{"id": "wa", "notebookId": "wnb", "title": "A2", "content": "a2",
                             "tags": [], "createdAt": 1, "updatedAt": 20}]}, headers=self.H)
        self.assertEqual(r.status_code, 200)
        notes = self._notes()
        self.assertEqual(notes["wa"]["content"], "a2", "指定的笔记应被更新")
        self.assertIn("wb", notes, "未提及的笔记不得被删除")
        self.assertEqual(notes["wb"]["content"], "b1", "未提及的笔记不得被改动")

    def test_41_sync_response_carries_data_version(self):
        """sync 响应必须带数据版本 v：前端据此对齐 SSE 基线静音自己的保存回声——
        否则回声触发的全量刷新会重建编辑器挤掉输入焦点（iPhone PWA 上键盘收起）。"""
        self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "vv-nb", "name": "版本", "createdAt": 1}]}, headers=self.H)
        r0 = self.client.post("/api/notes/sync", json={
            "upsertNotes": [{"id": "vv-note", "notebookId": "vv-nb", "title": "v0", "content": "v0",
                             "tags": [], "createdAt": 1, "updatedAt": 30}]}, headers=self.H)
        self.assertEqual(r0.status_code, 200)
        v1 = r0.json()["v"]
        self.assertIsInstance(v1, int)
        self.assertGreater(v1, 0)
        r1 = self.client.post("/api/notes/sync", json={
            "upsertNotes": [{"id": "vv-note", "notebookId": "vv-nb", "title": "v1", "content": "v1",
                             "tags": [], "createdAt": 1, "updatedAt": 40}]}, headers=self.H)
        self.assertGreater(r1.json()["v"], v1, "有写入的同步必须递增数据版本")
        # 空同步不广播：响应带回当前版本、保持不变
        r2 = self.client.post("/api/notes/sync", json={"upsertNotes": []}, headers=self.H)
        self.assertEqual(r2.json()["v"], r1.json()["v"])

    def test_41b_ai_usage_series(self):
        """/api/ai/usage 返回近 N 天逐日序列（day=MM-DD）+ 本月合计 + 今日，
        供设置中心迷你柱状（Round42）。未调用时各日为 0。"""
        r = self.client.get("/api/ai/usage?days=14", headers=self.H)
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(d["ok"])
        self.assertEqual(len(d["days"]), 14)
        self.assertRegex(d["days"][-1]["day"], r"^\d{2}-\d{2}$")
        self.assertIsInstance(d["monthTotal"], int)
        self.assertIsInstance(d["today"], int)
        # days 钳制：超 60 按 60
        r60 = self.client.get("/api/ai/usage?days=999", headers=self.H)
        self.assertEqual(len(r60.json()["days"]), 60)

    def test_41c_ai_models_empty_when_unconfigured(self):
        """/api/ai/models：未配置对话上游时返回空列表（200 不报错），前端据此隐藏
        问答栏模型切换器（Round44）。显式钉住未配置态——开发机真实 config.yaml
        会随模块导入带进 AI_CFG，不能假设套件运行环境天然未配置。"""
        saved = dict(main.AI_CFG)
        main.AI_CFG.clear()
        main.AI_CFG.update({"api_key": "", "model": "m"})  # 默认 base_url + 无 Key = 未配置
        try:
            r = self.client.get("/api/ai/models", headers=self.H)
        finally:
            main.AI_CFG.clear()
            main.AI_CFG.update(saved)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])
        self.assertEqual(r.json()["items"], [])

    def test_41d_open_list_filters_by_notebook(self):
        """开放 API ?notebook_id= 只返回该笔记本的笔记（Round44，供 MCP
        notes_by_notebook）；不传参数保持全量行为。"""
        self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "onb-a", "name": "甲本", "createdAt": 1},
                                {"id": "onb-b", "name": "乙本", "createdAt": 2}],
            "upsertNotes": [
                {"id": "on-a", "notebookId": "onb-a", "title": "甲篇", "content": "x", "tags": [],
                 "createdAt": 1, "updatedAt": 10},
                {"id": "on-b", "notebookId": "onb-b", "title": "乙篇", "content": "y", "tags": [],
                 "createdAt": 1, "updatedAt": 11},
            ]}, headers=self.H)
        tr = self.client.post("/api/tokens", json={"name": "测试令牌"}, headers=self.H)
        self.assertEqual(tr.status_code, 200)
        pat = tr.json()["token"]
        ph = {"X-Access-Token": pat}
        r_all = self.client.get("/api/open/v1/notes", headers=ph)
        self.assertEqual(r_all.status_code, 200)
        ids_all = {n["id"] for n in r_all.json()["items"]}
        self.assertLessEqual({"on-a", "on-b"}, ids_all)
        r_f = self.client.get("/api/open/v1/notes?notebook_id=onb-b", headers=ph)
        self.assertEqual(r_f.status_code, 200)
        ids_f = {n["id"] for n in r_f.json()["items"]}
        self.assertIn("on-b", ids_f)
        self.assertNotIn("on-a", ids_f)

    def test_41_sync_rejects_stale_write(self):
        """fire-and-forget 请求乱序到达时，旧快照不得压掉新数据"""
        r = self.client.post("/api/notes/sync", json={
            "upsertNotes": [{"id": "wa", "notebookId": "wnb", "title": "旧", "content": "旧内容",
                             "tags": [], "createdAt": 1, "updatedAt": 5}]}, headers=self.H)
        self.assertEqual(r.json()["applied"]["stale"], 1, "updatedAt 更旧应判为陈旧")
        self.assertEqual(self._notes()["wa"]["content"], "a2", "陈旧写入不得覆盖较新内容")

    def test_42_sync_deletes_only_listed_ids(self):
        self.assertEqual(self.client.post("/api/notes/sync", json={"deleteNoteIds": ["wb"]},
                                          headers=self.H).status_code, 200)
        notes = self._notes()
        self.assertNotIn("wb", notes, "指定 id 应被删除")
        self.assertIn("wa", notes, "未指定的不得被删")

    def test_43_sync_cannot_overwrite_other_users_note(self):
        self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "anb", "name": "admin本", "createdAt": 1}],
            "upsertNotes": [{"id": "shared-id", "notebookId": "anb", "title": "admin的",
                             "content": "admin内容", "tags": [], "createdAt": 1, "updatedAt": 100}]},
            headers=ADMIN_H)
        self.client.post("/api/notes/sync", json={
            "upsertNotes": [{"id": "shared-id", "notebookId": "wnb", "title": "抢的",
                             "content": "被抢内容", "tags": [], "createdAt": 1, "updatedAt": 999}]},
            headers=self.H)
        admin_notes = {n["id"]: n for n in self.client.get("/api/notes", headers=ADMIN_H).json()["notes"]}
        self.assertEqual(admin_notes["shared-id"]["content"], "admin内容", "不得跨用户覆写同 id")
        self.assertNotIn("shared-id", self._notes(), "也不得凭空出现在自己名下")

    def test_44_full_replace_endpoint_removed(self):
        """2026-09-20 移除 PUT /api/notes 全量覆盖：它先删后插，绕过版本快照/双链重建/Webhook
        三联动，前端早已走 sync，留着只会让历史与图谱悄悄失真。"""
        before = len(self._notes())
        self.assertGreater(before, 0, "前置：应有笔记")
        r = self.client.put("/api/notes", json={"notebooks": [], "notes": []}, headers=self.H)
        self.assertEqual(r.status_code, 405, "端点已移除，路由只剩 GET")
        self.assertEqual(len(self._notes()), before, "数据必须完好")

    def test_45_expired_session_rejected_and_cleaned(self):
        tok = self.client.post("/api/auth/login", json={"name": "增量用户", "pass": "pv1pass123"}).json()["token"]
        H = {"X-Auth-Token": tok}
        self.assertEqual(self.client.get("/api/me", headers=H).status_code, 200)
        conn = main.get_db()
        try:
            # M1 滑动续期：有效期锚点=最后使用时间。把 last_used 拨到 TTL 之外即视为闲置过期。
            conn.execute("UPDATE sessions SET last_used_at = ? WHERE token_hash = ?",
                         (main.now_ms() - main.SESSION_TTL_MS - 1000, main._sha_secret(tok)))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.client.get("/api/me", headers=H).status_code, 401, "过期会话必须 401")
        conn = main.get_db()
        try:
            left = conn.execute("SELECT COUNT(*) FROM sessions WHERE token_hash = ?", (main._sha_secret(tok),)).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(left, 0, "过期会话应被顺手清掉，不长期堆积")

    def test_46_login_lockout_and_reset(self):
        name = "锁定用户"
        self.client.post("/api/auth/register", json={
            "name": name, "pass": "right1pass",
            "securityQuestion": "", "securityAnswerHash": ""}, headers=ADMIN_H)
        limit = main.LOCK_MAX_TRUSTED  # 测试客户端 peer=127.0.0.1 → 可信来源档
        codes = [self.client.post("/api/auth/login", json={"name": name, "pass": f"bad{i}"}).status_code
                 for i in range(limit - 1)]
        self.assertTrue(all(c == 401 for c in codes), f"阈值内应为 401，实际 {codes}")
        # R6 审计 P2：记录与裁决收进同一写锁后，踩线那一次（第 limit 次）当场 429——
        # 旧实现它仍 401、下一个请求才 429，等于每个锁定窗口白送一次口令猜测；
        # 并发批场景下该差异把放大面从「阈值+一个并发批」收到「阈值」。
        self.assertEqual(self.client.post("/api/auth/login", json={"name": name, "pass": "bad-last"}).status_code,
                         429, "踩线那次即应 429（记录与裁决同一写锁，不再白送一次猜测）")
        self.assertEqual(self.client.post("/api/auth/login", json={"name": name, "pass": "bad-x"}).status_code,
                         429, "超过阈值应 429")
        self.assertEqual(self.client.post("/api/auth/login", json={"name": name, "pass": "right1pass"}).status_code,
                         429, "锁定期内即使口令正确也应拒绝")
        conn = main.get_db()  # 模拟窗口过期
        try:
            conn.execute("DELETE FROM login_attempts WHERE name = ?", (name,))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.client.post("/api/auth/login", json={"name": name, "pass": "right1pass"}).status_code, 200)
        conn = main.get_db()
        try:
            fails = conn.execute("SELECT COUNT(*) FROM login_attempts WHERE name = ? AND ok = 0",
                                 (name,)).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(fails, 0, "登录成功应清零该账号的失败计数")

    def test_47_reset_password_cli(self):
        """密保找回下线后的应急改密：backend/reset_password.py（本地直改库 + 清会话）"""
        import subprocess
        import sqlite3
        tmp = Path(tempfile.gettempdir()) / "jianji-test-reset.db"
        if tmp.exists():
            tmp.unlink()
        # WAL 库直接拷文件会丢未 checkpoint 的页 —— 用 backup API 完整复制当前测试库
        src = sqlite3.connect(str(main.DB_PATH))
        dst = sqlite3.connect(str(tmp))
        src.backup(dst)
        src.close()
        dst.close()
        # 该库里有「周可」用户；CLI 改密后新密码可验、会话清空
        import os as _os
        _env = dict(_os.environ, PYTHONIOENCODING="utf-8")  # 强制 CLI 以 UTF-8 输出（Windows 控制台默认 GBK 会致解码失败）
        r = subprocess.run([sys.executable, str(Path(__file__).parent.parent / "reset_password.py"),
                            "--db", str(tmp), "--user", "周可", "--pass", "cli-reset-9"],
                           capture_output=True, text=True, encoding="utf-8", timeout=120, env=_env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("[OK]", r.stdout)
        conn = sqlite3.connect(str(tmp))
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute("SELECT pass_hash, salt FROM users WHERE name = '周可'").fetchone()
            self.assertTrue(main.verify_pass(row["pass_hash"], row["salt"], "cli-reset-9"), "CLI 写入的新哈希必须可验证")
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM sessions s JOIN users u ON u.id = s.user_id WHERE u.name = '周可'"
            ).fetchone()[0], 0, "改密后该用户会话应被清空")
        finally:
            conn.close()
        # 用户不存在 → 退出码 2；密码过短 → 退出码 2
        r = subprocess.run([sys.executable, str(Path(__file__).parent.parent / "reset_password.py"),
                            "--db", str(tmp), "--user", "不存在的人", "--pass", "cli-reset-9"],
                           capture_output=True, text=True, encoding="utf-8", timeout=120, env=_env)
        self.assertEqual(r.returncode, 2)
        r = subprocess.run([sys.executable, str(Path(__file__).parent.parent / "reset_password.py"),
                            "--db", str(tmp), "--user", "周可", "--pass", "short"],
                           capture_output=True, text=True, encoding="utf-8", timeout=120, env=_env)
        self.assertEqual(r.returncode, 2)
        tmp.unlink()

    def test_48_source_based_limits(self):
        self.assertEqual(main.lock_limit_for("203.0.113.9"), main.LOCK_MAX_PUBLIC, "公网 IP → 严格档")
        self.assertEqual(main.lock_limit_for("127.0.0.1"), main.LOCK_MAX_TRUSTED, "本机 → 宽松档")
        self.assertEqual(main.lock_limit_for("192.168.0.40"), main.LOCK_MAX_TRUSTED, "局域网 → 宽松档")

    def test_49_wal_mode_and_cors_whitelist(self):
        conn = main.get_db()
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(str(mode).lower(), "wal", "应为 WAL 模式（此前是 delete，并发写易 locked）")
        # M1b：静态与 API 同源合并，CORS 中间件整体退役——栈里不得再有 CORSMiddleware，
        # 也不得残留 ALLOWED_ORIGIN_REGEX（跨面白名单已由「不存在跨源面」取代）
        self.assertFalse(hasattr(main, "ALLOWED_ORIGIN_REGEX"), "CORS 白名单应随合并退役")
        self.assertNotIn("CORSMiddleware", type(main.app).__module__ + repr([type(m) for m in main.app.user_middleware]))


class TestZ_BootstrapFixture(unittest.TestCase):
    """放最后执行（Z 前缀）：会 reload main 切换到独立测试库，不能影响其他测试"""
    def test_07_isolated_db_fixture(self):
        """bootstrap 端点 2026-09-20 已移除：独立库 fixture 改走正式路径
        （register 首个用户=admin → sync 建笔记）；Obsidian 桥同日整体移除。"""
        # 端点已不存在 → 404
        r = TestClient(main.app).post("/api/bootstrap", json={"users": [], "notesByUser": {}})
        self.assertIn(r.status_code, (404, 405))  # M1b 挂载后未知 POST 为 405
        # 空库 → 正式路径搭 fixture（reload 切到独立测试库）
        os.environ["NOTES_APP_DB"] = str(TEST_DB2)
        if TEST_DB2.exists():
            TEST_DB2.unlink()
        importlib.reload(main)
        _isolate_test_ai(main, TEST_DATA / "config.test.yaml")
        c2 = TestClient(main.app)
        self.assertEqual(c2.post("/api/auth/register", json={"name": "迁移用户", "pass": "迁移密码2026"}).status_code, 200)
        d = c2.post("/api/auth/login", json={"name": "迁移用户", "pass": "迁移密码2026"}).json()
        H2 = {"X-Auth-Token": d["token"]}
        r = c2.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "nb9", "name": "旧本", "createdAt": 1}],
            "upsertNotes": [{"id": "n9", "notebookId": "nb9", "title": "旧笔记", "content": "迁移内容",
                             "tags": ["a"], "titleEdited": False, "obsidianPath": "", "createdAt": 1, "updatedAt": 2}],
            "deleteNotebookIds": [], "deleteNoteIds": []}, headers=H2)
        self.assertEqual(r.status_code, 200)
        d = c2.post("/api/auth/login", json={"name": "迁移用户", "pass": "迁移密码2026"}).json()
        self.assertEqual(d["notes"]["notes"][0]["content"], "迁移内容")

class TestZ_Phase1(unittest.TestCase):
    """阶段一（2026-09-11）：FTS 搜索 / 回收站 / 版本历史 / 附件 / AI 配置守卫

    用独立用户「阶段一用户」隔离数据；按方法名字典序执行，编号即依赖顺序。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        # unittest 按完整 id 全局字典序执行：本类可能排在 TestZ_BootstrapAndBridge 之后，
        # 而它已 reload main 切到 TEST_DB2 —— 全局 ADMIN_H 是旧库会话，不能直接用。
        # 动态拿当前库 admin：TEST_DB2 里有迁移用户（admin），否则回退全局 ADMIN_H。
        r = cls.client.post("/api/auth/login", json={"name": "迁移用户", "pass": "迁移密码2026"})
        admin_h = {"X-Auth-Token": r.json()["token"]} if r.status_code == 200 else ADMIN_H
        salt = secrets.token_hex(16)
        cls.client.post("/api/auth/register", json={
            "name": "阶段一用户", "pass": "pass1234",
            "securityQuestion": "", "securityAnswerHash": ""}, headers=admin_h)
        token = cls.client.post(
            "/api/auth/login", json={"name": "阶段一用户", "pass": "pass1234"}).json()["token"]
        cls.H = {"X-Auth-Token": token}
        cls.ADMIN = admin_h  # 当前库的 admin 会话（test_07 配置 AI 用）

    def _sync(self, upsertNotes=(), deleteNoteIds=(), upsertNotebooks=(), deleteNotebookIds=()):
        r = self.client.post("/api/notes/sync", json={
            "upsertNotebooks": list(upsertNotebooks),
            "upsertNotes": list(upsertNotes),
            "deleteNotebookIds": list(deleteNotebookIds),
            "deleteNoteIds": list(deleteNoteIds),
        }, headers=self.H)
        self.assertEqual(r.status_code, 200)
        return r.json()

    def _note(self, nid, content, title="笔记", nb="nbz1", ts=1000):
        return {"id": nid, "notebookId": nb, "title": title, "content": content,
                "tags": ["工作"], "titleEdited": True, "obsidianPath": "",
                "createdAt": ts, "updatedAt": ts}

    def test_01_search_fts_chinese_body_and_title(self):
        self._sync(upsertNotebooks=[{"id": "nbz1", "name": "工作", "createdAt": 1}])
        self._sync(upsertNotes=[
            self._note("z1", "上药第三方物流供应链对接方案，接口清单见附录", ts=1000),
            self._note("z2", "今天买了牛奶和面包", title="购物清单", ts=2000),
        ])
        d = self.client.get("/api/search", params={"q": "供应链"}, headers=self.H).json()
        ids = [h["id"] for h in d["hits"]]
        self.assertIn("z1", ids)
        self.assertNotIn("z2", ids)
        hit = next(h for h in d["hits"] if h["id"] == "z1")
        self.assertIn("供应链", hit["snippet"])
        # 标题命中：titleHit=True
        d = self.client.get("/api/search", params={"q": "购物"}, headers=self.H).json()
        hit = next((h for h in d["hits"] if h["id"] == "z2"), None)
        self.assertIsNotNone(hit)
        self.assertTrue(hit["titleHit"])
        # 他人数据不可见（admin 早前已有笔记）
        d = self.client.get("/api/search", params={"q": "会议纪要"}, headers=self.H).json()
        self.assertNotIn("n1", [h["id"] for h in d["hits"]])  # n1 属于「笔记用户」

    def test_02_soft_delete_hides_from_notes_and_search(self):
        self._sync(deleteNoteIds=["z2"])
        d = self.client.get("/api/notes", headers=self.H).json()
        self.assertNotIn("z2", [n["id"] for n in d["notes"]])
        d = self.client.get("/api/search", params={"q": "购物"}, headers=self.H).json()
        self.assertNotIn("z2", [h["id"] for h in d["hits"]])

    def test_03_trash_list_restore(self):
        d = self.client.get("/api/trash", headers=self.H).json()
        self.assertIn("z2", [i["id"] for i in d["items"]])
        self.assertEqual(d["ttlDays"], 30)
        r = self.client.post("/api/trash/z2/restore", headers=self.H)
        self.assertEqual(r.status_code, 200)
        d = self.client.get("/api/notes", headers=self.H).json()
        self.assertIn("z2", [n["id"] for n in d["notes"]])
        # 恢复后搜索立刻可见（FTS UPDATE 触发器保持索引同步）
        d = self.client.get("/api/search", params={"q": "购物"}, headers=self.H).json()
        self.assertIn("z2", [h["id"] for h in d["hits"]])
        # 再删 → 彻底删除 → 404；清空空回收站不报错
        self._sync(deleteNoteIds=["z2"])
        self.assertEqual(self.client.delete("/api/trash/z2", headers=self.H).status_code, 200)
        self.assertEqual(self.client.delete("/api/trash/z2", headers=self.H).status_code, 404)
        self.assertEqual(self.client.post("/api/trash/empty", headers=self.H).status_code, 200)

    def test_04_notebook_delete_soft_deletes_notes_with_fallback(self):
        self._sync(upsertNotebooks=[{"id": "nbz2", "name": "待删本", "createdAt": 2}])
        self._sync(upsertNotes=[self._note("z3", "笔记本删除测试", nb="nbz2", ts=3000)])
        self._sync(deleteNotebookIds=["nbz2"])
        d = self.client.get("/api/notes", headers=self.H).json()
        self.assertNotIn("z3", [n["id"] for n in d["notes"]])
        r = self.client.post("/api/trash/z3/restore", headers=self.H)
        self.assertEqual(r.status_code, 200)
        # 原笔记本已删：自动归入现存第一个笔记本（nbz1）
        self.assertEqual(r.json()["note"]["notebookId"], "nbz1")
        self._sync(deleteNoteIds=["z3"])
        self.client.post("/api/trash/empty", headers=self.H)

    def test_05_revisions_snapshot_restore_and_cap(self):
        self._sync(upsertNotes=[self._note("zr", "版本一", title="版本笔记", ts=10000)])
        # 内容变化才留版本：先来一次「同内容更新」不该产生版本
        self._sync(upsertNotes=[self._note("zr", "版本一", title="版本笔记", ts=11000)])
        d = self.client.get("/api/notes/zr/revisions", headers=self.H).json()
        self.assertEqual(len(d["items"]), 0)
        self._sync(upsertNotes=[self._note("zr", "版本二", title="版本笔记", ts=12000)])
        self._sync(upsertNotes=[self._note("zr", "版本三", title="版本笔记", ts=13000)])
        d = self.client.get("/api/notes/zr/revisions", headers=self.H).json()
        self.assertEqual(len(d["items"]), 2)  # 版本一、版本二
        rev2 = d["items"][0]  # 倒序：最新快照在前（版本二）
        self.assertEqual(rev2["title"], "版本笔记")
        full = self.client.get(f"/api/notes/zr/revisions/{rev2['id']}", headers=self.H).json()
        self.assertEqual(full["revision"]["content"], "版本二")
        # 回滚到版本二：当前内容（版本三）先被快照，回滚可撤销
        r = self.client.post(f"/api/notes/zr/revisions/{rev2['id']}/restore", headers=self.H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["note"]["content"], "版本二")
        d = self.client.get("/api/notes/zr/revisions", headers=self.H).json()
        self.assertEqual(len(d["items"]), 3)  # 一、二、三（三=回滚前的当前内容）
        # 容量上限：刷 25 个不同版本，只留 20（时间戳必须大于当前库值，否则被单调守卫正确丢弃）
        for i in range(25):
            self._sync(upsertNotes=[self._note("zr", f"刷版本{i}", title="版本笔记", ts=2_000_000_000_000 + i)])
        d = self.client.get("/api/notes/zr/revisions", headers=self.H).json()
        self.assertEqual(len(d["items"]), main.REVISIONS_KEEP)
        # 越权：别人的笔记 404
        self.assertEqual(self.client.get("/api/notes/n1/revisions", headers=self.H).status_code, 404)

    def test_06_attachments_upload_serve_and_guards(self):
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 64  # 合法魔数 + 假正文（只校验魔数）
        r = self.client.post("/api/attachments/截图测试.png", data=png, headers=self.H)
        self.assertEqual(r.status_code, 200)
        url = r.json()["url"]
        self.assertRegex(url, r"^/attachments/\d{6}/[0-9a-f]{32}\.png$")
        # 2026-12-22 飞牛商店审核整改：不再「地址即凭证」——匿名 401；本人 200 + nosniff + 只存本人浏览器
        self.assertEqual(self.client.get(url).status_code, 401)
        got = self.client.get(url, headers=self.H)
        self.assertEqual(got.status_code, 200)
        self.assertEqual(got.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(got.headers.get("content-type"), "image/png")
        self.assertEqual(got.headers.get("cache-control"), "private, max-age=31536000, immutable")
        # 知道地址的另一个登录用户也拿不到（归属校验）
        self.assertEqual(self.client.get(url, headers=self.ADMIN).status_code, 404)
        # 上传需要登录
        self.assertEqual(self.client.post("/api/attachments/a.png", data=png).status_code, 401)
        # svg / 可执行扩展名拒绝；图片魔数不符拒绝；空文件拒绝
        self.assertEqual(self.client.post("/api/attachments/x.svg", data=b"<svg/>", headers=self.H).status_code, 400)
        self.assertEqual(self.client.post("/api/attachments/x.exe", data=b"MZ", headers=self.H).status_code, 400)
        self.assertEqual(self.client.post("/api/attachments/y.png", data=b"not a png", headers=self.H).status_code, 400)
        self.assertEqual(self.client.post("/api/attachments/z.png", data=b"", headers=self.H).status_code, 400)
        # 超限 413
        big = b"\x89PNG\r\n\x1a\n" + b"0" * (main.ATTACH_MAX_BYTES)
        self.assertEqual(self.client.post("/api/attachments/big.png", data=big, headers=self.H).status_code, 413)
        # 路径穿越 / 伪造文件名 → 404（登录后仍是 404，不泄露「文件存不存在」以外的信息）
        self.assertEqual(self.client.get("/attachments/999999/deadbeef" * 4 + ".png", headers=self.H).status_code, 404)
        self.assertEqual(self.client.get("/attachments/../../etc/passwd", headers=self.H).status_code, 404)

    def test_06b_attachments_governance(self):
        """阶段1 附件治理：未引用检测（软删笔记算引用）+ 批量清理；测试结束自清残留文件。"""
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
        url_ref = self.client.post("/api/attachments/被引用.png", data=png, headers=self.H).json()["url"]
        url_free = self.client.post("/api/attachments/孤儿.png", data=png, headers=self.H).json()["url"]
        # 一篇引用了 url_ref 的笔记（+ 顺手把软删引用保护也验掉）
        self._sync(upsertNotes=[self._note("attgov1", f"图片 ![]({url_ref})", title="附件治理", ts=91000)])
        d = self.client.get("/api/attachments/usage", headers=self.H).json()
        paths = {it["path"] for it in d["items"]}
        self.assertIn(url_free.split("/attachments/", 1)[1], paths, "未上传引用的附件应列为未引用")
        self.assertNotIn(url_ref.split("/attachments/", 1)[1], paths, "被存活笔记引用的不算未引用")
        self.assertGreaterEqual(d["unreferencedBytes"], len(png))
        # 清理：只删未引用（被引用的文件与表行必须保留）
        r = self.client.delete("/api/attachments/unreferenced", headers=self.H)
        self.assertEqual(r.status_code, 200)
        self.assertGreaterEqual(r.json()["deleted"], 1)
        # 附件下载要登录（2026-12-22 审核）：用本人会话取，文件已删才是 404
        self.assertEqual(self.client.get(url_free, headers=self.H).status_code, 404, "未引用附件文件应已删除")
        self.assertEqual(self.client.get(url_ref, headers=self.H).status_code, 200, "被引用附件必须完好")
        # 软删（回收站）笔记对附件仍构成引用保护
        self._sync(deleteNoteIds=["attgov1"])
        d = self.client.get("/api/attachments/usage", headers=self.H).json()
        self.assertNotIn(url_ref.split("/attachments/", 1)[1], {it["path"] for it in d["items"]},
                         "回收站软删笔记的附件不应被列为未引用")
        # 自清残留：清空回收站后该附件变未引用 → 用清理端点移除文件与表行
        self.client.post("/api/trash/empty", headers=self.H)
        r = self.client.delete("/api/attachments/unreferenced", headers=self.H)
        self.assertEqual(self.client.get(url_ref, headers=self.H).status_code, 404, "清空回收站后附件应可清理")
        # 无凭证 401
        self.assertEqual(self.client.get("/api/attachments/usage").status_code, 401)
        self.assertEqual(self.client.delete("/api/attachments/unreferenced").status_code, 401)

    def test_07_ai_config_authz_and_chat_guard(self):
        import tempfile as _tf
        old = dict(main.AI_CFG)
        real_cfg = main.CONFIG_PATH
        main.CONFIG_PATH = Path(_tf.gettempdir()) / "jianji-test-ai.yaml"  # 隔离：绝不写真实 config.yaml
        main.AI_CFG.clear()
        try:
            d = self.client.get("/api/ai/config", headers=self.H).json()
            self.assertFalse(d["configured"])
            # 未配置 Key：提问 400（明确提示，不静默失败）
            r = self.client.post("/api/ai/chat", json={"messages": [{"role": "user", "content": "供应链方案是什么？"}]},
                                 headers=self.H)
            self.assertEqual(r.status_code, 400)
            # 非 admin 不可配置
            self.assertEqual(self.client.put("/api/ai/config", json={"apiKey": "sk-xxx"}, headers=self.H).status_code, 403)
            # admin 配置 → 立即生效 + 掩码回显（不下发明文），并持久化到隔离的 yaml
            r = self.client.put("/api/ai/config", json={"apiKey": "sk-0123456789abcdef"}, headers=self.ADMIN)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["apiKeyMasked"], "sk-****cdef")
            self.assertIn("api_key", main.CONFIG_PATH.read_text(encoding="utf-8"))
            d = self.client.get("/api/ai/config", headers=self.H).json()
            self.assertTrue(d["configured"])
            # 审计 R5-F6：普通用户只看「配没配」，端点/Key 片段/下游模型名不再下发
            self.assertEqual(d["apiKeyMasked"], "", "非管理员不得看到 Key 片段")
            self.assertEqual(d["baseUrl"], "")
            self.assertEqual(self.client.get("/api/ai/config", headers=self.ADMIN).json()["apiKeyMasked"],
                             "sk-****cdef", "管理员仍可看到掩码")
            self.assertFalse(d["canEdit"])  # 普通用户
            # 无鉴权一律 401
            self.assertEqual(self.client.get("/api/ai/config").status_code, 401)
            self.assertEqual(self.client.post("/api/ai/chat", json={"question": "x"}).status_code, 401)
        finally:
            main.AI_CFG.clear()
            main.AI_CFG.update(old)
            main.CONFIG_PATH = real_cfg
            if (Path(_tf.gettempdir()) / "jianji-test-ai.yaml").exists():
                (Path(_tf.gettempdir()) / "jianji-test-ai.yaml").unlink()

    def test_07b_ai_partial_save_keeps_unsubmitted_fields(self):
        """P0（Round44-2）：AI 设置部分保存曾把未提交字段从 config.yaml 整体抹掉——
        _write_ai_yaml_block 是「整块替换」语义，旧实现只传本次提交字段，导致每次
        部分保存（如只改 OCR/限额）都把 api_key 从磁盘抹掉、重启后 AI 静默失效。
        修复后写 AI_CFG 全量快照：先存 apiKey，再只改 dailyLimit，磁盘上 apiKey
        必须原地保留。"""
        import tempfile as _tf
        old = dict(main.AI_CFG)
        real_cfg = main.CONFIG_PATH
        main.CONFIG_PATH = Path(_tf.gettempdir()) / "jianji-test-ai-partial.yaml"
        main.AI_CFG.clear()
        try:
            self.assertEqual(self.client.put("/api/ai/config", headers=self.ADMIN,
                                             json={"apiKey": "sk-keepme123"}).status_code, 200)
            self.assertEqual(self.client.put("/api/ai/config", headers=self.ADMIN,
                                             json={"dailyLimit": 77}).status_code, 200)
            raw = main.CONFIG_PATH.read_text(encoding="utf-8")
            self.assertIn("api_key", raw, "部分保存后 api_key 不得从磁盘消失")
            self.assertIn("daily_limit_per_user: 77", raw)
            self.assertEqual(main.ai_daily_limit(), 77)
        finally:
            main.AI_CFG.clear()
            main.AI_CFG.update(old)
            main.CONFIG_PATH = real_cfg
            if (Path(_tf.gettempdir()) / "jianji-test-ai-partial.yaml").exists():
                (Path(_tf.gettempdir()) / "jianji-test-ai-partial.yaml").unlink()

    def test_08_search_single_char_fallback_like(self):
        # 单字查询没有 bigram token → 降级 LIKE 子串，同样要能命中
        self._sync(upsertNotes=[self._note("z8", "面条和牛奶", title="降级搜索", ts=40000)])
        d = self.client.get("/api/search", params={"q": "奶"}, headers=self.H).json()
        self.assertIn("z8", [h["id"] for h in d["hits"]])
        self._sync(deleteNoteIds=["z8"])
        self.client.post("/api/trash/empty", headers=self.H)

    def test_09_search_scopes_include_tags(self):
        note = self._note("z9", "正文范围唯一词", title="标题范围唯一词", ts=41000)
        note["tags"] = ["迁移标签"]
        self._sync(upsertNotes=[note])

        def ids(query, scope):
            d = self.client.get("/api/search", params={"q": query, "scope": scope}, headers=self.H).json()
            return [h["id"] for h in d["hits"]], d["hits"]

        self.assertIn("z9", ids("迁移标签", "all")[0])
        tag_ids, tag_hits = ids("迁移标签", "tag")
        self.assertIn("z9", tag_ids)
        self.assertEqual(next(h for h in tag_hits if h["id"] == "z9")["hitType"], "标签")
        self.assertNotIn("z9", ids("迁移标签", "title")[0])
        self.assertNotIn("z9", ids("迁移标签", "body")[0])
        self.assertIn("z9", ids("标题范围唯一词", "title")[0])
        self.assertNotIn("z9", ids("标题范围唯一词", "body")[0])
        self.assertIn("z9", ids("正文范围唯一词", "body")[0])
        self.assertNotIn("z9", ids("正文范围唯一词", "title")[0])
        # 浏览器使用 HttpOnly cookie；搜索端点还要兼容 MCP 的 PAT，不能因此漏掉 cookie 会话。
        login = self.client.post("/api/auth/login", json={"name": "阶段一用户", "pass": "pass1234"})
        self.assertEqual(login.status_code, 200)
        cookie = login.headers["set-cookie"].split(";", 1)[0]
        cookie_search = self.client.get("/api/search", params={"q": "迁移标签", "scope": "tag"},
                                        headers={"Cookie": cookie})
        self.assertEqual(cookie_search.status_code, 200)
        self.assertIn("z9", [h["id"] for h in cookie_search.json()["hits"]])

        self._sync(deleteNoteIds=["z9"])
        self.client.post("/api/trash/empty", headers=self.H)


class TestZ2_Migration(unittest.TestCase):
    """旧库（无 deleted_at 列、无 FTS）升级：自动补列 + 全量重建索引，历史数据无感。"""

    def test_old_db_upgrades(self):
        import sqlite3
        old = Path(tempfile.gettempdir()) / "jianji-test-old.db"
        if old.exists():
            old.unlink()
        conn = sqlite3.connect(str(old))
        conn.executescript(
            """
            CREATE TABLE users (id TEXT PRIMARY KEY, name TEXT, role TEXT, obsidian INTEGER,
                salt TEXT, pass_hash TEXT, security_question TEXT, security_answer_hash TEXT, created_at INTEGER);
            CREATE TABLE notebooks (id TEXT PRIMARY KEY, user_id TEXT, name TEXT, created_at INTEGER);
            CREATE TABLE notes (id TEXT PRIMARY KEY, user_id TEXT, notebook_id TEXT, title TEXT,
                content TEXT, tags TEXT, title_edited INTEGER, obsidian_path TEXT,
                created_at INTEGER, updated_at INTEGER);
            CREATE TABLE sessions (token TEXT PRIMARY KEY, user_id TEXT, created_at INTEGER);
            CREATE TABLE obsidian_config (user_id TEXT PRIMARY KEY, enabled INTEGER, auto_sync INTEGER,
                last_sync_at INTEGER, last_count INTEGER, last_updated INTEGER, last_created INTEGER,
                vault_path TEXT, last_export_at INTEGER);
            INSERT INTO notes (id, user_id, notebook_id, title, content, tags, title_edited,
                obsidian_path, created_at, updated_at)
            VALUES ('old1', 'u1', 'nb1', '历史笔记', '历史正文包含供应链', '[]', 0, '', 1, 1);
            """
        )
        conn.commit()
        conn.close()

        real_db, real_backup = main.DB_PATH, main._backup_before_migration
        main.DB_PATH = old
        main._backup_before_migration = lambda conn: None  # 测试不要往真实 data/backup 写文件
        try:
            main.init_db()
            chk = sqlite3.connect(str(old))
            chk.row_factory = sqlite3.Row
            cols = {r["name"] for r in chk.execute("PRAGMA table_info(notes)").fetchall()}
            self.assertIn("deleted_at", cols)
            self.assertEqual(chk.execute("SELECT COUNT(*) AS c FROM notes_fts").fetchone()["c"], 1)
            chk.close()
            # 升级后走正常连接能搜到历史笔记（bigram 触发器路径完好）
            c2 = main.get_db()
            try:
                hits = main._search_notes_db(c2, "u1", "供应链")
                self.assertEqual([h["id"] for h in hits], ["old1"])
            finally:
                c2.close()
        finally:
            main.DB_PATH = real_db
            main._backup_before_migration = real_backup
            if old.exists():
                old.unlink()


class TestZ3_Phase2(unittest.TestCase):
    """阶段二：双向链接/反链/图谱/统计/分享。沿用「阶段一用户」（TestZ_Phase1 已建）。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        # 全局字典序下 TestZ3 跑在 TestZ_Phase1 之前（'3'<'P'<'_'），且可能在
        # TestZ_BootstrapAndBridge reload 切库之后 —— 三种状态都兼容：
        # 已有阶段一用户 → 直接登录；否则找当前库 admin（迁移用户或全局 ADMIN_H）建号。
        r = cls.client.post("/api/auth/login", json={"name": "阶段一用户", "pass": "pass1234"})
        if r.status_code != 200:
            r2 = cls.client.post("/api/auth/login", json={"name": "迁移用户", "pass": "迁移密码2026"})
            admin = {"X-Auth-Token": r2.json()["token"]} if r2.status_code == 200 else ADMIN_H
            salt = secrets.token_hex(16)
            cls.client.post("/api/auth/register", json={
                "name": "阶段一用户", "pass": "pass1234",
                "securityQuestion": "", "securityAnswerHash": ""}, headers=admin)  # 已存在 400 忽略
            r = cls.client.post("/api/auth/login", json={"name": "阶段一用户", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": r.json()["token"]}
        # 确保笔记本存在（本类可能先于 TestZ_Phase1 执行）
        cls.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "nbz1", "name": "工作", "createdAt": 1}],
            "upsertNotes": [], "deleteNotebookIds": [], "deleteNoteIds": []}, headers=cls.H)

    def _sync(self, upsertNotes=(), **kw):
        body = {"upsertNotebooks": [], "upsertNotes": list(upsertNotes),
                "deleteNotebookIds": [], "deleteNoteIds": []}
        body.update(kw)
        r = self.client.post("/api/notes/sync", json=body, headers=self.H)
        self.assertEqual(r.status_code, 200)
        return r.json()

    def _note(self, nid, title, content, ts):
        return {"id": nid, "notebookId": "nbz1", "title": title, "content": content,
                "tags": [], "titleEdited": True, "obsidianPath": "", "createdAt": ts, "updatedAt": ts}

    def test_01_links_backlinks_dangling_and_resolve(self):
        # A 先写链接（目标还不存在 → 悬链）
        self._sync(upsertNotes=[self._note("pA", "链接源头", "见 [[目标页]] 和 [[还没有的页]]", ts=91000)])
        d = self.client.get("/api/notes/pA/backlinks", headers=self.H).json()
        self.assertEqual(d["items"], [])
        # 目标页创建：按标题动态兑底，反链立即出现
        self._sync(upsertNotes=[self._note("pT", "目标页", "正文", ts=92000)])
        d = self.client.get("/api/notes/pT/backlinks", headers=self.H).json()
        self.assertEqual([i["id"] for i in d["items"]], ["pA"])
        self.assertIn("[[目标页]]", d["items"][0]["line"])
        # 悬链期间图谱无边；A 再保存一次 → 链接解析 → 图谱出现边
        g = self.client.get("/api/graph", headers=self.H).json()
        self.assertEqual(g["edges"], [])
        self._sync(upsertNotes=[self._note("pA", "链接源头", "见 [[目标页]] 和 [[还没有的页]]", ts=93000)])
        g = self.client.get("/api/graph", headers=self.H).json()
        self.assertIn(["pA", "pT"], g["edges"])
        ids = {n["id"]: n for n in g["nodes"]}
        self.assertEqual(ids["pT"]["degree"], 1)
        # 越权 404 语义已由 TestZ_Phase1.test_05 覆盖（_owned_alive_note 收口），此处不重复

    def test_02_stats_daily(self):
        import time as _time
        now = int(_time.time() * 1000)
        self._sync(upsertNotes=[self._note("pToday", "今日新建", "今天写的内容", ts=now)])
        d = self.client.get("/api/stats/daily", headers=self.H).json()
        self.assertGreaterEqual(d["totalNotes"], 2)
        self.assertGreater(d["totalChars"], 0)
        self.assertTrue(any(r["id"] == "pToday" for r in d["today"]))
        self.assertTrue(any(x["count"] >= 1 for x in d["days"]))

    def test_03_share_public_revoke_and_visibility(self):
        r = self.client.post("/api/notes/pT/share", headers=self.H)
        self.assertEqual(r.status_code, 200)
        token = r.json()["token"]
        # 无鉴权公开读：只回标题/正文/时间，无内部 ID
        pub = self.client.get("/api/public/notes/" + token)
        self.assertEqual(pub.status_code, 200)
        pj = pub.json()
        self.assertEqual(pj["title"], "目标页")
        self.assertNotIn("id", pj)
        # 再建一次返回同一个 token（幂等）
        r2 = self.client.post("/api/notes/pT/share", headers=self.H).json()
        self.assertEqual(r2["token"], token)
        # 软删后公开页 404；恢复后**不再复活**（2026-11 安全专项修复：删除期间用户多半已忘了
        # 它曾被分享，恢复出来的笔记默认私有）；重新分享后拿到的是全新令牌；撤销后 404
        self._sync(deleteNoteIds=["pT"])
        self.assertEqual(self.client.get("/api/public/notes/" + token).status_code, 404)
        self.client.post("/api/trash/pT/restore", headers=self.H)
        self.assertEqual(self.client.get("/api/public/notes/" + token).status_code, 404,
                         "回收站恢复后旧分享链接不得复活")
        self.assertFalse(self.client.get("/api/notes/pT/share", headers=self.H).json()["shared"],
                         "恢复后分享状态应为「未分享」")
        r3 = self.client.post("/api/notes/pT/share", headers=self.H).json()
        self.assertNotEqual(r3["token"], token, "重新分享必须换新令牌")
        self.assertEqual(self.client.get("/api/public/notes/" + r3["token"]).status_code, 200)
        self.assertEqual(self.client.delete("/api/notes/pT/share", headers=self.H).status_code, 200)
        self.assertEqual(self.client.get("/api/public/notes/" + r3["token"]).status_code, 404)

    def test_04_search_tag_prefix(self):
        self._sync(upsertNotes=[self._note("pTag", "嵌套标签笔记", "内容", ts=95000)])
        conn = main.get_db()
        try:
            conn.execute("UPDATE notes SET tags = ? WHERE id = 'pTag'", ('["工作/项目"]',))
            conn.commit()
        finally:
            conn.close()
        d = self.client.get("/api/search", params={"q": "嵌套标签", "tag": "工作"}, headers=self.H).json()
        self.assertIn("pTag", [h["id"] for h in d["hits"]])


class TestZ4_Phase3(unittest.TestCase):
    """阶段三：AI 会话持久化 / PAT 开放 API / Webhook 配置。沿用「阶段一用户」。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        r = cls.client.post("/api/auth/login", json={"name": "阶段一用户", "pass": "pass1234"})
        if r.status_code != 200:
            r2 = cls.client.post("/api/auth/login", json={"name": "迁移用户", "pass": "迁移密码2026"})
            admin = {"X-Auth-Token": r2.json()["token"]} if r2.status_code == 200 else ADMIN_H
            salt = secrets.token_hex(16)
            cls.client.post("/api/auth/register", json={
                "name": "阶段一用户", "pass": "pass1234",
                "securityQuestion": "", "securityAnswerHash": ""}, headers=admin)
            r = cls.client.post("/api/auth/login", json={"name": "阶段一用户", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": r.json()["token"]}

    def test_01_conversations_endpoints(self):
        # 直接造会话数据（chat 端点需要上游 Key，不在此测）
        conn = main.get_db()
        try:
            uid = conn.execute("SELECT id FROM users WHERE name = '阶段一用户'").fetchone()["id"]
            conn.execute("INSERT INTO conversations (id, user_id, title, created_at, updated_at) VALUES (?,?,?,?,?)",
                         ("convz", uid, "供应链问题", 1, 2))
            conn.execute(
                "INSERT INTO messages (conversation_id, user_id, role, content, sources, created_at) VALUES (?,?,?,?,?,?)",
                ("convz", uid, "user", "问题内容", "[]", 1))
            conn.execute(
                "INSERT INTO messages (conversation_id, user_id, role, content, sources, created_at) VALUES (?,?,?,?,?,?)",
                ("convz", uid, "assistant", "回答内容", '["pT"]', 2))
            conn.commit()
        finally:
            conn.close()
        d = self.client.get("/api/ai/conversations", headers=self.H).json()
        conv = next((c for c in d["items"] if c["id"] == "convz"), None)
        self.assertIsNotNone(conv)
        self.assertEqual(conv["count"], 2)
        d = self.client.get("/api/ai/conversations/convz/messages", headers=self.H).json()
        # assistant 的参考笔记转为独立 sources 条目
        kinds = [("sources" if i.get("type") == "sources" else i["role"]) for i in d["items"]]
        self.assertEqual(kinds, ["user", "sources", "assistant"])
        # 他人不可见（404 语义）
        tok = self.client.post("/api/auth/login", json={"name": "笔记用户", "pass": "pass1234"}).json().get("token")
        if tok:
            self.assertEqual(self.client.get("/api/ai/conversations/convz/messages",
                                             headers={"X-Auth-Token": tok}).status_code, 404)
        # 清空消息 / 删除会话
        self.assertEqual(self.client.delete("/api/ai/conversations/convz/messages", headers=self.H).status_code, 200)
        d = self.client.get("/api/ai/conversations/convz/messages", headers=self.H).json()
        self.assertEqual(d["items"], [])
        self.assertEqual(self.client.delete("/api/ai/conversations/convz", headers=self.H).status_code, 200)
        self.assertEqual(self.client.get("/api/ai/conversations/convz/messages", headers=self.H).status_code, 404)

    def test_02_pat_and_open_api(self):
        r = self.client.post("/api/tokens", json={"name": "测试令牌"}, headers=self.H)
        self.assertEqual(r.status_code, 200)
        token = r.json()["token"]
        self.assertTrue(token.startswith("jk8_"))
        # 列表不含明文
        d = self.client.get("/api/tokens", headers=self.H).json()
        self.assertNotIn(token, str(d))
        # PAT 鉴权：列出/新建/读取/删除笔记
        P = {"X-Access-Token": token}
        d = self.client.get("/api/open/v1/notes", headers=P).json()
        self.assertGreaterEqual(len(d["items"]), 1)
        nid = d["items"][0]["id"]
        d = self.client.get("/api/open/v1/notes/" + nid, headers=P).json()
        self.assertIn("content", d["note"])
        r = self.client.post("/api/open/v1/notes", json={"title": "开放API新建", "content": "内容", "tags": ["api"]},
                             headers=P)
        self.assertEqual(r.status_code, 200)
        new_id = r.json()["note"]["id"]
        r = self.client.put("/api/open/v1/notes/" + new_id, json={"content": "改过"}, headers=P)
        self.assertEqual(r.status_code, 200)
        # 无效令牌 401；无令牌 401
        self.assertEqual(self.client.get("/api/open/v1/notes", headers={"X-Access-Token": "bad"}).status_code, 401)
        self.assertEqual(self.client.get("/api/open/v1/notes").status_code, 401)
        # 删除令牌 → 立即失效
        self.client.delete("/api/tokens/" + r.json().get("note", {}).get("id", "x"), headers=self.H)  # 不存在的令牌 id → 404，不影响
        d = self.client.get("/api/tokens", headers=self.H).json()
        tid = d["items"][0]["id"]
        self.assertEqual(self.client.delete("/api/tokens/" + tid, headers=self.H).status_code, 200)
        self.assertEqual(self.client.get("/api/open/v1/notes", headers=P).status_code, 401)

    def test_03_webhook_config(self):
        self.assertEqual(self.client.put("/api/webhook", json={"url": "ftp://x"}, headers=self.H).status_code, 400)
        self.assertEqual(self.client.put("/api/webhook", json={"url": "https://example.com/hook"}, headers=self.H).status_code, 200)
        d = self.client.get("/api/webhook", headers=self.H).json()
        self.assertEqual(d["url"], "https://example.com/hook")
        self.assertTrue(d["hasSecret"])
        # 测试通知（异步投递必然失败，但接口本身 200；失败落 data/webhook.log 可见）
        self.assertEqual(self.client.post("/api/webhook/test", headers=self.H).status_code, 200)
        # 清除
        self.assertEqual(self.client.put("/api/webhook", json={"url": ""}, headers=self.H).status_code, 200)
        d = self.client.get("/api/webhook", headers=self.H).json()
        self.assertEqual(d["url"], "")
        # 批2-P2（2026-09-29 审计）：没配 Webhook 时点「测试」必须明确失败。旧实现里
        # fire_webhooks_for_user 对 0 个目标静默 return，端点照样回 200「已发出」，
        # 用户只看到成功话术、真实结果藏在 data/webhook.log —— 违反红线 10 同一可见性域。
        r = self.client.post("/api/webhook/test", headers=self.H)
        self.assertEqual(r.status_code, 400)
        self.assertIn("尚未配置", r.json().get("detail", ""))

    def test_04_chat_persists_user_message(self):
        """会话持久化链路：配 Key 后 chat 会建会话并落用户消息（不调上游——无命中时直接 canned 回复）
        这里用一篇唯一词笔记保证无命中路径稳定。"""
        old = dict(main.AI_CFG)
        real_cfg = main.CONFIG_PATH
        import tempfile as _tf
        main.CONFIG_PATH = Path(_tf.gettempdir()) / "jianji-test-ai3.yaml"
        main.AI_CFG.clear()
        main.AI_CFG["api_key"] = "sk-test"  # 有 Key：走到检索分支；用无命中笔记 → canned 回复不调上游
        try:
            r = self.client.post("/api/ai/chat",
                                 json={"question": "完全不存在的随机词组蓝鲸量子"}, headers=self.H)
            self.assertEqual(r.status_code, 200)
            self.assertIn("text/event-stream", r.headers.get("content-type", ""))
            conv_id = r.headers.get("x-conversation-id")
            self.assertTrue(conv_id)
            # 用户消息已落库（含 canned assistant）
            d = self.client.get("/api/ai/conversations/" + conv_id + "/messages", headers=self.H).json()
            self.assertTrue(any(i.get("role") == "user" and "蓝鲸量子" in i["content"] for i in d["items"]))
            # 复用会话：再问一轮，会话 id 不变
            r2 = self.client.post("/api/ai/chat", json={"question": "再来一句蓝鲸量子", "conversationId": conv_id},
                                  headers=self.H)
            self.assertEqual(r2.headers.get("x-conversation-id"), conv_id)
        finally:
            main.AI_CFG.clear()
            main.AI_CFG.update(old)
            main.CONFIG_PATH = real_cfg
            if (Path(_tf.gettempdir()) / "jianji-test-ai3.yaml").exists():
                (Path(_tf.gettempdir()) / "jianji-test-ai3.yaml").unlink()

    def test_05_search_accepts_pat(self):
        """2026-09-20 修复：/api/search 双通道鉴权（会话或 PAT），MCP search_notes 依赖此通路。"""
        r = self.client.post("/api/tokens", json={"name": "搜索令牌"}, headers=self.H)
        token = r.json()["token"]
        P = {"X-Access-Token": token}
        # PAT 可见的唯一词笔记（经 open API 创建，自身也在测 PAT 通路）
        r = self.client.post("/api/open/v1/notes",
                             json={"title": "PAT搜索蓝鲸量子", "content": "供 search PAT 用例", "tags": []}, headers=P)
        self.assertEqual(r.status_code, 200)
        nid = r.json()["note"]["id"]
        try:
            # 注意：中文查询参数必须走 params=（自动百分号编码）；
            # 裸拼在 URL 字符串里会被 TestClient 错误编码导致假失败
            d = self.client.get("/api/search", params={"q": "蓝鲸量子"}, headers=P).json()
            self.assertTrue(any(h["id"] == nid for h in d["hits"]))
            # 会话通道不受影响；无凭证/坏 PAT 401
            self.assertEqual(self.client.get("/api/search", params={"q": "蓝鲸量子"}, headers=self.H).status_code, 200)
            self.assertEqual(self.client.get("/api/search", params={"q": "x"}).status_code, 401)
            self.assertEqual(self.client.get("/api/search", params={"q": "x"}, headers={"X-Access-Token": "bad"}).status_code, 401)
            # 显式带了无效会话头 → 按会话报 401，不悄悄降级到 PAT
            self.assertEqual(self.client.get("/api/search", params={"q": "x"},
                                             headers={"X-Auth-Token": "deadbeef", **P}).status_code, 401)
        finally:
            self.client.delete("/api/open/v1/notes/" + nid, headers=P)
            d = self.client.get("/api/tokens", headers=self.H).json()
            tid = next((t["id"] for t in d["items"] if t["name"] == "搜索令牌"), None)
            if tid:
                self.client.delete("/api/tokens/" + tid, headers=self.H)
            self.assertEqual(self.client.get("/api/search", params={"q": "蓝鲸量子"}, headers=P).status_code, 401)

class TestZ5_Phase2Boost(unittest.TestCase):
    """阶段2（2026-09-20）：AI 频控 / 保存时 AI 助手偏好 / 相关笔记 / 导出 zip /
    Webhook 重试 / open notebooks+tags。沿用「阶段一用户」。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        r = cls.client.post("/api/auth/login", json={"name": "阶段一用户", "pass": "pass1234"})
        if r.status_code != 200:
            r2 = cls.client.post("/api/auth/login", json={"name": "迁移用户", "pass": "迁移密码2026"})
            admin = {"X-Auth-Token": r2.json()["token"]} if r2.status_code == 200 else ADMIN_H
            salt = secrets.token_hex(16)
            cls.client.post("/api/auth/register", json={
                "name": "阶段一用户", "pass": "pass1234",
                "securityQuestion": "", "securityAnswerHash": ""}, headers=admin)
            r = cls.client.post("/api/auth/login", json={"name": "阶段一用户", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": r.json()["token"]}

    def _sync(self, upsertNotes=(), **kw):
        body = {"upsertNotebooks": [], "upsertNotes": list(upsertNotes),
                "deleteNotebookIds": [], "deleteNoteIds": []}
        body.update(kw)
        rr = self.client.post("/api/notes/sync", json=body, headers=self.H)
        self.assertEqual(rr.status_code, 200)
        return rr.json()

    def _note(self, nid, content, title="笔记", ts=1000, tags=None, nb="nbz1"):
        return {"id": nid, "notebookId": nb, "title": title, "content": content,
                "tags": tags if tags is not None else [], "titleEdited": True, "obsidianPath": "",
                "createdAt": ts, "updatedAt": ts}

    def _clear_ai_usage(self):
        conn = main.get_db()
        try:
            conn.execute("DELETE FROM ai_usage")
            conn.commit()
        finally:
            conn.close()

    def test_01_ai_daily_quota(self):
        """频控：上限 2 → 第三次 chat 429；chat/assist 共用计数；0 = 不限。"""
        old = dict(main.AI_CFG)
        main.AI_CFG["api_key"] = "sk-quota-test"  # 有 Key 才走到频控（无命中走 canned 分支不调上游）
        main.AI_CFG["daily_limit_per_user"] = 2
        self._clear_ai_usage()
        try:
            for i in range(2):
                rr = self.client.post("/api/ai/chat", json={"question": f"频控验证独有词{i}"}, headers=self.H)
                self.assertEqual(rr.status_code, 200, "限额内应放行（无命中 canned 路径也计数）")
            rr = self.client.post("/api/ai/chat", json={"question": "频控验证独有词x"}, headers=self.H)
            self.assertEqual(rr.status_code, 429)
            self.assertIn("上限", rr.json()["detail"])
            # prefs 端点能看到用量
            d = self.client.get("/api/ai/prefs", headers=self.H).json()
            self.assertEqual(d["usedToday"], 2)
            self.assertEqual(d["dailyLimit"], 2)
            # 0 = 不限
            main.AI_CFG["daily_limit_per_user"] = 0
            rr = self.client.post("/api/ai/chat", json={"question": "频控验证独有词y"}, headers=self.H)
            self.assertEqual(rr.status_code, 200, "0 = 不限额")
        finally:
            main.AI_CFG.clear()
            main.AI_CFG.update(old)
            self._clear_ai_usage()

    def test_02_ai_prefs_and_auto_gating(self):
        """偏好读写 + 保存钩子不崩（无 Key 时后台线程静默退出，笔记不被改动）。"""
        self.assertEqual(self.client.put("/api/ai/prefs",
                         json={"autoSummary": True, "autoTagMode": "apply"}, headers=self.H).status_code, 200)
        d = self.client.get("/api/ai/prefs", headers=self.H).json()
        self.assertTrue(d["autoSummary"])
        self.assertEqual(d["autoTagMode"], "apply")
        self.assertEqual(self.client.put("/api/ai/prefs",
                         json={"autoTagMode": "bogus"}, headers=self.H).status_code, 400)
        old = str(main.AI_CFG.get("api_key") or "")
        main.AI_CFG["api_key"] = ""  # 无 Key：_auto_assist_async 应在第一道闸门返回
        try:
            self._sync(upsertNotes=[self._note("z5auto", "字" * 120, title="自动助手门禁", ts=99000)])
            import time as _t
            _t.sleep(0.3)  # 给后台线程跑完
            conn = main.get_db()
            try:
                row = conn.execute("SELECT ai_summary FROM notes WHERE id = 'z5auto'").fetchone()
                self.assertFalse(row["ai_summary"], "无 Key 时不应写摘要")
            finally:
                conn.close()
        finally:
            main.AI_CFG["api_key"] = old
            self.client.put("/api/ai/prefs", json={"autoSummary": False, "autoTagMode": "suggest"},
                            headers=self.H)
            self._sync(deleteNoteIds=["z5auto"])

    def test_03_related_notes(self):
        self._sync(upsertNotes=[
            self._note("z5r1", "供应链风控复盘的正文细节", title="供应链风控复盘", ts=98001),
            self._note("z5r2", "另一篇讨论供应链风控制度", title="供应链制度", ts=98002),
            self._note("z5r3", "完全无关的午餐记录", title="午餐", ts=98003),
        ])
        try:
            d = self.client.get("/api/notes/z5r1/related", headers=self.H).json()
            ids = [i["id"] for i in d["items"]]
            self.assertNotIn("z5r1", ids, "不得包含自身")
            self.assertIn("z5r2", ids, "标题重叠的笔记应命中")
        finally:
            self._sync(deleteNoteIds=["z5r1", "z5r2", "z5r3"])

    def test_04_export_zip(self):
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 16
        url = self.client.post("/api/attachments/导出.png", data=png, headers=self.H).json()["url"]
        self._sync(upsertNotes=[
            self._note("z5e1", "导出内容甲", title="导出甲", ts=97001, tags=["导出"]),
            self._note("z5e2", "导出内容乙", title="导出乙", ts=97002),
        ])
        try:
            self.assertEqual(self.client.get("/api/export/all").status_code, 401)
            rr = self.client.get("/api/export/all", headers=self.H)
            self.assertEqual(rr.status_code, 200)
            self.assertIn("zip", rr.headers.get("content-type", ""))
            import io as _io
            import zipfile as _zf
            with _zf.ZipFile(_io.BytesIO(rr.content)) as z:
                names = z.namelist()
                md = [n for n in names if n.endswith(".md") and "导出甲" in n]
                self.assertTrue(md, f"zip 应含笔记 md：{names}")
                self.assertIn('title: "导出甲"', z.read(md[0]).decode("utf-8"))
                self.assertIn("导出内容甲", z.read(md[0]).decode("utf-8"))
                att = [n for n in names if n.startswith("附件/")]
                self.assertTrue(att, "zip 应含附件")
                self.assertEqual(z.read(att[0]), png)
        finally:
            self._sync(deleteNoteIds=["z5e1", "z5e2"])
            self.client.delete("/api/attachments/unreferenced", headers=self.H)

    def test_05_webhook_retry(self):
        """三次指数退避重试：本地 HTTP 服务前两次 500 第三次 200，最终成功不再重试。"""
        import http.server as _hs
        import socket as _sock
        import socketserver as _ss
        import threading as _th
        import time as _t
        hits = {"n": 0}
        lock = _th.Lock()

        class H(_hs.BaseHTTPRequestHandler):
            def do_POST(self):
                # 必须把请求体读干净：BaseHTTPServer 带着未读 body 关连接，在 Windows 上
                # 会让客户端那一侧报 WinError 10053（连接被本机中止），重试链因此多走一拍、
                # 用例计数变得不确定（审计 R5 实测）。
                try:
                    _cl = int(self.headers.get("Content-Length") or 0)
                    if _cl:
                        self.rfile.read(_cl)
                except Exception:
                    pass
                with lock:
                    hits["n"] += 1
                    n = hits["n"]
                self.send_response(200 if n >= 3 else 500)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *a):
                pass

        # webhook 保存与投递都有 SSRF 预检：回环/伪回环（0.x、云元数据 100.100.x、benchmark
        # 段 198.18/15——审计 R5-F2）被拦。开发机常常没有真正的局域网地址（本机主机名解析到
        # 198.18.x 这种保留段），此时退到 127.0.0.1 并仅对本用例放行回环；
        # 拦网段本身的断言由 TestZZ2_R5_SSRF_And_Zip 独立覆盖，不依赖这里的放行。
        lan = _sock.gethostbyname(_sock.gethostname())
        restore_denied = None
        import ipaddress as _ia
        try:
            _unsafe = main._ip_is_denied(_ia.ip_address(lan)) if "." in lan else False
        except ValueError:
            _unsafe = True
        if _unsafe or lan.startswith("127."):
            lan = "127.0.0.1"
            _orig_denied = main._ip_is_denied
            main._ip_is_denied = lambda ip: _orig_denied(ip) and not (
                ip.is_loopback and str(ip) == "127.0.0.1")

            def restore_denied():
                main._ip_is_denied = _orig_denied
        srv = _ss.TCPServer((lan, 0), H)
        port = srv.server_address[1]
        _th.Thread(target=srv.serve_forever, daemon=True).start()
        old_delays = main.WEBHOOK_RETRY_DELAYS
        main.WEBHOOK_RETRY_DELAYS = (0.05, 0.05, 0.05)
        try:
            self.assertEqual(self.client.put("/api/webhook",
                             json={"url": f"http://{lan}:{port}/hook"}, headers=self.H).status_code, 200)
            self._sync(upsertNotes=[self._note("z5w1", "触发 webhook 重试", ts=96000)])
            deadline = _t.time() + 5
            while _t.time() < deadline:
                with lock:
                    if hits["n"] >= 3:
                        break
                _t.sleep(0.05)
            with lock:
                self.assertEqual(hits["n"], 3, "两次失败重试后第三次成功")
            _t.sleep(0.4)
            with lock:
                self.assertEqual(hits["n"], 3, "成功后不得继续重试")
        finally:
            main.WEBHOOK_RETRY_DELAYS = old_delays
            if restore_denied:
                restore_denied()
            srv.shutdown()
            srv.server_close()
            self.client.put("/api/webhook", json={"url": ""}, headers=self.H)
            self._sync(deleteNoteIds=["z5w1"])

    def test_06_open_notebooks_and_tags(self):
        token = self.client.post("/api/tokens", json={"name": "阶段2开放"}, headers=self.H).json()["token"]
        P = {"X-Access-Token": token}
        try:
            self._sync(upsertNotebooks=[{"id": "z5nb", "name": "开放本", "createdAt": 1}],
                       upsertNotes=[self._note("z5o1", "开放端点内容", ts=95000, tags=["开放/甲", "开放"], nb="z5nb")])
            d = self.client.get("/api/open/v1/notebooks", headers=P).json()
            self.assertTrue(any(nb["id"] == "z5nb" and nb["noteCount"] == 1 for nb in d["items"]),
                            f"应含新笔记本及其计数：{d['items']}")
            d = self.client.get("/api/open/v1/tags", headers=P).json()
            tags = {t["tag"]: t["count"] for t in d["items"]}
            self.assertIn("开放", tags)
            self.assertEqual(self.client.get("/api/open/v1/notebooks").status_code, 401)
            self.assertEqual(self.client.get("/api/open/v1/tags").status_code, 401)
        finally:
            self._sync(deleteNoteIds=["z5o1"], deleteNotebookIds=["z5nb"])
            d = self.client.get("/api/tokens", headers=self.H).json()
            tid = next((t["id"] for t in d["items"] if t["name"] == "阶段2开放"), None)
            if tid:
                self.client.delete("/api/tokens/" + tid, headers=self.H)

    def test_07_pin_templates_wrapped(self):
        """第二批：置顶端点 / 模板 CRUD / 年度统计。"""
        import datetime as _dt
        year = _dt.date.today().year
        jan = int(_dt.datetime(year, 1, 15).timestamp() * 1000)
        aug = int(_dt.datetime(year, 8, 20).timestamp() * 1000)
        self._sync(upsertNotes=[
            self._note("z6p1", "置顶内容甲", title="置顶甲", ts=jan, tags=["年度/甲"]),
            self._note("z6p2", "置顶内容乙", title="置顶乙", ts=aug, tags=["年度"]),
        ])
        try:
            # 置顶：默认 0 → 置 1 → 再 0；401/404 路径
            self.assertEqual(self.client.put("/api/notes/z6p1/pin",
                             json={"pinned": True}, headers=self.H).status_code, 200)
            conn = main.get_db()
            try:
                self.assertEqual(conn.execute("SELECT pinned FROM notes WHERE id='z6p1'").fetchone()["pinned"], 1)
                self.assertEqual(conn.execute("SELECT updated_at FROM notes WHERE id='z6p1'").fetchone()["updated_at"],
                                 jan, "置顶是元数据操作，不得碰 updated_at")
            finally:
                conn.close()
            d = self.client.get("/api/notes", headers=self.H).json()
            self.assertTrue(next(n for n in d["notes"] if n["id"] == "z6p1")["pinned"])
            self.client.put("/api/notes/z6p1/pin", json={"pinned": False}, headers=self.H)
            self.assertEqual(self.client.put("/api/notes/zzz/pin",
                             json={"pinned": True}, headers=self.H).status_code, 404)
            self.assertEqual(self.client.put("/api/notes/z6p1/pin", json={"pinned": True}).status_code, 401)
            # 模板 CRUD
            self.assertEqual(self.client.get("/api/templates").status_code, 401)
            d = self.client.post("/api/templates", json={"name": "会议纪要", "content": "# 会议\n- 议题："}, headers=self.H).json()
            tid = d["id"]
            d = self.client.get("/api/templates", headers=self.H).json()
            self.assertEqual(d["items"][0]["name"], "会议纪要")
            self.assertEqual(self.client.get("/api/templates/" + tid, headers=self.H).json()["template"]["content"], "# 会议\n- 议题：")
            self.assertEqual(self.client.put("/api/templates/" + tid,
                             json={"name": "周会", "content": "改"}, headers=self.H).status_code, 200)
            self.assertEqual(self.client.post("/api/templates", json={"name": " "}, headers=self.H).status_code, 400)
            self.assertEqual(self.client.delete("/api/templates/" + tid, headers=self.H).status_code, 200)
            self.assertEqual(self.client.delete("/api/templates/" + tid, headers=self.H).status_code, 404)
            # 年度统计
            d = self.client.get("/api/stats/year", params={"year": year}, headers=self.H).json()
            self.assertGreaterEqual(d["notes"], 2)
            self.assertEqual(d["months"][0], 1)
            self.assertEqual(d["months"][7], 1)
            self.assertEqual(d["months"][0] >= 1 and d["months"][7] >= 1, True, "1 月与 8 月各应至少 1 篇")
            self.assertEqual(d["topMonth"], d["months"].index(max(d["months"])) + 1, "topMonth 应与逐月数组自洽")
            tags = {t["tag"]: t["count"] for t in d["topTags"]}
            self.assertIn("年度", tags)
            self.assertTrue(d["activeDays"] >= 1)
            self.assertTrue(d["longest"] and d["longest"]["charLen"] >= 4)
            self.assertEqual(self.client.get("/api/stats/year", params={"year": 1800}, headers=self.H).status_code, 400)
        finally:
            self._sync(deleteNoteIds=["z6p1", "z6p2"])
            self.client.put("/api/notes/z6p1/pin", json={"pinned": False}, headers=self.H)

    def test_08_transcribe(self):
        """第二批：语音转录——门控/鉴权/MIME/上游转发（mock）/502/频控共用。"""
        H2 = {**self.H, "Content-Type": "audio/webm"}
        self._clear_ai_usage()
        # 未配置 → 400（提示去配置）；未登录 → 401
        self.assertEqual(self.client.post("/api/ai/transcribe", data=b"x", headers=H2).status_code, 400)
        self.assertIn("语音转录", self.client.post("/api/ai/transcribe", data=b"x", headers=H2).json()["detail"])
        self.assertEqual(self.client.post("/api/ai/transcribe", data=b"x",
                         headers={"Content-Type": "audio/webm"}).status_code, 401)
        old = dict(main.AI_CFG)
        main.AI_CFG["audio_api_key"] = "sk-a"
        main.AI_CFG["audio_model"] = "test-model"
        main.AI_CFG["audio_base_url"] = "https://audio.example"
        captured = {}

        def fake_upstream(cfg, data, mime):
            captured["mime"] = mime
            captured["len"] = len(data)
            return {"text": "  语音转写内容  "}

        orig_up = main._transcribe_upstream
        main._transcribe_upstream = fake_upstream
        try:
            r = self.client.post("/api/ai/transcribe", data=b"0" * 100, headers=H2)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["text"], "语音转写内容")
            self.assertEqual(captured["mime"], "audio/webm")
            self.assertEqual(captured["len"], 100)
            # 不支持的 MIME → 400；空音频 → 400
            self.assertEqual(self.client.post("/api/ai/transcribe", data=b"x",
                             headers={**self.H, "Content-Type": "audio/flac"}).status_code, 400)
            self.assertEqual(self.client.post("/api/ai/transcribe", data=b"", headers=H2).status_code, 400)
            # 上游异常 → 502 可见
            def boom(cfg, data, mime):
                raise RuntimeError("upstream boom")
            main._transcribe_upstream = boom
            r = self.client.post("/api/ai/transcribe", data=b"x", headers=H2)
            self.assertEqual(r.status_code, 502)
            # 与 chat 共用每日频控。上游失败已回滚计数（2026-09-21 审计修复 #22）：
            # 只有成功那次计入 → usedToday == 1
            d = self.client.get("/api/ai/prefs", headers=self.H).json()
            self.assertEqual(d["usedToday"], 1)
        finally:
            main._transcribe_upstream = orig_up
            main.AI_CFG.clear()
            main.AI_CFG.update(old)
            self._clear_ai_usage()

        # 配置读写（admin 字段）——CONFIG_PATH 指向临时文件，绝不写真实 config.yaml
        import tempfile as _tf2
        real_cfg2 = main.CONFIG_PATH
        main.CONFIG_PATH = Path(_tf2.gettempdir()) / "jianji-test-audio.yaml"
        try:
            self.assertEqual(self.client.put("/api/ai/config",
                             json={"audioModel": "m1"}, headers=ADMIN_H).status_code, 200)
            d = self.client.get("/api/ai/config", headers=self.H).json()
            self.assertIn("audioConfigured", d)
            self.assertEqual(d["audioModel"], "m1")
        finally:
            main.CONFIG_PATH = real_cfg2
            main.AI_CFG["audio_model"] = ""
            main.AI_CFG["audio_api_key"] = ""

    def test_08b_transcribe_base_url(self):
        """语音接口地址输入域名或以 /v1 结尾时，不会生成重复路径。"""
        from unittest.mock import patch

        class Reply:
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def read(self): return b'{"text":"ok"}'

        seen = []
        def fake_open(req, timeout):
            seen.append(req.full_url)
            return Reply()

        class FakeOpener:
            def open(self, req, timeout=None):
                return fake_open(req, timeout)

        # Round44 起上游走 _urllib_opener(url).open()（本地免代理），mock 的新接缝在此
        with patch.object(main, "_urllib_opener", lambda url: FakeOpener()):
            for base in ("https://audio.example", "https://audio.example/v1",
                         "https://audio.example/v1/audio/transcriptions"):
                result = main._transcribe_upstream(
                    {"audio_base_url": base, "audio_model": "m1", "audio_api_key": "test"},
                    b"audio", "audio/webm")
                self.assertEqual(result["text"], "ok")
        self.assertEqual(seen, ["https://audio.example/v1/audio/transcriptions"] * 3)

    def test_09_linkpreview(self):
        """第三批：链接预览——SSRF 拦截 / OG 解析 / 缓存命中 / 抓取失败 502+空缓存。"""
        self.assertEqual(self.client.post("/api/linkpreview", json={"url": "http://127.0.0.1:8008"}).status_code, 401)
        for bad in ("http://127.0.0.1/x", "http://192.168.0.40/x", "http://localhost/x",
                    "file:///etc/passwd", "ftp://example.com/x", "https://[::1]/x"):
            r = self.client.post("/api/linkpreview", json={"url": bad}, headers=self.H)
            self.assertEqual(r.status_code, 400, f"{bad} 应被 SSRF 防线拦截")
        # 公网域名 + mock 页面 → OG 解析 + 二次调用走缓存
        calls = {"n": 0}

        def fake_page(url):
            calls["n"] += 1
            return ('<html><head><meta property="og:title" content="示例页面标题"/>' +
                    '<meta property="og:description" content="这是页面描述"/>' +
                    '<meta property="og:image" content="/img/cover.jpg"/></head>' +
                    '<body><title>fallback</title></body></html>')

        orig = main._lp_fetch_page
        main._lp_fetch_page = fake_page
        try:
            r = self.client.post("/api/linkpreview", json={"url": "https://example.com/a"}, headers=self.H)
            self.assertEqual(r.status_code, 200)
            d = r.json()
            self.assertEqual(d["title"], "示例页面标题")
            self.assertEqual(d["description"], "这是页面描述")
            self.assertEqual(d["image"], "https://example.com/img/cover.jpg")  # 相对路径补全
            self.assertFalse(d["cached"])
            r2 = self.client.post("/api/linkpreview", json={"url": "https://example.com/a"}, headers=self.H)
            self.assertTrue(r2.json()["cached"])
            self.assertEqual(calls["n"], 1, "缓存命中后不再外呼")
        finally:
            main._lp_fetch_page = orig

        def bad_page(url):
            raise RuntimeError("conn refused")

        main._lp_fetch_page = bad_page
        try:
            r = self.client.post("/api/linkpreview", json={"url": "https://example.com/broken"}, headers=self.H)
            self.assertEqual(r.status_code, 502)
        finally:
            main._lp_fetch_page = orig
        conn = main.get_db()
        try:
            conn.execute("DELETE FROM link_previews")
            conn.commit()
        finally:
            conn.close()

    def test_09b_ssrf_guard_active(self):
        """P0 回归守卫（2026-09-23）：_lp_fetch_page 必须走 _safe_fetch。
        历史上这里曾出现同名二次定义（裸 urlopen 版）覆盖安全版——逐跳重定向复检失效，
        而既有用例全部 mock 本函数，测不出「生效的是哪份实现」。"""
        import inspect
        import re
        src = inspect.getsource(main._lp_fetch_page)
        self.assertIn("_safe_fetch", src, "链接预览抓取必须经 _safe_fetch（SSRF 逐跳复检）")
        self.assertFalse(re.search(r"urllib\.request\.urlopen", src),
                         "_lp_fetch_page 内不得出现裸 urlopen")
        # 同名定义只能有一份：全文件计数
        with open(str(Path(main.__file__)), encoding="utf-8") as f:
            defs = f.read().count("def _lp_fetch_page")
        self.assertEqual(defs, 1, "main.py 中 _lp_fetch_page 出现重复定义——后定义会覆盖前定义")

    def test_10_ocr_search_merge(self):
        """第三批：图片上传后台 OCR（mock 上游）→ ocr_text 入库 → 全文搜索命中归属笔记。"""
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 120
        r = self.client.post("/api/attachments/扫描件.png", data=png,
                             headers={**self.H, "Content-Type": "image/png"})
        self.assertEqual(r.status_code, 200)
        url = r.json()["url"]
        path = url.split("/attachments/", 1)[1]
        # 图片被笔记引用
        self._sync(upsertNotes=[self._note("z7ocr", f"扫描图 ![]({url})", title="扫描笔记", ts=94000)])
        old = dict(main.AI_CFG)
        main.AI_CFG["vision_api_key"] = "sk-v"
        main.AI_CFG["vision_model"] = "vl-test"
        main.AI_CFG["vision_base_url"] = "https://vision.example"
        self._clear_ai_usage()

        def fake_ocr(cfg, data, mime):
            self.assertEqual(mime, "image/png")
            self.assertEqual(data, png)
            return "发票号码 FA-2026-0999 客户全称"

        orig = main._ocr_upstream
        main._ocr_upstream = fake_ocr
        try:
            _REAL_OCR_ASYNC(r.json()["id"])  # 直接同步调用原函数；线程逻辑同一函数
            conn = main.get_db()
            try:
                row = conn.execute("SELECT ocr_text FROM attachments WHERE path = ?", (path,)).fetchone()
                self.assertIn("FA-2026-0999", row["ocr_text"])
            finally:
                conn.close()
            # 搜索 OCR 词 → 命中引用该图的笔记（笔记正文不含这个词）
            d = self.client.get("/api/search", params={"q": "FA-2026-0999"}, headers=self.H).json()
            self.assertIn("z7ocr", [h["id"] for h in d["hits"]], "OCR 文本应让图片所属笔记可被搜索")
        finally:
            main._ocr_upstream = orig
            main.AI_CFG.clear()
            main.AI_CFG.update(old)
            self._clear_ai_usage()
            self._sync(deleteNoteIds=["z7ocr"])
            self.client.delete("/api/attachments/unreferenced", headers=self.H)

    def test_11_semantic_search(self):
        """第四批：混合语义检索——FTS 字面搜不到时向量补召回；未配置零影响；重建任务。"""
        self._sync(upsertNotes=[
            self._note("z8s1", "今年的年假出行计划去云南", title="年假计划", ts=93001),
            self._note("z8s2", "完全无关的天气记录", title="天气", ts=93002),
        ])
        # 未配置 embedding：查询「度假安排」FTS 搜不到（字面不同）→ 空结果（旧行为）
        d = self.client.get("/api/search", params={"q": "度假安排"}, headers=self.H).json()
        self.assertEqual([h["id"] for h in d["hits"] if h["id"].startswith("z8")], [])
        old = dict(main.AI_CFG)
        main.AI_CFG["embedding_api_key"] = "sk-e"
        main.AI_CFG["embedding_model"] = "bge-test"
        main.AI_CFG["embedding_base_url"] = "https://emb.example"

        def fake_embed(cfg, texts):
            # 「度假」与「年假」语义近（mock 让它们同向），「天气」正交
            out = []
            for t in texts:
                v = [1.0, 0.0] if ("年假" in t or "度假" in t) else [0.0, 1.0]
                out.append(v)
            return out

        orig = main._embed_upstream
        main._embed_upstream = fake_embed
        try:
            # 重建（同步等后台线程完成）
            self.assertEqual(self.client.post("/api/ai/embeddings/rebuild", headers=self.H).status_code, 200)
            import time as _t
            deadline = _t.time() + 5
            while _t.time() < deadline:
                st = self.client.get("/api/ai/embeddings/status", headers=self.H).json()
                if not st["rebuildRunning"]:
                    break
                _t.sleep(0.05)
            self.assertTrue(st["configured"])
            self.assertGreaterEqual(st["withVectors"], 1)
            # 语义补召回：字面不同但向量近似 → z8s1 命中；z8s2 正交且低于阈值 → 不命中
            d = self.client.get("/api/search", params={"q": "度假安排"}, headers=self.H).json()
            ids = [h["id"] for h in d["hits"]]
            self.assertIn("z8s1", ids, "语义近义应补召回")
            self.assertNotIn("z8s2", ids, "正交向量不得混入")
            # FTS 正常命中时语义不重复（去重）
            d = self.client.get("/api/search", params={"q": "年假"}, headers=self.H).json()
            self.assertEqual([h["id"] for h in d["hits"]].count("z8s1"), 1)
            # 上游异常静默降级：FTS 结果仍在
            def boom(cfg, texts):
                raise RuntimeError("embed down")
            main._embed_upstream = boom
            d = self.client.get("/api/search", params={"q": "年假"}, headers=self.H).json()
            self.assertIn("z8s1", [h["id"] for h in d["hits"]])
        finally:
            main._embed_upstream = orig
            main.AI_CFG.clear()
            main.AI_CFG.update(old)
            self._sync(deleteNoteIds=["z8s1", "z8s2"])
            conn = main.get_db()
            try:
                conn.execute("DELETE FROM note_vectors")
                conn.commit()
            finally:
                conn.close()

    def test_12_per_save_embedding_is_built(self):
        """审计 B1 回归（2026-09-30）：保存时的增量向量曾在 `except Exception: pass` 里
        全量静默失败——SELECT 只取 content 却读 note["title"]，而 get_db 设了
        sqlite3.Row（main.py:423），取缺失键必抛 IndexError。既有 test_11 只测「全量重建」
        路径，恰好绕开这条，所以它一直绿、这条一直坏。"""
        old = dict(main.AI_CFG)
        main.AI_CFG["embedding_api_key"] = "sk-e"
        main.AI_CFG["embedding_model"] = "bge-test"
        main.AI_CFG["embedding_base_url"] = "https://emb.example"
        orig = main._embed_upstream
        sent = []

        def fake_embed(cfg, texts):
            sent.append(list(texts))
            return [[1.0, 0.0] for _ in texts]

        main._embed_upstream = fake_embed
        try:
            self._sync(upsertNotes=[self._note("z8p1", "新建即应建出向量的正文，长度足够", title="保存即建向量", ts=93101)])
            main._BG_QUEUE.join()
            conn = main.get_db()
            try:
                rows = conn.execute("SELECT vec FROM note_vectors WHERE note_id = 'z8p1'").fetchall()
            finally:
                conn.close()
            self.assertEqual(len(rows), 1, "每次保存的增量向量必须真的建出来（B1 曾 100% 静默不落）")
            self.assertTrue(sent and "保存即建向量" in sent[0][0],
                            "送给 embedding 的文本必须带标题；漏取 title 会让整条路径抛错")
        finally:
            main._embed_upstream = orig
            main.AI_CFG.clear()
            main.AI_CFG.update(old)
            self._sync(deleteNoteIds=["z8p1"])
            conn = main.get_db()
            try:
                conn.execute("DELETE FROM note_vectors")
                conn.commit()
            finally:
                conn.close()

    def test_13_cross_user_notebook_upsert_is_not_counted_as_applied(self):
        """审计 B9 回归：notebook upsert 的 `WHERE notebooks.user_id = excluded.user_id`
        可以把整条写入拦掉，旧代码不看 rowcount 仍 +=1 → 「一条没改」也回「已应用」。"""
        other = "z8-other-user"
        conn = main.get_db()
        try:
            conn.execute("INSERT INTO notebooks (id, user_id, name, created_at) VALUES (?,?,?,?)",
                         ("z8nbX", other, "别人的原名", 1))
            conn.commit()
        finally:
            conn.close()
        try:
            d = self._sync(upsertNotebooks=[{"id": "z8nbX", "name": "我想顶掉", "createdAt": 1, "updatedAt": 1}])
            applied = d["applied"]
            self.assertEqual(applied["notebooks"], 0, "别人的笔记本被守卫拦掉时不得计入已应用")
            self.assertGreaterEqual(applied["stale"], 1, "应如实回落到陈旧/冲突计数")
            conn = main.get_db()
            try:
                name = conn.execute("SELECT name FROM notebooks WHERE id = 'z8nbX'").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(name, "别人的原名", "跨用户顶包不得改动对方的行")
        finally:
            conn = main.get_db()
            try:
                conn.execute("DELETE FROM notebooks WHERE id = 'z8nbX'")
                conn.commit()
            finally:
                conn.close()

    def test_14_attachment_bytes_removed_when_db_write_fails(self):
        """审计 B8 回归：附件是先写盘再落库，落库失败会留下「库里没有、磁盘有」的隐形字节
        （不进配额、不被未引用清理看到、导出也不带）。"""
        uid = self.client.get("/api/me", headers=self.H).json()["user"]["id"]
        dest = main.ATTACH_DIR / "202609" / "z8b8a.bin"
        rel = "202609/z8b8a.bin"
        try:
            with self.assertRaises(TypeError):
                # ext 传不可哈希值 → INSERT 参数求值阶段（即文件已写完之后）抛错
                main._persist_attachment("z8b8a", rel, ["not-hashable"], dest, "z8b8a.bin", uid, b"x" * 32)
            self.assertFalse(dest.exists(), "落库失败必须回收刚写的文件（B8）")
            conn = main.get_db()
            try:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM attachments WHERE id='z8b8a'").fetchone()[0], 0)
            finally:
                conn.close()
        finally:
            try:
                dest.unlink(missing_ok=True)
            except Exception:
                pass




class TestZ6_EfficiencyBatch(unittest.TestCase):
    """效率批（2026-09-20 第三轮调研落地）：分享有效期 / SSE 版本通道 /
    AI 自动周报（幂等 + 聚合窗口）。沿用「阶段一用户」。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        r = cls.client.post("/api/auth/login", json={"name": "阶段一用户", "pass": "pass1234"})
        if r.status_code != 200:
            r2 = cls.client.post("/api/auth/login", json={"name": "迁移用户", "pass": "迁移密码2026"})
            admin = {"X-Auth-Token": r2.json()["token"]} if r2.status_code == 200 else ADMIN_H
            salt = secrets.token_hex(16)
            cls.client.post("/api/auth/register", json={
                "name": "阶段一用户", "pass": "pass1234",
                "securityQuestion": "", "securityAnswerHash": ""}, headers=admin)
            r = cls.client.post("/api/auth/login", json={"name": "阶段一用户", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": r.json()["token"]}
        cls.user_id = cls.client.get("/api/me", headers=cls.H).json()["user"]["id"]

    def _sync(self, upsertNotes=(), deleteNoteIds=()):
        rr = self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [], "upsertNotes": list(upsertNotes),
            "deleteNotebookIds": [], "deleteNoteIds": list(deleteNoteIds)}, headers=self.H)
        self.assertEqual(rr.status_code, 200)
        return rr.json()

    def _note(self, nid, content, title="笔记", ts=1000):
        return {"id": nid, "notebookId": "nbz1", "title": title, "content": content,
                "tags": [], "titleEdited": True, "obsidianPath": "",
                "createdAt": ts, "updatedAt": ts}

    # ---------- ① 分享链接有效期 ----------

    def test_01_share_expiry_flow(self):
        nid = "effshare1"
        self._sync([self._note(nid, "有效期验证内容", title="分享有效期")])
        # 不带字段 = 永久（兼容存量）
        r = self.client.post(f"/api/notes/{nid}/share", json={}, headers=self.H)
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.json().get("expiresAt"))
        token = r.json()["token"]
        # 补设 7 天有效期（对已存在链接 UPDATE）
        r2 = self.client.post(f"/api/notes/{nid}/share", json={"expiresInDays": 7}, headers=self.H)
        self.assertEqual(r2.status_code, 200)
        exp = r2.json()["expiresAt"]
        self.assertIsNotNone(exp)
        self.assertTrue(abs(exp - (main.now_ms() + 7 * 24 * 3600 * 1000)) < 60000)
        # 状态接口回显
        g = self.client.get(f"/api/notes/{nid}/share", headers=self.H).json()
        self.assertEqual(g["expiresAt"], exp)
        # 未过期：公开端点 200
        p = self.client.get(f"/api/public/notes/{token}")
        self.assertEqual(p.status_code, 200)
        # 直接把库里 expires_at 改到过去 → 410 过期
        conn = main.get_db()
        try:
            conn.execute("UPDATE shares SET expires_at = ? WHERE token = ?", (main.now_ms() - 1000, token))
            conn.commit()
        finally:
            conn.close()
        p2 = self.client.get(f"/api/public/notes/{token}")
        self.assertEqual(p2.status_code, 410)
        # 非法参数：0 天 / 366 天
        for bad in (0, 366):
            self.assertEqual(self.client.post(f"/api/notes/{nid}/share",
                                              json={"expiresInDays": bad}, headers=self.H).status_code, 400)

    # ---------- ⑤ SSE 版本通道 ----------

    def test_02_sse_version_channel(self):
        # health 暴露数据版本号
        h = self.client.get("/api/health").json()
        self.assertIn("v", h)
        v0 = h["v"]
        # 无 token 401；坏 token 401（都在进入流式响应前拒绝，测试不会挂起）
        self.assertEqual(self.client.get("/api/events").status_code, 401)
        self.assertEqual(self.client.get("/api/events?token=badtoken").status_code, 401)
        # 写操作推版本：sync 有 applied 时 +1
        self._sync([self._note("effsse1", "版本通道验证", title="SSE版本")])
        v1 = self.client.get("/api/health").json()["v"]
        self.assertEqual(v1, v0 + 1)
        # 空同步（无变更）不推版本
        self._sync([])
        self.assertEqual(self.client.get("/api/health").json()["v"], v1)

    # ---------- ⑥ AI 自动周报 ----------

    def _patch_ai(self, report_text="# 本周概览\n测试周报内容"):
        """替换 _ai_stream_upstream 为假上游（上下文管理器返回 .read() 可读对象）。"""
        outer = self

        class _FakeResp:
            def __init__(self, obj):
                self._b = json.dumps(obj).encode("utf-8")

            def read(self):
                return self._b

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_upstream(cfg, payload):
            outer._last_payload = payload  # 供断言提示词里带笔记标题
            return _FakeResp({"choices": [{"message": {"content": report_text}}]})

        self._orig_upstream = main._ai_stream_upstream
        main._ai_stream_upstream = fake_upstream

    def _unpatch_ai(self):
        main._ai_stream_upstream = self._orig_upstream

    def _clear_weekly(self):
        conn = main.get_db()
        try:
            conn.execute("DELETE FROM weekly_reports")
            conn.execute("DELETE FROM notes WHERE title LIKE '周报 %'")
            conn.execute("DELETE FROM notebooks WHERE name = '周报'")
            conn.commit()
        finally:
            conn.close()

    def test_03_weekly_report_generate_and_idempotent(self):
        self._clear_weekly()
        now = datetime.datetime.now()
        week_start = main._week_start_ms(now)
        # 一篇上周更新的笔记（窗口内）+ 一篇远古笔记（窗口外，不得进报告）
        self._sync([
            self._note("effwk1", "上周写的验证内容若干", title="周报素材甲", ts=week_start - 3 * 24 * 3600 * 1000),
            self._note("effwk0", "远古内容", title="远古笔记", ts=1000),
        ])
        conn = main.get_db()
        try:
            conn.execute("UPDATE notes SET updated_at = ? WHERE id = 'effwk1'",
                         (week_start - 3 * 24 * 3600 * 1000,))
            conn.commit()
        finally:
            conn.close()
        # 打开开关 + 假上游
        old_enabled = main.AI_CFG.get("weekly_report_enabled")
        old_day = main.AI_CFG.get("weekly_report_day")
        old_hour = main.AI_CFG.get("weekly_report_hour")
        old_key = main.AI_CFG.get("api_key")
        main.AI_CFG["weekly_report_enabled"] = 1
        main.AI_CFG["api_key"] = "test-key"
        try:
            self._patch_ai()
            # 触发时刻 = 今天（day/hour 配置对齐即可过闸）
            main.AI_CFG["weekly_report_day"] = now.weekday()
            main.AI_CFG["weekly_report_hour"] = max(0, now.hour - 1)
            main._weekly_reports_tick(now=now)
            wk = main._week_key(now)
            conn = main.get_db()
            try:
                rows = conn.execute("SELECT note_id FROM weekly_reports WHERE week = ? AND user_id = ?",
                                    (wk, self.user_id)).fetchall()
                self.assertEqual(len(rows), 1, "本周只应生成一篇")
                nid = rows[0]["note_id"]
                note = conn.execute("SELECT * FROM notes WHERE id = ?", (nid,)).fetchone()
                self.assertIsNotNone(note)
                self.assertEqual(note["title"], f"周报 {wk}")
                self.assertIn("测试周报内容", note["content"])
                # 素材甲在提示词里，远古笔记不在
                self.assertIn("周报素材甲", json.dumps(self._last_payload, ensure_ascii=False))
                self.assertNotIn("远古笔记", json.dumps(self._last_payload, ensure_ascii=False))
                nb = conn.execute("SELECT name FROM notebooks WHERE id = ?", (note["notebook_id"],)).fetchone()
                self.assertEqual(nb["name"], "周报")
            finally:
                conn.close()
            # 幂等：再跑一轮不重复生成
            main._weekly_reports_tick(now=now)
            conn = main.get_db()
            try:
                cnt = conn.execute("SELECT COUNT(*) AS c FROM weekly_reports WHERE week = ? AND user_id = ?",
                                   (wk, self.user_id)).fetchone()["c"]
                self.assertEqual(cnt, 1)
            finally:
                conn.close()
            # 关闭开关：清掉记录后 tick 不再生成
            main.AI_CFG["weekly_report_enabled"] = 0
            self._clear_weekly()
            main._weekly_reports_tick(now=now)
            conn = main.get_db()
            try:
                cnt = conn.execute("SELECT COUNT(*) AS c FROM weekly_reports").fetchone()["c"]
                self.assertEqual(cnt, 0)
            finally:
                conn.close()
        finally:
            self._unpatch_ai()
            main.AI_CFG["weekly_report_enabled"] = old_enabled
            main.AI_CFG["weekly_report_day"] = old_day
            main.AI_CFG["weekly_report_hour"] = old_hour
            main.AI_CFG["api_key"] = old_key

    def test_04b_purge_hygiene(self):
        """第四轮：彻底删除连带清理 shares/links；purge_stale_rows 清过期分享与孤儿行。"""
        # 造两篇笔记，A 链接到 B；给 A 建分享（带过期时间）
        self._sync([
            self._note("hygA", "见 [[hygB]]", title="卫生甲"),
            self._note("hygB", "被链接的笔记", title="卫生乙"),
        ])
        r = self.client.post("/api/notes/hygA/share", json={}, headers=self.H)
        self.assertEqual(r.status_code, 200)
        self._sync([], deleteNoteIds=["hygB"])   # hygB 软删
        conn = main.get_db()
        try:
            # 软删状态 links 仍在
            self.assertGreaterEqual(
                conn.execute("SELECT COUNT(*) AS c FROM links WHERE note_id = 'hygA'").fetchone()["c"], 1)
        finally:
            conn.close()
        # 彻底删除 hygB → 其 links（含 target 方向）应清空
        conn = main.get_db()
        try:
            n = main._purge_one(conn, "hygB", self.user_id)
            conn.commit()
            self.assertEqual(n, 1)
        finally:
            conn.close()
        conn = main.get_db()
        try:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) AS c FROM links WHERE note_id = 'hygB' OR target_note_id = 'hygB'").fetchone()["c"], 0)
        finally:
            conn.close()
        # hygA 先软删进回收站，再彻底删除 → 分享行连带消失
        self._sync([], deleteNoteIds=["hygA"])
        conn = main.get_db()
        try:
            main._purge_one(conn, "hygA", self.user_id)
            conn.commit()
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) AS c FROM shares WHERE note_id = 'hygA'").fetchone()["c"], 0)
        finally:
            conn.close()
        # purge_stale_rows：过期分享行被清（hygA 的分享已随 purge 删除，再造一条过期孤儿验证）
        conn = main.get_db()
        try:
            conn.execute(
                "INSERT INTO shares (token, note_id, user_id, created_at, expires_at) VALUES ('hygtok', 'ghost', ?, 1, 1)",
                (self.user_id,))
            conn.commit()
            main.purge_stale_rows(conn)
            conn.commit()
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) AS c FROM shares WHERE token = 'hygtok'").fetchone()["c"], 0)
        finally:
            conn.close()

    def test_04_export_options(self):
        """效率批：/api/export/all 的 attachments / trash 参数。"""
        import io as _io
        import zipfile as _zf
        # 造数据：存活笔记 + 软删笔记 + 一个附件
        self._sync([self._note("expa1", "存活笔记内容", title="导出存活")])
        self._sync([self._note("expt1", "回收站里的笔记", title="导出回收站")])
        self._sync([], deleteNoteIds=["expt1"])
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
        up = self.client.post("/api/attachments/export_att.png", data=png, headers=self.H)
        self.assertEqual(up.status_code, 200, up.text)

        # 默认：含附件、不含回收站
        r = self.client.get("/api/export/all", headers=self.H)
        self.assertEqual(r.status_code, 200)
        names = _zf.ZipFile(_io.BytesIO(r.content)).namelist()
        self.assertTrue(any(n.startswith("笔记/") for n in names))
        self.assertTrue(any(n.startswith("附件/") for n in names), "默认应包含附件")
        self.assertFalse(any(n.startswith("回收站/") for n in names))

        # trash=1 → 回收站目录出现
        r2 = self.client.get("/api/export/all", params={"trash": 1}, headers=self.H)
        names2 = _zf.ZipFile(_io.BytesIO(r2.content)).namelist()
        self.assertTrue(any(n.startswith("回收站/") for n in names2))

        # attachments=0 → 附件目录消失
        r3 = self.client.get("/api/export/all", params={"attachments": 0, "trash": 1}, headers=self.H)
        names3 = _zf.ZipFile(_io.BytesIO(r3.content)).namelist()
        self.assertFalse(any(n.startswith("附件/") for n in names3))
        self.assertTrue(any(n.startswith("回收站/") for n in names3))

    def test_04_weekly_report_config_roundtrip(self):
        """AI 配置端点：周报三键写入并回显（CONFIG_PATH 重定向隔离，绝不碰真实 yaml）。"""
        real_cfg = main.CONFIG_PATH
        main.CONFIG_PATH = Path(tempfile.gettempdir()) / "jianji-test-weekly.yaml"
        try:
            r = self.client.put("/api/ai/config", headers=ADMIN_H, json={
                "weeklyReportEnabled": True, "weeklyReportDay": 2, "weeklyReportHour": 9})
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json().get("ok"))
            self.assertTrue(main.CONFIG_PATH.exists())
            text = main.CONFIG_PATH.read_text(encoding="utf-8")
            self.assertIn("weekly_report_enabled", text)
            self.assertIn("weekly_report_day", text)
            g = self.client.get("/api/ai/config", headers=ADMIN_H).json()
            self.assertTrue(g["weeklyReportEnabled"])
            self.assertEqual(g["weeklyReportDay"], 2)
            self.assertEqual(g["weeklyReportHour"], 9)
            # 收尾关掉，避免进程内 AI_CFG 残留开关影响后续用例
            self.client.put("/api/ai/config", headers=ADMIN_H, json={"weeklyReportEnabled": False})
        finally:
            if main.CONFIG_PATH.exists():
                main.CONFIG_PATH.unlink()
            main.CONFIG_PATH = real_cfg


class TestM1_CookieSession(unittest.TestCase):
    """第十三轮·M1：HttpOnly cookie 会话 + CSRF + 滑动续期 + 并发上限 + Secure 位"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        tok = cls.client.post("/api/auth/login", json={
            "name": "周可", "pass": "pass1234"}).json().get("token")  # harness 自动 mode=token
        cls.H = {"X-Auth-Token": tok}
        uid = cls.client.post("/api/auth/register", json={
            "name": "M1用户", "pass": "m1pass123"}, headers=cls.H).json()["user"]["id"]
        d = cls.client.post("/api/auth/login", json={"name": "M1用户", "pass": "m1pass123"}).json()
        cls.tok = d["token"]

    def _cookie_hdr(self):
        return {"Cookie": main.SESSION_COOKIE + "=" + self.tok}

    def test_01_login_sets_httponly_cookie_and_no_token_without_mode(self):
        c2 = TestClient(main.app)
        r = c2.post("/api/auth/login", json={"name": "M1用户", "pass": "m1pass123", "mode": ""})  # 显式空 mode = 模拟浏览器
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("token", r.json(), "浏览器通道响应不得含凭据")
        ck = r.headers.get("set-cookie", "")
        self.assertIn(main.SESSION_COOKIE + "=", ck)
        self.assertIn("HttpOnly", ck)
        self.assertIn("samesite=lax", ck.lower())
        self.assertNotIn("Secure", ck, "http 请求不得带 Secure（cookie 会被浏览器丢弃）")

    def test_02_cookie_auth_works_and_csrf_enforced(self):
        self.assertEqual(self.client.get("/api/me", headers=self._cookie_hdr()).status_code, 200)
        r = self.client.post("/api/notes/sync", headers=self._cookie_hdr(),
                             json={"upsertNotebooks": [], "upsertNotes": [],
                                   "deleteNotebookIds": [], "deleteNoteIds": []})
        self.assertEqual(r.status_code, 403, "cookie 写操作缺 X-Jianji-CSRF 必须拒绝")
        r = self.client.post("/api/notes/sync", headers=dict(self._cookie_hdr(), **{"X-Jianji-CSRF": "1"}),
                             json={"upsertNotebooks": [], "upsertNotes": [],
                                   "deleteNotebookIds": [], "deleteNoteIds": []})
        self.assertEqual(r.status_code, 200, "带 CSRF 头放行")
        # 头鉴权通道不受 CSRF 约束（自定义头本身不可被跨站表单伪造）
        r = self.client.post("/api/notes/sync", headers=self.H,
                             json={"upsertNotebooks": [], "upsertNotes": [],
                                   "deleteNotebookIds": [], "deleteNoteIds": []})
        self.assertEqual(r.status_code, 200)

    def test_03_secure_flag_when_forwarded_https(self):
        c2 = TestClient(main.app)
        saved = main.CFG["trusted_proxy"]
        try:
            # 2026-11 安全专项自查 #8：本机来源不再默认可信——没登记的反代自带的 X-Forwarded-Proto
            # 不能决定 cookie 的 Secure 位
            main.CFG["trusted_proxy"] = ""
            r = c2.post("/api/auth/login", json={"name": "M1用户", "pass": "m1pass123"},
                        headers={"X-Forwarded-Proto": "https"})
            self.assertNotIn("Secure", r.headers.get("set-cookie", ""),
                             "未在 trusted_proxy 登记的本机来源：X-Forwarded-Proto 不可采信")
            main.CFG["trusted_proxy"] = "127.0.0.1"
            r = c2.post("/api/auth/login", json={"name": "M1用户", "pass": "m1pass123"},
                        headers={"X-Forwarded-Proto": "https"})
            self.assertIn("Secure", r.headers.get("set-cookie", ""), "已登记的 Caddy https 链路必须下发 Secure cookie")
        finally:
            main.CFG["trusted_proxy"] = saved

    def test_04_sliding_expiry_and_idle_death(self):
        H = {"X-Auth-Token": self.tok}  # 操作与断言都必须落在 M1用户 自己的会话上
        conn = main.get_db()
        try:
            # created 很老但 last_used 新 → 仍有效（滑动）
            conn.execute("UPDATE sessions SET created_at = ? WHERE token_hash = ?",
                         (main.now_ms() - main.SESSION_TTL_MS - 10_000, main._sha_secret(self.tok)))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.client.get("/api/me", headers=H).status_code, 200, "滑动续期：常用不掉线")
        conn = main.get_db()
        try:
            conn.execute("UPDATE sessions SET last_used_at = ? WHERE token_hash = ?",
                         (main.now_ms() - main.SESSION_TTL_MS - 10_000, main._sha_secret(self.tok)))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.client.get("/api/me", headers=H).status_code, 401, "闲置满 30 天必须死")

    def test_05_concurrent_session_cap(self):
        name = "M1并发用户"
        self.client.post("/api/auth/register", json={"name": name, "pass": "cap-pass-1"}, headers=self.H)
        for _ in range(main.SESSION_MAX_PER_USER + 3):
            self.client.post("/api/auth/login", json={"name": name, "pass": "cap-pass-1"})
        conn = main.get_db()
        try:
            uid = conn.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()["id"]
            n = conn.execute("SELECT COUNT(*) c FROM sessions WHERE user_id = ?", (uid,)).fetchone()["c"]
        finally:
            conn.close()
        self.assertEqual(n, main.SESSION_MAX_PER_USER, "并发会话按 LRU 封顶")

    def test_06_logout_clears_cookie(self):
        c2 = TestClient(main.app)
        r = c2.post("/api/auth/login", json={"name": "M1用户", "pass": "m1pass123"})
        ck = r.headers.get("set-cookie", "")
        tokv = ck.split(main.SESSION_COOKIE + "=", 1)[1].split(";", 1)[0]
        r2 = c2.post("/api/auth/logout", headers={"Cookie": main.SESSION_COOKIE + "=" + tokv,
                                                  "X-Jianji-CSRF": "1"})
        self.assertEqual(r2.status_code, 200)
        self.assertIn("Max-Age=0", r2.headers.get("set-cookie", ""))
        self.assertEqual(self.client.get("/api/me",
                         headers={"Cookie": main.SESSION_COOKIE + "=" + tokv}).status_code, 401)


    def test_07_change_pass_cookie_keeps_current_session(self):
        """批1 热修回归：改密 keep_token 必须认 cookie 会话（原只认 x-auth-token 头，
        浏览器用户改完密必被踢下线）；其余会话照旧吊销。"""
        uid = self.client.post("/api/auth/register", json={
            "name": "改密Cookie", "pass": "oldpass123"}, headers=self.H).json()["user"]["id"]
        ta = self.client.post("/api/auth/login", json={"name": "改密Cookie", "pass": "oldpass123"}).json()["token"]
        tb = self.client.post("/api/auth/login", json={"name": "改密Cookie", "pass": "oldpass123"}).json()["token"]
        ck_a = {"Cookie": main.SESSION_COOKIE + "=" + ta, "X-Jianji-CSRF": "1"}
        r = self.client.post("/api/auth/change-pass",
                             json={"oldPass": "oldpass123", "newPass": "newpass456"}, headers=ck_a)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.client.get("/api/me", headers=ck_a).status_code, 200,
                         "改密者当前 cookie 会话必须存活")
        ck_b = {"Cookie": main.SESSION_COOKIE + "=" + tb}
        self.assertEqual(self.client.get("/api/me", headers=ck_b).status_code, 401,
                         "其他会话应已被 cred_version 吊销")

    def test_08_api_body_limit(self):
        """批1 热修回归：/api 写请求 Content-Length 超限 → 413（P1 内存 DoS 收口）。"""
        old = main.BODY_LIMIT_BYTES
        main.BODY_LIMIT_BYTES = 200
        try:
            big = {"notebooks": [{"id": "x" * 300, "name": "n"}]}
            r = self.client.post("/api/notes/sync", json=big, headers=self.H)
            self.assertEqual(r.status_code, 413)
            r2 = self.client.post("/api/notes/sync", json={"notebooks": []}, headers=self.H)
            self.assertNotEqual(r2.status_code, 413, "限额内请求不得误伤")
        finally:
            main.BODY_LIMIT_BYTES = old


class TestM1b_UnionServer(unittest.TestCase):
    """第十三轮·M1b：静态与 API 合并进单进程（:8008）——挂载、缓存头、CSP、泄漏守卫"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)

    def test_01_root_serves_index_with_csp_and_no_cache(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r.headers.get("content-type", ""))
        self.assertIn("<!DOCTYPE", r.text[:200])
        csp = r.headers.get("content-security-policy", "")
        self.assertIn("default-src 'self'", csp, "HTML 文档必须带 CSP")
        self.assertIn("connect-src 'self'", csp, "M1b 同源后 connect-src 收紧为 'self'")
        self.assertIn("no-cache", r.headers.get("cache-control", ""))

    def test_02_static_asset_headers(self):
        r = self.client.get("/style.css")
        self.assertEqual(r.status_code, 200)
        self.assertIn("no-cache", r.headers.get("cache-control", ""))
        self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")

    def test_03_api_health_no_store_and_data_db_guard(self):
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertIn("no-store", r.headers.get("cache-control", ""))
        # P0 泄漏守卫随合并迁移：静态根只可能是 frontend/，data.db 必须 404
        for probe in ("/backend/data.db", "/data.db", "/../backend/data.db"):
            self.assertEqual(self.client.get(probe).status_code, 404, f"{probe} 不得可达")

    def test_04_cors_middleware_retired(self):
        # CORS 中间件已拆除：带跨站 Origin 的预检不再被应答放行（无 Access-Control-Allow-Origin）
        r = self.client.request("OPTIONS", "/api/notes", headers={"Origin": "http://evil.example",
                                                                  "Access-Control-Request-Method": "GET"})
        self.assertIsNone(r.headers.get("access-control-allow-origin"))


class TestM2_Lifecycle(unittest.TestCase):
    """第十三轮·M2：生命周期——禁用/角色/归属转移/审计/邀请/会话管理"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        cls.H = ADMIN_H  # 不再为周可补登录：会话 LRU 上限 10，额度留给依赖 ADMIN_H 的类

    def _mkuser(self, name, pw):
        r = self.client.post("/api/auth/register", json={"name": name, "pass": pw}, headers=self.H)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["user"]["id"]

    def _login(self, name, pw):
        d = self.client.post("/api/auth/login", json={"name": name, "pass": pw}).json()
        return {"X-Auth-Token": d["token"]}

    def test_01_disable_login_block_and_session_kill(self):
        uid = self._mkuser("M2停用甲", "m2pass-a1")
        H = self._login("M2停用甲", "m2pass-a1")
        self.assertEqual(self.client.get("/api/me", headers=H).status_code, 200)
        r = self.client.put(f"/api/users/{uid}/status", json={"status": "disabled"}, headers=self.H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["user"]["status"], "disabled")
        self.assertEqual(self.client.get("/api/me", headers=H).status_code, 401, "禁用即 cred bump 全端下线")
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "M2停用甲", "pass": "m2pass-a1"}).status_code, 403, "密码正确也拒入")
        r = self.client.put(f"/api/users/{uid}/status", json={"status": "active"}, headers=self.H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.post("/api/auth/login",
                         json={"name": "M2停用甲", "pass": "m2pass-a1"}).status_code, 200)

    def test_02_disable_guards(self):
        admin_id = self.client.get("/api/me", headers=self.H).json()["user"]["id"]
        self.assertEqual(self.client.put(f"/api/users/{admin_id}/status",
                         json={"status": "disabled"}, headers=self.H).status_code, 400, "不能停用自己")
        Hm = self._login("M2停用甲", "m2pass-a1")
        self.assertEqual(self.client.put(f"/api/users/{admin_id}/status",
                         json={"status": "disabled"}, headers=Hm).status_code, 403, "成员无权限管理")

    def test_03_role_change_and_last_admin_guard(self):
        uid = self._mkuser("M2升权乙", "m2pass-b1")
        r = self.client.put(f"/api/users/{uid}/role", json={"role": "admin"}, headers=self.H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["user"]["role"], "admin")
        self.assertEqual(self.client.put(f"/api/users/{uid}/role",
                         json={"role": "user"}, headers=self.H).status_code, 200, "两管理员时可降级")
        admin_id = self.client.get("/api/me", headers=self.H).json()["user"]["id"]
        self.assertEqual(self.client.put(f"/api/users/{admin_id}/role",
                         json={"role": "user"}, headers=self.H).status_code, 400, "不能改自己角色")
        self.assertEqual(self.client.put(f"/api/users/{uid}/role",
                         json={"role": "root"}, headers=self.H).status_code, 400, "非法角色值")
        # 2026-09-29 全量审计（前端契约回归）：admin.js 过去把 {role} 发到裸 PUT /api/users/{id}，
        # 该模型不认 role → Pydantic 静默丢弃，一条 UPDATE 都不执行却回 200，
        # 控制台 toast「已升权」而权限根本没变。现在这类误调用必须响亮失败。
        # （其它未知字段仍按 2026-09-20 的宽松策略忽略——见上方 securityAnswerHash 用例。）
        uid2 = self._mkuser("M2误调戊", "m2pass-e1")
        r2 = self.client.put(f"/api/users/{uid2}", json={"role": "admin"}, headers=self.H)
        self.assertEqual(r2.status_code, 400, "裸 PUT 传 role 必须 400，不能再静默回成功")
        self.assertIn("/role", r2.json().get("detail", ""), "错误信息要指到正确的端点")
        users = self.client.get("/api/users", headers=self.H).json()["users"]
        self.assertEqual(next(u["role"] for u in users if u["id"] == uid2), "user", "role 不应被改动")

    def test_04_delete_transfer(self):
        a = self._mkuser("M2迁出丙", "m2pass-c1")
        b = self._mkuser("M2接收丁", "m2pass-d1")
        Ha = self._login("M2迁出丙", "m2pass-c1")
        self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "nbm2", "name": "迁移本", "createdAt": 1}],
            "upsertNotes": [{"id": "nm2", "notebookId": "nbm2", "title": "迁移笔记", "content": "内容",
                             "tags": [], "titleEdited": True, "obsidianPath": "", "createdAt": 1, "updatedAt": 2}],
            "deleteNotebookIds": [], "deleteNoteIds": []}, headers=Ha)
        self.assertEqual(self.client.request("DELETE", f"/api/users/{a}?mode=transfer",
                         headers=self.H).status_code, 400, "transfer 必须带 transfer_to")
        r = self.client.request("DELETE", f"/api/users/{a}?mode=transfer&transfer_to={b}", headers=self.H)
        self.assertEqual(r.status_code, 200, r.text)
        Hb = self._login("M2接收丁", "m2pass-d1")
        titles = [n["title"] for n in self.client.get("/api/notes", headers=Hb).json()["notes"]]
        self.assertIn("迁移笔记", titles, "归属迁移后笔记在接收人名下")
        e = self._mkuser("M2清除戊", "m2pass-e1")
        self.assertEqual(self.client.request("DELETE", f"/api/users/{e}?mode=purge", headers=self.H).status_code, 200)
        self.assertEqual(self.client.request("DELETE", f"/api/users/{e}", headers=self.H).status_code, 404)

    def test_05_audit_trail_and_access(self):
        r = self.client.get("/api/audit?limit=100", headers=self.H)
        self.assertEqual(r.status_code, 200)
        actions = [it["action"] for it in r.json()["items"]]
        for want in ("user.create", "user.status", "user.role", "user.delete"):
            self.assertIn(want, actions, f"审计缺 {want}：{actions[:8]}")
        Hm = self._login("M2接收丁", "m2pass-d1")
        self.assertEqual(self.client.get("/api/audit", headers=Hm).status_code, 403, "成员不可读审计")

    def test_06_invitation_flow(self):
        r = self.client.post("/api/invitations", json={"name": "受邀者A", "days": 3}, headers=self.H)
        self.assertEqual(r.status_code, 200)
        tok = r.json()["token"]
        c2 = TestClient(main.app)
        r = c2.post("/api/auth/register", json={"name": "受邀者A", "pass": "invpass-1", "inviteToken": tok})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["user"]["role"], "user")
        self.assertEqual(c2.post("/api/auth/register",
                     json={"name": "受邀者B", "pass": "invpass-2", "inviteToken": tok}).status_code, 400, "一次性")
        r = self.client.post("/api/invitations", json={"name": "过期者"}, headers=self.H)
        iid, tok2 = r.json()["id"], r.json()["token"]
        conn = main.get_db()
        try:
            conn.execute("UPDATE invitations SET expires_at = ? WHERE id = ?", (main.now_ms() - 1000, iid))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(c2.post("/api/auth/register",
                     json={"name": "过期者", "pass": "invpass-3", "inviteToken": tok2}).status_code, 400)
        items = self.client.get("/api/invitations", headers=self.H).json()["items"]
        self.assertTrue(any(i["id"] == iid for i in items))
        self.assertEqual(self.client.delete(f"/api/invitations/{iid}", headers=self.H).status_code, 200)
        Hm = self._login("M2接收丁", "m2pass-d1")
        self.assertEqual(self.client.get("/api/invitations", headers=Hm).status_code, 403)

    def test_06b_tokenless_register_points_to_invite(self):
        # 本条自带前提、不靠运行顺序：先看库里有没有用户。
        conn = main.get_db()
        try:
            empty = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"] == 0
        finally:
            conn.close()
        admin_c, admin_h = self.client, self.H
        if empty:
            # 空库：第一个注册者就是管理员——新装服务器建第一个账号的唯一通道，必须永远走得通
            # （网页注册入口 2026-08-22 起 https 下一律隐藏，新装的用 https 打开就建不出第一个管理员、
            # 谁都登不进去；2026-12-24 修复并钉死）
            c0 = TestClient(main.app)
            r = c0.post("/api/auth/register", json={"name": "M2首管戊", "pass": "m2pass-d1"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["user"]["role"], "admin")
            admin_c = TestClient(main.app)
            d = admin_c.post("/api/auth/login", json={"name": "M2首管戊", "pass": "m2pass-d1"}).json()
            admin_h = {"X-Auth-Token": d["token"]}  # 测试客户端走令牌通道（同 _login）
        # 非空库、未登录、没带邀请链接：403 + 下一步指引。此前回的是 401「未登录或会话已失效」——
        # 想注册的人本来就没登录，看到那句只会更糊涂。网页注册入口 2026-12-24 起恒显示，
        # 已有用户的服务器上这条提示是他们的必经之路。
        c2 = TestClient(main.app)
        r = c2.post("/api/auth/register", json={"name": "M2无邀戊", "pass": "m2pass-e1"})
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["detail"], main.INVITE_ONLY_DETAIL)
        self.assertIn("邀请链接", r.json()["detail"])
        self.assertNotIn("未登录", r.json()["detail"])
        self.assertEqual(c2.get("/api/me").status_code, 401, "被拒的注册不得留下任何登录态")
        # 普通用户登录了也不能建号；带着失效的会话来才是 401（与「没登录」区分开）
        r = admin_c.post("/api/auth/register", json={"name": "M2普通己", "pass": "m2pass-g1"}, headers=admin_h)
        self.assertEqual(r.status_code, 200, r.text)
        c3 = TestClient(main.app)
        d3 = c3.post("/api/auth/login", json={"name": "M2普通己", "pass": "m2pass-g1"}).json()
        r = c3.post("/api/auth/register", json={"name": "M2普通人建的", "pass": "m2pass-h1"},
                    headers={"X-Auth-Token": d3["token"]})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["detail"], "仅管理员可注册新用户")
        r = TestClient(main.app).post("/api/auth/register", json={"name": "M2假会话", "pass": "m2pass-i1"},
                                      headers={"X-Auth-Token": "not-a-session"})
        self.assertEqual(r.status_code, 401)

    def test_07_sessions_mine_revoke(self):
        self._mkuser("M2会话己", "m2pass-f1")
        c2 = TestClient(main.app)
        d1 = c2.post("/api/auth/login", json={"name": "M2会话己", "pass": "m2pass-f1"}).json()
        d2 = c2.post("/api/auth/login", json={"name": "M2会话己", "pass": "m2pass-f1"}).json()
        H1 = {"X-Auth-Token": d1["token"]}
        items = c2.get("/api/sessions", headers=H1).json()["items"]
        self.assertGreaterEqual(len(items), 2)
        self.assertEqual(len([i for i in items if i.get("current")]), 1, "恰有一个 current")
        other = [i for i in items if not i.get("current")][0]
        self.assertEqual(c2.request("DELETE", "/api/sessions/" + other["sid"], headers=H1).status_code, 200)
        self.assertEqual(c2.get("/api/me", headers={"X-Auth-Token": d2["token"]}).status_code, 401)
        d3 = c2.post("/api/auth/login", json={"name": "M2会话己", "pass": "m2pass-f1"}).json()
        H3 = {"X-Auth-Token": d3["token"]}
        r = c2.post("/api/sessions/revoke-others", headers=H3)
        self.assertEqual(r.status_code, 200)
        self.assertGreaterEqual(r.json()["revoked"], 1)
        self.assertEqual(c2.get("/api/me", headers=H3).status_code, 200, "当前会话幸存")
        self.assertEqual(c2.get("/api/me", headers=H1).status_code, 401, "其余全灭")


    def test_08_pat_disabled_gate(self):
        """批1 热修回归（P1）：禁用用户后其 X-Access-Token 必须 403，重新启用自动恢复
        （禁用走 status 闸，与凭据指纹无关，所以启用即恢复；改密吊销见 test_08b）。"""
        uid = self.client.post("/api/auth/register", json={
            "name": "令牌禁用", "pass": "patpass123"}, headers=self.H).json()["user"]["id"]
        ut = self.client.post("/api/auth/login", json={"name": "令牌禁用", "pass": "patpass123"}).json()["token"]
        pat = self.client.post("/api/tokens", json={"name": "t"},
                               headers={"X-Auth-Token": ut}).json()["token"]
        AP = {"X-Access-Token": pat}
        self.assertEqual(self.client.get("/api/open/v1/notes", headers=AP).status_code, 200)
        self.assertEqual(self.client.put("/api/users/" + uid + "/status",
                                         json={"status": "disabled"}, headers=self.H).status_code, 200)
        r = self.client.get("/api/open/v1/notes", headers=AP)
        self.assertEqual(r.status_code, 403, "禁用用户的 PAT 必须即刻失效")
        self.client.put("/api/users/" + uid + "/status", json={"status": "active"}, headers=self.H)
        self.assertEqual(self.client.get("/api/open/v1/notes", headers=AP).status_code, 200,
                         "重新启用后 PAT 恢复")

    def test_08b_pat_dies_when_password_changes(self):
        """审计 B6 回归：改密/管理员重置必须连 PAT 一起吊销。旧行为只 bump 会话版本，
        攻击者偷到的 X-Access-Token 依旧能读写开放 API——正是「会话杀得掉、令牌杀不掉」的盲区。"""
        uid = self.client.post("/api/auth/register", json={
            "name": "令牌改密", "pass": "patpass123"}, headers=self.H).json()["user"]["id"]
        ut = self.client.post("/api/auth/login", json={"name": "令牌改密", "pass": "patpass123"}).json()["token"]
        pat = self.client.post("/api/tokens", json={"name": "t"},
                               headers={"X-Auth-Token": ut}).json()["token"]
        AP = {"X-Access-Token": pat}
        self.assertEqual(self.client.get("/api/open/v1/notes", headers=AP).status_code, 200)
        self.assertEqual(self.client.put("/api/users/" + uid, json={"password": "reset-pass-123"},
                                         headers=self.H).status_code, 200)
        r = self.client.get("/api/open/v1/notes", headers=AP)
        self.assertEqual(r.status_code, 403, "管理员重置密码后旧 PAT 必须失效")
        self.assertIn("重新生成", r.json()["detail"], "失败要指出去哪补救")
        # 本人重新登录并签发：新凭据下的新令牌照常可用（证明吊销不是一刀切封死通道）
        ut2 = self.client.post("/api/auth/login", json={"name": "令牌改密", "pass": "reset-pass-123"}).json()["token"]
        pat2 = self.client.post("/api/tokens", json={"name": "t2"}, headers={"X-Auth-Token": ut2}).json()["token"]
        self.assertEqual(self.client.get("/api/open/v1/notes",
                                         headers={"X-Access-Token": pat2}).status_code, 200)
        # 新令牌同样只绑当下这份凭据：本人自己改密也要把它换掉
        self.assertEqual(self.client.post("/api/auth/change-pass",
                                          json={"oldPass": "reset-pass-123", "newPass": "own-pass-1234"},
                                          headers={"X-Auth-Token": ut2}).status_code, 200)
        self.assertEqual(self.client.get("/api/open/v1/notes",
                                         headers={"X-Access-Token": pat2}).status_code, 403,
                         "本人改密同样吊销旧 PAT（改密正是为了踢掉握着令牌的人）")


class TestM3_Console(unittest.TestCase):
    """第十三轮·M3：控制台后端支撑——noteCount 真值 / 审计 target 过滤 / admin.html 静态下发"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        cls.H = ADMIN_H

    def test_01_users_note_count(self):
        uid = None
        r = self.client.post("/api/auth/register", json={"name": "M3计数甲", "pass": "m3pass-a1"}, headers=self.H)
        uid = r.json()["user"]["id"]
        H = {"X-Auth-Token": self.client.post("/api/auth/login", json={"name": "M3计数甲", "pass": "m3pass-a1"}).json()["token"]}
        self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "nbm3", "name": "计数本", "createdAt": 1}],
            "upsertNotes": [{"id": "nm3a", "notebookId": "nbm3", "title": "一", "content": "c", "tags": [],
                             "titleEdited": True, "obsidianPath": "", "createdAt": 1, "updatedAt": 2},
                            {"id": "nm3b", "notebookId": "nbm3", "title": "二", "content": "c", "tags": [],
                             "titleEdited": True, "obsidianPath": "", "createdAt": 1, "updatedAt": 2}],
            "deleteNotebookIds": [], "deleteNoteIds": []}, headers=H)
        users = self.client.get("/api/users", headers=self.H).json()["users"]
        row = next(u for u in users if u["id"] == uid)
        self.assertEqual(row["noteCount"], 2, "M3：他人笔记数必须是真值（旧前端恒 0 的假数据债）")

    def test_02_audit_target_filter(self):
        r = self.client.get("/api/audit?limit=200", headers=self.H)
        self.assertEqual(r.status_code, 200)
        items = r.json()["items"]
        self.assertTrue(items, "跑到现在审计应有记录")
        tid = items[0]["targetId"]
        r2 = self.client.get("/api/audit?target=" + str(tid), headers=self.H)
        self.assertEqual(r2.status_code, 200)
        self.assertTrue(all(x["targetId"] == tid for x in r2.json()["items"]), "target 过滤必须严格")

    def test_03_invitations_list_carries_token(self):
        r = self.client.post("/api/invitations", json={"name": "M3受邀", "days": 2}, headers=self.H)
        tok = r.json()["token"]
        items = self.client.get("/api/invitations", headers=self.H).json()["items"]
        self.assertTrue(any(i["token"] == tok and i["state"] == "active" for i in items),
                        "列表须带 token（控制台复制用）")

    def test_04_admin_page_served_with_csp(self):
        r = self.client.get("/admin.html")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r.headers.get("content-type", ""))
        self.assertIn("default-src 'self'", r.headers.get("content-security-policy", ""))
        self.assertIn("管理控制台", r.text)
        for asset in ("/admin.js", "/admin.css"):
            ra = self.client.get(asset)
            self.assertEqual(ra.status_code, 200, asset + " 应可下发")


class TestZ9_AuditFixes(unittest.TestCase):
    """2026-09-21 BUG 审计修复回归（见知识库 jianji-bug-audit-2026-09）。

    覆盖：purge 提交生效 / 分享过期改永久 / 到期清 links / _touch 版本通知 /
    导出 frontmatter 转义 / sync 坏条目容错 / webhook 回环拦截 / 改密吊销会话 /
    锁定窗口不可顺延 / wikilink 别名与跨行。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        cls.H = ADMIN_H
        r = cls.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "nbz9", "name": "审计夹", "createdAt": 1}],
            "upsertNotes": [], "deleteNotebookIds": [], "deleteNoteIds": []},
            headers=ADMIN_H)
        assert r.status_code == 200

    def _sync(self, upsertNotes=None, deleteNoteIds=None):
        r = self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [], "upsertNotes": upsertNotes or [],
            "deleteNotebookIds": [], "deleteNoteIds": deleteNoteIds or []},
            headers=self.H)
        self.assertEqual(r.status_code, 200)
        return r.json()

    def _note(self, id, content, title=None, ts=1000, tags=None):
        return {"id": id, "notebookId": "nbz9", "title": title or id,
                "content": content, "tags": tags or [], "titleEdited": bool(title),
                "createdAt": ts, "updatedAt": ts}

    def test_01_purge_stale_rows_commits(self):
        """审计 #2：purge_stale_rows 的 DELETE 必须自己 commit——调用线程 close 会回滚未提交事务。"""
        conn = main.get_db()
        try:
            now = main.now_ms()
            conn.execute("INSERT INTO shares (token, note_id, user_id, created_at, expires_at)"
                         " VALUES ('z9exp', 'ghost1', 'x', 1, 1)")
            conn.execute("INSERT INTO login_attempts (name, client_ip, ok, created_at)"
                         " VALUES ('z9purgeuser', '1.2.3.4', 0, ?)", (now - 8 * 24 * 3600 * 1000,))
            conn.commit()
            main.purge_stale_rows(conn)  # 函数内部已 commit
        finally:
            conn.close()
        conn = main.get_db()  # 重开连接验证：行真的没了 = commit 落了盘
        try:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) AS c FROM shares WHERE token = 'z9exp'").fetchone()["c"], 0)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) AS c FROM login_attempts WHERE name = 'z9purgeuser'").fetchone()["c"], 0)
        finally:
            conn.close()

    def test_02_share_reuse_resets_expiry(self):
        """审计 #3：已过期分享重开成「永久」必须真清 expires_at——谎报成功会让公开端永远 410。"""
        self._sync(upsertNotes=[self._note("z9s1", "分享内容甲", title="分享甲")])
        d = self.client.post("/api/notes/z9s1/share", json={"expiresInDays": 7}, headers=self.H).json()
        self.assertTrue(d.get("ok"))
        conn = main.get_db()
        try:
            conn.execute("UPDATE shares SET expires_at = 1 WHERE note_id = 'z9s1'")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.client.get("/api/public/notes/" + d["token"]).status_code, 410)
        d2 = self.client.post("/api/notes/z9s1/share", headers=self.H).json()  # 不带有效期 = 改回永久
        self.assertIsNone(d2.get("expiresAt"))
        self.assertEqual(d2["token"], d["token"])
        self.assertEqual(self.client.get("/api/public/notes/" + d2["token"]).status_code, 200)

    def test_03_expired_trash_purge_cleans_links(self):
        """审计 #4：回收站 30 天到期硬删必须连带清 links（与 _purge_one 对齐）。"""
        self._sync(upsertNotes=[
            self._note("z9a", "见 [[z9目标页]]", title="z9a标题"),
            self._note("z9b", "正文", title="z9目标页"),
        ])
        conn = main.get_db()
        try:
            self.assertGreater(conn.execute(
                "SELECT COUNT(*) AS c FROM links WHERE note_id = 'z9a'").fetchone()["c"], 0)
            past = main.now_ms() - main.TRASH_TTL_MS - 1000
            conn.execute("UPDATE notes SET deleted_at = ? WHERE id = 'z9a'", (past,))
            conn.commit()
            self.assertGreaterEqual(main.purge_expired_trash(conn), 1)
        finally:
            conn.close()
        conn = main.get_db()
        try:
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) AS c FROM links WHERE note_id = 'z9a' OR target_note_id = 'z9a'").fetchone()["c"], 0)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) AS c FROM notes WHERE id = 'z9a'").fetchone()["c"], 0)
        finally:
            conn.close()

    def test_04_trash_restore_and_purge_touch(self):
        """审计 #5：回收站恢复/彻底删除必须 _touch() 递增版本号，否则其他设备不同步。"""
        self._sync(upsertNotes=[self._note("z9t1", "内容", title="t1")])
        self._sync(deleteNoteIds=["z9t1"])
        v0 = main._data_version()
        self.assertEqual(self.client.post("/api/trash/z9t1/restore", headers=self.H).status_code, 200)
        self.assertGreater(main._data_version(), v0, "恢复后版本号必须递增")
        self._sync(deleteNoteIds=["z9t1"])
        v2 = main._data_version()
        self.assertEqual(self.client.delete("/api/trash/z9t1", headers=self.H).status_code, 200)
        self.assertGreater(main._data_version(), v2, "彻底删除后版本号必须递增")

    def test_05_export_frontmatter_escaped(self):
        """审计 #18：标题含「换行 + ---」时不得提前终止 frontmatter 注入字段。"""
        self._sync(upsertNotes=[self._note("z9e1", "内容", title="正常标题\n---\nhack: 1")])
        rr = self.client.get("/api/export/all", headers=self.H)
        self.assertEqual(rr.status_code, 200)
        import io as _io
        import zipfile as _zf
        with _zf.ZipFile(_io.BytesIO(rr.content)) as z:
            md = [n for n in z.namelist() if n.endswith(".md") and "z9e1" in z.read(n).decode("utf-8")]
            self.assertTrue(md)
            body = z.read(md[0]).decode("utf-8")
        lines = body.split("\n")
        self.assertEqual(lines[0], "---")
        self.assertTrue(lines[1].startswith('title: "正常标题'), lines[1][:60])
        self.assertIn("\nnote_id: z9e1\n", body)  # frontmatter 仍按原结构闭合，未被注入提前终止

    def test_06_sync_rejects_malformed_item(self):
        """审计 #19：坏条目不得打断整批。非字典条目走 rejected 回显；
        字典但字段类型畸形（updatedAt 非数字）被防御性转换为默认值后正常落库。"""
        d = self._sync(upsertNotes=[
            self._note("z9g1", "好内容", title="好笔记"),
            "完全不是字典的条目",
            {"id": "z9g2", "notebookId": "nbz9", "title": "畸形时间戳", "content": "y",
             "tags": ["t"], "createdAt": {"oops": 1}, "updatedAt": "not-a-number"},
        ])
        self.assertGreaterEqual(d["applied"]["notes"], 2)
        self.assertIn("?", d["applied"].get("rejected", []))
        d2 = self.client.get("/api/notes", headers=self.H).json()
        ids = {n["id"] for n in d2["notes"]}
        self.assertIn("z9g1", ids, "同批好条目必须落库")
        self.assertIn("z9g2", ids, "畸形字段被防御转换后也应落库")

    def test_07_webhook_loopback_rejected(self):
        """审计 #6：webhook 保存预检必须拦回环地址（SSRF 防线）。"""
        r = self.client.put("/api/webhook", json={"url": "http://127.0.0.1:9/hook"}, headers=self.H)
        self.assertEqual(r.status_code, 400)

    def test_08_change_pass_revokes_other_sessions(self):
        """审计 #20：改密后其他会话必须失效（当前会话保留，自己不被踢下线）。"""
        salt = secrets.token_hex(16)
        r = self.client.post("/api/auth/register", json={
            "name": "z9吊销用户", "pass": "oldpass1"},
            headers=ADMIN_H)
        self.assertEqual(r.status_code, 200)
        t1 = self.client.post("/api/auth/login", json={"name": "z9吊销用户", "pass": "oldpass1"}).json()["token"]
        t2 = self.client.post("/api/auth/login", json={"name": "z9吊销用户", "pass": "oldpass1"}).json()["token"]
        r = self.client.post("/api/auth/change-pass",
                             json={"oldPass": "oldpass1", "newPass": "newpass123"},
                             headers={"X-Auth-Token": t1})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get("/api/me", headers={"X-Auth-Token": t1}).status_code, 200)
        self.assertEqual(self.client.get("/api/me", headers={"X-Auth-Token": t2}).status_code, 401)

    def test_09_lock_anchor_not_extended(self):
        """审计 #21：锁定起点锚定最早失败——锁定期内续发失败不得顺延解锁时间。"""
        conn = main.get_db()
        try:
            now = main.now_ms()
            old = now - (main.LOCK_WINDOW_MS - 60_000)  # 最早失败：60 秒后自然解锁
            # 测试客户端是本机来源 → 走宽松阈值 LOCK_MAX_TRUSTED
            # B1：锁定改按 (用户名, 来源IP)——种入的失败必须与登录来源同 IP 才计入（测试客户端 peer=127.0.0.1）
            for _ in range(main.LOCK_MAX_TRUSTED + 1):
                conn.execute("INSERT INTO login_attempts (name, client_ip, ok, created_at)"
                             " VALUES ('z9锁用户', '127.0.0.1', 0, ?)", (old,))
            conn.commit()
        finally:
            conn.close()
        r = self.client.post("/api/auth/login", json={"name": "z9锁用户", "pass": "x1234567"})
        self.assertEqual(r.status_code, 429)
        ra1 = int(r.headers.get("retry-after", "0"))
        for _ in range(3):  # 锁定期内继续输错
            self.client.post("/api/auth/login", json={"name": "z9锁用户", "pass": "x1234567"})
        r2 = self.client.post("/api/auth/login", json={"name": "z9锁用户", "pass": "x1234567"})
        self.assertEqual(r2.status_code, 429)
        ra2 = int(r2.headers.get("retry-after", "0"))
        self.assertLessEqual(ra2, ra1, "续发失败不得把解锁时间往后推")
        conn = main.get_db()  # 清理：别影响其他用例的登录计数
        try:
            conn.execute("DELETE FROM login_attempts WHERE name = 'z9锁用户'")
            conn.commit()
        finally:
            conn.close()

    def test_10_wikilink_alias_and_multiline(self):
        """审计 Low：[[标题|别名]] 按标题建链；跨行内容不再产生带换行的垃圾链。"""
        self._sync(upsertNotes=[
            self._note("z9w1", "见 [[z9目标页|别名]] 与 [[z9跨\n行]]", title="z9w1"),
            self._note("z9w2", "正文", title="z9目标页"),
        ])
        conn = main.get_db()
        try:
            titles = [r["target_title"] for r in conn.execute(
                "SELECT target_title FROM links WHERE note_id = 'z9w1'").fetchall()]
            self.assertIn("z9目标页", titles)
            self.assertTrue(all("\n" not in t and "|" not in t for t in titles),
                            f"链接标题不得含别名/换行：{titles}")
        finally:
            conn.close()

    def test_11_wikilink_hash_title_boundary(self):
        """D02：含井号标题的双链口径与前端 wikiTitleBoundary 一致——
        完整标题优先、已知标题最长前缀次之（锚点用 ## 分隔，如 [[C##章节]]）、
        末尾 # 算标题不算锚点、未命中回落首个 #；目标后建时悬链接通、已解析升级。"""
        # 源笔记与目标同批、源在前：建链那一刻目标还不存在（时序最不利的真实场景）
        self._sync(upsertNotes=[
            self._note("z9h1", "见 [[C##章节]]、[[A#B]]、[[C##备份]]、[[陌生页#头]]、[[尾井号#]]",
                       title="z9h1"),
            self._note("z9h2", "Python 笔记", title="C#"),
            self._note("z9h3", "另一篇", title="A#B"),
            self._note("z9h5", "备份专题", title="C##备份"),
        ])
        conn = main.get_db()
        try:
            got = {r["target_title"]: r["target_note_id"] for r in conn.execute(
                "SELECT target_title, target_note_id FROM links WHERE note_id = 'z9h1'").fetchall()}
            self.assertEqual(got.get("C#"), "z9h2", "最长已知前缀：C#（而非按首个 # 截成悬链 C）")
            self.assertEqual(got.get("A#B"), "z9h3", "末尾 # 是标题的一部分，不是锚点")
            self.assertEqual(got.get("C##备份"), "z9h5", "完整标题优先于已知前缀 C#")
            self.assertIsNone(got.get("陌生页"), "未命中已知标题才回落首个 #（悬链）")
            self.assertIsNone(got.get("尾井号#"), "末尾 # 整串算标题")
        finally:
            conn.close()
        # 悬链动态兜底：之后创建「陌生页」，反链立即接通
        self._sync(upsertNotes=[self._note("z9h4", "后建", title="陌生页")])
        d = self.client.get("/api/notes/z9h4/backlinks", headers=self.H).json()
        self.assertEqual([i["id"] for i in d["items"]], ["z9h1"])
        d = self.client.get("/api/notes/z9h2/backlinks", headers=self.H).json()
        self.assertEqual([i["id"] for i in d["items"]], ["z9h1"])
        # 图谱口径同步接通（含 # 目标后建也补边）
        g = self.client.get("/api/graph", headers=self.H).json()
        self.assertIn(["z9h1", "z9h2"], g["edges"])
        self.assertIn(["z9h1", "z9h3"], g["edges"])
        self.assertIn(["z9h1", "z9h5"], g["edges"])


def _make_text_pdf(text: str) -> bytes:
    """构造一份带标准 Helvetica 文本层的最小 PDF（零外部依赖，跨 pypdfium2 / 其他阅读器均可读出）。"""
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET".encode("ascii")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode("ascii") + stream + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    return bytes(out)


class TestBatch2_UniversalImport(unittest.TestCase):
    """第十六轮：统一导入中心共享解析、无副作用预检、确认写入和重复处理。"""

    @classmethod
    def setUpClass(cls):
        import shutil
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.client.post("/api/auth/register", json={"name": "通用导入管理员", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "通用导入管理员", "pass": "pass1234"})
        admin_h = {"X-Auth-Token": admin.json()["token"]}
        cls.client.post("/api/auth/register", json={"name": "通用导入用户", "pass": "pass1234"}, headers=admin_h)
        login = cls.client.post("/api/auth/login", json={"name": "通用导入用户", "pass": "pass1234"}).json()
        tok = login["token"]
        cls.user_id = login["user"]["id"]
        cls.H = {"X-Auth-Token": tok, "Content-Type": "application/octet-stream"}
        cls._orig_attach = main.ATTACH_DIR
        main.ATTACH_DIR = Path(tempfile.mkdtemp(prefix="jianji-universal-import-"))
        cls._shutil = shutil

    @classmethod
    def tearDownClass(cls):
        conn = main.get_db()
        try:
            for table in ("note_revisions", "links", "shares", "note_vectors", "import_fingerprints",
                          "notes", "notebooks",
                          "attachments", "sessions", "weekly_reports", "ai_prefs", "ai_usage", "personal_tokens"):
                column = "user_id"
                conn.execute(f"DELETE FROM {table} WHERE {column}=?", (cls.user_id,))
            conn.execute("DELETE FROM users WHERE id=?", (cls.user_id,))
            conn.commit()
        finally:
            conn.close()
        cls._shutil.rmtree(main.ATTACH_DIR, ignore_errors=True)
        main.ATTACH_DIR = cls._orig_attach

    @staticmethod
    def _zip(files):
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, value in files.items():
                zf.writestr(name, value)
        return buf.getvalue()

    def test_import_failure_removes_all_written_attachments(self):
        from unittest.mock import patch
        before = set(main.ATTACH_DIR.rglob("*.png"))
        bundle = {
            "source": "test", "warnings": [],
            "notes": [{"title": "失败回滚", "content": "jianji-asset://a jianji-asset://b",
                       "notebook": "导入", "tags": []}],
            "attachments": [{"key": key, "data": b"attachment", "size": 10,
                             "filename": key + ".png", "ext": ".png"}
                            for key in ("a", "b")],
        }
        with patch.object(main, "_rebuild_links", side_effect=RuntimeError("inject rollback")):
            with self.assertRaisesRegex(RuntimeError, "inject rollback"):
                main._apply_import_bundle(bundle, {"id": self.user_id, "name": "导入用户"},
                                          "copy", "", "127.0.0.1")
        self.assertEqual(set(main.ATTACH_DIR.rglob("*.png")), before)

    def test_import_upload_uses_dedicated_temp_directory(self):
        old = main.IMPORT_TMP_DIR
        with tempfile.TemporaryDirectory() as directory:
            main.IMPORT_TMP_DIR = Path(directory) / "import"
            try:
                response = self.client.post("/api/import/preview?filename=bad.zip", data=b"invalid",
                                            headers=self.H)
                self.assertEqual(response.status_code, 400)
                self.assertTrue(main.IMPORT_TMP_DIR.is_dir())
                self.assertEqual(list(main.IMPORT_TMP_DIR.iterdir()), [])
            finally:
                main.IMPORT_TMP_DIR = old

    @classmethod
    def _docx(cls):
        document = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Word 标题</w:t></w:r></w:p>
          <w:p><w:r><w:t>Word 正文</w:t></w:r></w:p></w:body></w:document>"""
        return cls._zip({"[Content_Types].xml": "<Types/>", "word/document.xml": document})

    @staticmethod
    def _pdf():
        return _make_text_pdf("PDF import text")

    def test_01_parsers_cover_declared_formats(self):
        from importers import parse_import
        md = parse_import(b"---\ntitle: MD title\ntags: [one]\n---\nbody", "one.md")
        self.assertEqual(md["notes"][0]["tags"], ["one"])
        html = parse_import(b"<html><title>Web title</title><body><h1>Hello</h1><p>Body</p></body></html>", "one.html")
        self.assertIn("# Hello", html["notes"][0]["content"])
        docx = parse_import(self._docx(), "one.docx")
        self.assertIn("# Word", docx["notes"][0]["content"])
        pdf = parse_import(self._pdf(), "one.pdf")
        self.assertIn("PDF import text", pdf["notes"][0]["content"])
        enex = ("<?xml version='1.0'?><en-export><note><title>Evernote title</title>"
                "<content><![CDATA[<en-note><div>Evernote body</div></en-note>]]></content>"
                "<tag>tag-a</tag><created>20260101T010203Z</created></note></en-export>").encode()
        evernote = parse_import(enex, "book.enex")
        self.assertEqual(evernote["notes"][0]["tags"], ["tag-a"])

    def test_02_notion_obsidian_archives_and_assets(self):
        from importers import parse_import
        notion = self._zip({
            "Project aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.md": "# Notion\n\n![pic](assets/pic.png)",
            "assets/pic.png": b"\x89PNG\r\n\x1a\n" + b"x" * 20,
            "Database.csv": "Name,Status\nA,Done\n",
        })
        bundle = parse_import(notion, "notion.zip", "notion")
        self.assertEqual(len(bundle["notes"]), 2)
        self.assertEqual(bundle["notes"][0]["title"], "Project")
        self.assertIn("jianji-asset://assets/pic.png", bundle["notes"][0]["content"])
        obsidian = self._zip({"Area/Sub/note.md": "---\ntags: [vault]\n---\n![[image.png]]",
                              "Area/Sub/image.png": b"\x89PNG\r\n\x1a\n" + b"y" * 20})
        vault = parse_import(obsidian, "vault.zip", "obsidian")
        self.assertEqual(vault["notes"][0]["notebook"], "Area › Sub")
        self.assertIn("jianji-asset://Area/Sub/image.png", vault["notes"][0]["content"])
        legacy_path = "209901/" + "b" * 32 + ".png"
        jianji = self._zip({
            "笔记/工作/旧笔记.md": "---\ntitle: 旧笔记\nnotebook: 工作\n---\n![](/attachments/" + legacy_path + ")",
            "附件/" + legacy_path: b"\x89PNG\r\n\x1a\n" + b"z" * 20,
        })
        backup = parse_import(jianji, "jianji.zip", "jianji")
        self.assertEqual(len(backup["attachments"]), 1)
        self.assertIn("jianji-asset://附件/" + legacy_path, backup["notes"][0]["content"])

    def test_03_preview_is_read_only_then_apply_and_skip_duplicate(self):
        body = b"---\ntitle: Universal preview\ntags: [migration]\n---\nPreview body"
        before = len(self.client.get("/api/notes", headers=self.H).json()["notes"])
        p = self.client.post("/api/import/preview?filename=preview.md", data=body, headers=self.H)
        self.assertEqual(p.status_code, 200, p.text)
        self.assertEqual(p.json()["notes"], 1)
        self.assertEqual(len(self.client.get("/api/notes", headers=self.H).json()["notes"]), before,
                         "预检不得写入数据库")
        a = self.client.post("/api/import/apply?filename=preview.md&duplicate=skip", data=body, headers=self.H)
        self.assertEqual(a.status_code, 200, a.text)
        self.assertEqual(a.json()["notes"], 1)
        again = self.client.post("/api/import/apply?filename=preview.md&duplicate=skip", data=body, headers=self.H)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["notes"], 0)
        self.assertEqual(again.json()["duplicatesSkipped"], 1)

    def test_04_guard_bad_format_and_auth(self):
        self.assertEqual(self.client.post("/api/import/preview?filename=x.exe", data=b"x", headers=self.H).status_code, 400)
        self.assertEqual(self.client.post("/api/import/preview?filename=x.md", data=b"x").status_code, 401)

    def test_05_attachment_import_retry_is_idempotent(self):
        body = self._zip({
            "note.md": "# Attached duplicate\n\n![asset](asset.png)",
            "asset.png": b"\x89PNG\r\n\x1a\n" + b"x" * 20,
        })
        url = "/api/import/apply?filename=retry.zip&source=obsidian&duplicate=skip"
        first = self.client.post(url, data=body, headers=self.H)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual((first.json()["notes"], first.json()["attachments"]), (1, 1))
        retry = self.client.post(url, data=body, headers=self.H)
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual((retry.json()["notes"], retry.json()["attachments"]), (0, 0))
        self.assertEqual(retry.json()["duplicatesSkipped"], 1)

    def test_06_attachments_copied_outside_the_write_lock(self):
        """审计 B3 回归：附件复制必须在 BEGIN IMMEDIATE 之外。
        探针挂在复制循环里必定经过的 ATTACH_MIME.get 上，用另一条连接抢写锁：
        旧写法事务早已开启 → 抢锁 0.4s 后 database is locked（别人的保存同理排到超时 500）；
        新写法此刻还没开事务 → 抢得到。"""
        body = self._zip({
            "lock.md": "# Lock probe\n\n![a](big.png)",
            "big.png": b"\x89PNG\r\n\x1a\n" + b"z" * 4096,
        })
        seen = {"ran": False, "locked": None}
        real = main.ATTACH_MIME
        db_path = str(main.DB_PATH)

        class Probe(type(real)):
            def get(self, key, default=None):
                import sqlite3 as _s3  # 本测试文件里 sqlite3 只在个别函数内导入，这里自带
                if not seen["ran"]:
                    seen["ran"] = True
                    c2 = _s3.connect(db_path, timeout=0.4)
                    try:
                        c2.execute("BEGIN IMMEDIATE")
                        c2.rollback()
                        seen["locked"] = False
                    except _s3.OperationalError as exc:
                        seen["locked"] = "locked" in str(exc).lower()
                    finally:
                        c2.close()
                return dict.get(self, key, default)

        main.ATTACH_MIME = Probe(real)
        try:
            r = self.client.post("/api/import/apply?filename=lock.zip&source=obsidian&duplicate=skip",
                                 data=body, headers=self.H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["attachments"], 1, "带附件的导入应真落库一条附件")
            self.assertTrue(seen["ran"], "探针没跑到，用例是空转的")
            self.assertFalse(seen["locked"],
                             "复制附件期间不得持有写锁（B3：握着锁复制几十秒到几分钟，别人的保存会排到超时）")
        finally:
            main.ATTACH_MIME = real
            ids = [n["id"] for n in self.client.get("/api/notes", headers=self.H).json()["notes"]
                   if "Lock probe" in str(n.get("title") or "")]
            if ids:
                self.client.post("/api/notes/sync", json={"deleteNoteIds": ids}, headers=self.H)
            self.client.delete("/api/attachments/unreferenced", headers=self.H)

    def test_07_import_future_timestamp_is_clamped(self):
        """审计 R4 #3：导入 frontmatter 的时间可任意伪造，必须钳到当前时刻——
        否则一份未来时间的包会让该笔记后续所有真实编辑被 sync 判 stale（静默拒写）。"""
        body = "---\ntitle: 未来时间导入\ncreated: 99999999999999\nupdated: 99999999999999\n---\n未来正文".encode("utf-8")
        p = self.client.post("/api/import/preview?filename=future.md", data=body, headers=self.H)
        self.assertEqual(p.status_code, 200, p.text)
        a = self.client.post("/api/import/apply?filename=future.md&duplicate=skip", data=body, headers=self.H)
        self.assertEqual(a.status_code, 200, a.text)
        self.assertEqual(a.json()["notes"], 1)
        conn = main.get_db()
        try:
            row = conn.execute("SELECT created_at, updated_at FROM notes WHERE title = '未来时间导入'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(row)
        now = main.now_ms()
        self.assertLessEqual(row["created_at"], now + 2000, "created_at 不得来自未来的 frontmatter")
        self.assertLessEqual(row["updated_at"], now + 2000, "updated_at 不得来自未来的 frontmatter")
        # 清理：本类的 tearDownClass 按用户清库，这里只把笔记移入回收站避免影响后续用例计数
        nid = conn_id = None
        conn = main.get_db()
        try:
            r = conn.execute("SELECT id FROM notes WHERE title = '未来时间导入'").fetchone()
            nid = r["id"] if r else None
        finally:
            conn.close()
        if nid:
            self.client.post("/api/notes/sync", json={"deleteNoteIds": [nid]}, headers=self.H)


class TestBatch4_AIIsolation(unittest.TestCase):
    """批4：AI 上游调用隔离——专用并发闸（429 背压、忙不耗额度、召回降级）+ 流式桥（槽位归还）。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        tok = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"}).json()["token"]
        cls.H = {"X-Auth-Token": tok}

    def setUp(self):
        import tempfile as _tf
        # 先等全局后台助手/嵌入任务结束，再归一化共享 AI 并发槽；否则 worker 可能仍持有槽位。
        main._BG_QUEUE.join()
        self._old_cfg = dict(main.AI_CFG)
        self._old_path = main.CONFIG_PATH
        main.CONFIG_PATH = Path(_tf.gettempdir()) / "jianji-test-b4.yaml"
        main.AI_CFG.clear()
        main.AI_CFG.update({"api_key": "sk-b4", "model": "m", "reasoner_model": "m",
                            "base_url": "https://ai.example", "chat_path": "/v1/chat/completions",
                            "temperature": 0.2, "max_tokens": 100})
        # 归一化并发闸计数：先抽干再放回满额（防其他用例泄漏干扰本组断言）
        while main._AI_SEM.acquire(blocking=False):
            pass
        for _ in range(main.AI_MAX_CONCURRENT):
            main._AI_SEM.release()

    def tearDown(self):
        main.AI_CFG.clear()
        main.AI_CFG.update(self._old_cfg)
        main.CONFIG_PATH = self._old_path

    def _saturate(self):
        for _ in range(main.AI_MAX_CONCURRENT):
            self.assertTrue(main._AI_SEM.acquire(blocking=False))

    def _drain(self):
        for _ in range(main.AI_MAX_CONCURRENT):
            main._AI_SEM.release()

    def _sync_note(self, nid, title, content):
        self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "b4nb", "name": "批4", "createdAt": 1, "updatedAt": 1}],
            "upsertNotes": [{"id": nid, "notebookId": "b4nb", "title": title, "content": content,
                             "tags": [], "createdAt": 1, "updatedAt": 1}],
        }, headers=self.H)

    def test_01_chat_429_when_saturated_no_quota(self):
        uid = self.client.get("/api/me", headers=self.H).json()["user"]["id"]
        self._saturate()
        try:
            r = self.client.post("/api/ai/chat", json={"question": "忙不忙"}, headers=self.H)
            self.assertEqual(r.status_code, 429)
        finally:
            self._drain()
        conn = main.get_db()
        try:
            row = conn.execute("SELECT count FROM ai_usage WHERE user_id=? AND day=?",
                               (uid, datetime.date.today().isoformat())).fetchone()
            self.assertTrue(row is None or row["count"] == 0, "「忙」429 不应消耗当日额度")
        finally:
            conn.close()

    def test_02_assist_429_when_saturated(self):
        self._sync_note("b4n1", "B4笔记", "正文")
        main._BG_QUEUE.join()
        self._saturate()
        try:
            r = self.client.post("/api/ai/assist", json={"noteId": "b4n1"}, headers=self.H)
            self.assertEqual(r.status_code, 429)
        finally:
            self._drain()

    def test_02b_transcribe_429_when_saturated_no_quota(self):
        main.AI_CFG.update({"audio_api_key": "sk-a", "audio_model": "m",
                            "audio_base_url": "https://audio.example"})
        uid = self.client.get("/api/me", headers=self.H).json()["user"]["id"]
        conn = main.get_db()
        try:
            before = conn.execute("SELECT count FROM ai_usage WHERE user_id=? AND day=?",
                                  (uid, datetime.date.today().isoformat())).fetchone()
            before_count = before["count"] if before else 0
        finally:
            conn.close()
        self._saturate()
        try:
            r = self.client.post("/api/ai/transcribe", data=b"valid audio",
                                 headers={**self.H, "Content-Type": "audio/webm"})
            self.assertEqual(r.status_code, 429)
        finally:
            self._drain()
        conn = main.get_db()
        try:
            after = conn.execute("SELECT count FROM ai_usage WHERE user_id=? AND day=?",
                                 (uid, datetime.date.today().isoformat())).fetchone()
            self.assertEqual(after["count"] if after else 0, before_count)
        finally:
            conn.close()

    def test_03_semantic_recall_degrades_when_saturated(self):
        main.AI_CFG.update({"embedding_api_key": "sk-e", "embedding_model": "emb",
                            "embedding_base_url": "https://emb.example"})
        called = {"n": 0}

        def fake_embed(cfg, texts):
            called["n"] += 1
            return [[1.0, 0.0] for _ in texts]

        orig = main._embed_upstream
        main._embed_upstream = fake_embed
        try:
            self._saturate()
            r = self.client.get("/api/search", params={"q": "随便搜点啥"}, headers=self.H)
            self.assertEqual(r.status_code, 200, "闸满时搜索应降级为纯 FTS，而不是报错")
            self.assertEqual(called["n"], 0, "闸满时不应触碰 embedding 上游")
        finally:
            self._drain()
            main._embed_upstream = orig

    def test_04_chat_streams_via_bridge_and_releases_slot(self):
        self._sync_note("b4n2", "桥接专用词斑马量子", "斑马量子的内容")

        class _FakeResp:
            def __init__(self, lines):
                self._lines = lines

            def __iter__(self):
                return iter(self._lines)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_upstream(cfg, payload):
            return _FakeResp([
                b"data: " + json.dumps({"choices": [{"delta": {"content": "你好"}}]}).encode() + b"\n\n",
                b"data: [DONE]\n\n",
            ])

        orig = main._ai_stream_upstream
        main._ai_stream_upstream = fake_upstream
        try:
            r = self.client.post("/api/ai/chat", json={"question": "斑马量子"},
                                 headers=self.H, hold_open=True)
            self.assertEqual(r.status_code, 200)
            self.assertIn('"type": "sources"', r.text)
            self.assertIn("你好", r.text)
            self.assertIn('"type": "done"', r.text)
        finally:
            main._ai_stream_upstream = orig
        for _ in range(main.AI_MAX_CONCURRENT):
            self.assertTrue(main._AI_SEM.acquire(blocking=False), "流结束后槽位必须全部归还")
        for _ in range(main.AI_MAX_CONCURRENT):
            main._AI_SEM.release()  # 验证归位后放回，别把闸抽干给后面的测试类

    def test_05_client_disconnect_refunds_quota_and_keeps_partial(self):
        """审计 B13 回归：客户端中途断开走的是 GeneratorExit（继承 BaseException），
        流式生成器里的 `except Exception` 接不到 → 当日额度照扣、用户已经看到的半截
        回答整条丢弃，会话里只剩一条无人应答的提问。"""
        uid = self.client.get("/api/me", headers=self.H).json()["user"]["id"]
        conv = "b13conv"

        class _FakeResp:
            def __init__(self, lines):
                self._lines = lines

            def __iter__(self):
                return iter(self._lines)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        orig = main._ai_stream_upstream
        main._ai_stream_upstream = lambda cfg, payload: _FakeResp([
            b"data: " + json.dumps({"choices": [{"delta": {"content": "半截答案"}}]}).encode() + b"\n\n",
            b"data: " + json.dumps({"choices": [{"delta": {"content": "没送出的后半"}}]}).encode() + b"\n\n",
            b"data: [DONE]\n\n",
        ])
        try:
            conn = main.get_db()
            try:
                conn.execute("INSERT INTO conversations (id, user_id, title, created_at, updated_at)"
                             " VALUES (?,?,?,?,?)", (conv, uid, "B13", main.now_ms(), main.now_ms()))
                conn.execute("INSERT INTO messages (conversation_id, user_id, role, content, sources, created_at)"
                             " VALUES (?,?,?,?,?,?)", (conv, uid, "user", "问个问题", "[]", main.now_ms()))
                conn.commit()
                main._ai_count_usage(conn, uid)  # 模拟 ai_chat 已扣的那一次
                used = main._ai_quota_used(conn, uid)
            finally:
                conn.close()

            gen = main._ai_sse_events(dict(main.AI_CFG), {}, [], conv, uid)
            self.assertIn('"type": "sources"', next(gen))
            self.assertIn("半截答案", next(gen))
            gen.close()  # 客户端断开

            conn = main.get_db()
            try:
                self.assertEqual(main._ai_quota_used(conn, uid), used - 1,
                                 "断开也必须退还本次额度，且只能退一次（used 前后应回到扣减前）")
                rows = [r["content"] for r in conn.execute(
                    "SELECT content FROM messages WHERE conversation_id = ? AND role = 'assistant'", (conv,)).fetchall()]
            finally:
                conn.close()
            self.assertIn("半截答案", rows, "已经送达的半截回答必须留在会话里，不能整条丢弃")
        finally:
            main._ai_stream_upstream = orig
            conn = main.get_db()
            try:
                conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conv,))
                conn.execute("DELETE FROM conversations WHERE id = ?", (conv,))
                conn.commit()
            finally:
                conn.close()


class TestBatch2_Share(unittest.TestCase):
    """批2-B：分享访问密码 + 浏览量计数 + (token,IP) 失败限流。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        tok = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"}).json()["token"]
        cls.H = {"X-Auth-Token": tok}
        cls.client.post("/api/auth/register", json={"name": "批2分享用户", "pass": "shr0pass123"}, headers=cls.H)
        itok = cls.client.post("/api/auth/login", json={"name": "批2分享用户", "pass": "shr0pass123"}).json()["token"]
        cls.IH = {"X-Auth-Token": itok}

    def setUp(self):
        main._SHARE_FAIL.clear()

    def _note(self, nid):
        self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "shnb", "name": "分享册", "createdAt": 1, "updatedAt": 1}],
            "upsertNotes": [{"id": nid, "notebookId": "shnb", "title": "可分享内容",
                             "content": "正文 abc", "tags": [], "createdAt": 1, "updatedAt": 1}],
        }, headers=self.IH)
        return nid

    def test_01_views_counter(self):
        nid = self._note("shn1")
        token = self.client.post("/api/notes/" + nid + "/share", headers=self.IH).json()["token"]
        self.assertEqual(self.client.get("/api/public/notes/" + token).json()["views"], 1)
        self.assertEqual(self.client.get("/api/public/notes/" + token).json()["views"], 2)
        self.assertEqual(self.client.get("/api/notes/" + nid + "/share", headers=self.IH).json()["views"], 2)
        main._share_views_flush()
        conn = main.get_db()
        try:
            self.assertEqual(conn.execute("SELECT views FROM shares WHERE token=?", (token,)).fetchone()[0], 2)
        finally:
            conn.close()

    def test_02_password_flow(self):
        nid = self._note("shn2")
        token = self.client.post("/api/notes/" + nid + "/share",
                                 json={"password": "secret123"}, headers=self.IH).json()["token"]
        a = self.client.get("/api/public/notes/" + token)
        self.assertEqual(a.status_code, 401)
        self.assertTrue(a.json()["needPassword"])
        self.assertEqual(self.client.get("/api/public/notes/" + token,
                                         headers={"X-Share-Pass": "wrong"}).status_code, 401)
        c = self.client.get("/api/public/notes/" + token, headers={"X-Share-Pass": "secret123"})
        self.assertEqual(c.status_code, 200)
        self.assertEqual(c.json()["content"], "正文 abc")
        self.assertEqual(c.json()["views"], 1, "被 401 拦下的访问不应计 views")

    def test_03_password_short_and_clear(self):
        nid = self._note("shn3")
        self.assertEqual(self.client.post("/api/notes/" + nid + "/share",
                                          json={"password": "ab"}, headers=self.IH).status_code, 400)
        # 2026-11-25：最短位数 4 → 6（边界：5 位拒绝、6 位放行）
        self.assertEqual(self.client.post("/api/notes/" + nid + "/share",
                                          json={"password": "12345"}, headers=self.IH).status_code, 400,
                         "5 位密码必须被拒")
        self.assertIn("至少 6 位", self.client.post("/api/notes/" + nid + "/share",
                                                  json={"password": "12345"}, headers=self.IH).json()["detail"])
        r = self.client.post("/api/notes/" + nid + "/share", json={"password": "123456"},
                             headers=self.IH)
        self.assertEqual(r.status_code, 200, "6 位密码必须放行")
        r = r.json()
        token = r["token"]
        cleared = self.client.post("/api/notes/" + nid + "/share", json={"password": ""},
                                   headers=self.IH).json()
        self.assertFalse(cleared["hasPassword"])
        self.assertEqual(self.client.get("/api/public/notes/" + token).status_code, 200)

    def test_04_fail_throttle(self):
        nid = self._note("shn4")
        token = self.client.post("/api/notes/" + nid + "/share",
                                 json={"password": "abcd1234"}, headers=self.IH).json()["token"]
        for _ in range(main._SHARE_FAIL_MAX):
            self.client.get("/api/public/notes/" + token, headers={"X-Share-Pass": "nope"})
        blocked = self.client.get("/api/public/notes/" + token, headers={"X-Share-Pass": "abcd1234"})
        self.assertEqual(blocked.status_code, 429, "失败达上限后即使密码正确也应限流")
        main._SHARE_FAIL.clear()
        self.assertEqual(self.client.get("/api/public/notes/" + token,
                                         headers={"X-Share-Pass": "abcd1234"}).status_code, 200)


class TestRound22Hardening(unittest.TestCase):
    """Round 22：分享安全头、批量闸、一次性密钥、图谱查询与后台退额。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"}).json()["token"]
        cls.client.post("/api/auth/register", json={"name": "R22用户", "pass": "round22pass"},
                        headers={"X-Auth-Token": admin})
        cls.token = cls.client.post("/api/auth/login",
                                    json={"name": "R22用户", "pass": "round22pass"}).json()["token"]
        cls.H = {"X-Auth-Token": cls.token}
        cls.uid = cls.client.get("/api/me", headers=cls.H).json()["user"]["id"]

    def _sync_note(self, nid="r22note", content="正文"):
        return self.client.post("/api/notes/sync", headers=self.H, json={
            "upsertNotebooks": [{"id": "r22nb", "name": "R22", "createdAt": 1}],
            "upsertNotes": [{"id": nid, "notebookId": "r22nb", "title": nid,
                             "content": content, "tags": [], "createdAt": 1,
                             "updatedAt": main.now_ms()}],
        })

    def test_01_share_robots_header_and_constant_time_compare(self):
        self.assertEqual(self.client.get("/share.html").headers.get("x-robots-tag"),
                         "noindex, nofollow, noarchive")
        nid = "r22share"
        self._sync_note(nid)
        token = self.client.post("/api/notes/" + nid + "/share",
                                 headers=self.H, json={"password": "round22secret"}).json()["token"]
        called = []
        original = main.secrets.compare_digest
        main.secrets.compare_digest = lambda a, b: (called.append((a, b)) or original(a, b))
        try:
            r = self.client.get("/api/public/notes/" + token,
                                headers={"X-Share-Pass": "round22secret"})
        finally:
            main.secrets.compare_digest = original
        self.assertEqual(r.status_code, 200)
        self.assertTrue(called, "分享密码必须走常量时间比较")
        self.assertEqual(r.headers.get("x-robots-tag"), "noindex, nofollow, noarchive")

    def test_02_sync_total_batch_limit(self):
        r = self.client.post("/api/notes/sync", headers=self.H, json={
            "deleteNoteIds": ["n" + str(i) for i in range(251)],
            "deleteNotebookIds": ["b" + str(i) for i in range(250)],
        })
        self.assertEqual(r.status_code, 413)
        self.assertIn(str(main.SYNC_MAX_BATCH_ITEMS), r.json()["detail"])

    def test_03_webhook_secret_is_returned_once(self):
        conn = main.get_db()
        try:
            conn.execute("DELETE FROM webhooks WHERE user_id = ?", (self.uid,))
            conn.commit()
        finally:
            conn.close()
        first = self.client.put("/api/webhook", headers=self.H,
                                json={"url": "https://example.com/r22"}).json()
        self.assertTrue(first["secretShownOnce"])
        self.assertTrue(first["secret"])
        second = self.client.put("/api/webhook", headers=self.H,
                                 json={"url": "https://example.com/r22-next"}).json()
        self.assertFalse(second["secretShownOnce"])
        self.assertIsNone(second["secret"])
        current = self.client.get("/api/webhook", headers=self.H).json()
        self.assertTrue(current["hasSecret"])
        self.assertNotIn("secret", current)

    def test_04_graph_uses_one_query(self):
        self._sync_note("r22ga", "链接 [[r22gb]]")
        self._sync_note("r22gb", "目标")
        # 再保存源笔记，让目标标题已存在时重建解析链接。
        self._sync_note("r22ga", "链接 [[r22gb]]")
        real = main.get_db()
        calls = []

        class Proxy:
            def execute(self, sql, args=()):
                calls.append(sql)
                return real.execute(sql, args)

            def close(self):
                pass

        original = main.get_db
        main.get_db = lambda: Proxy()
        try:
            data = main.graph({"id": self.uid})
        finally:
            main.get_db = original
            real.close()
        self.assertTrue(data["edges"])
        self.assertEqual(len(calls), 1, "图谱端点不得按节点追加标题查询")

    def test_05_auto_assist_failure_refunds_quota(self):
        self._sync_note("r22assist", "字" * 140)
        main._BG_QUEUE.join()
        conn = main.get_db()
        try:
            conn.execute("INSERT INTO ai_prefs(user_id,auto_summary,auto_tag_mode) VALUES(?,?,?)"
                         " ON CONFLICT(user_id) DO UPDATE SET auto_summary=1,auto_tag_mode='suggest'",
                         (self.uid, 1, "suggest"))
            conn.commit()
            before = main._ai_quota_used(conn, self.uid)
        finally:
            conn.close()
        old_key = main.AI_CFG.get("api_key")
        original = main._ai_call_assist_model
        main.AI_CFG["api_key"] = "r22-test-key"
        main._ai_call_assist_model = lambda *args: (_ for _ in ()).throw(RuntimeError("upstream failed"))
        try:
            main._auto_assist_async(self.uid, "r22assist")
        finally:
            main._ai_call_assist_model = original
            main.AI_CFG["api_key"] = old_key
        conn = main.get_db()
        try:
            self.assertEqual(main._ai_quota_used(conn, self.uid), before)
        finally:
            conn.close()


class TestInstallerListenConfig(unittest.TestCase):
    """安装器只修改监听范围，不得覆盖用户的其余 config.yaml。"""

    def setUp(self):
        self._old_config_path = main.CONFIG_PATH
        self._tmpdir = tempfile.TemporaryDirectory()
        main.CONFIG_PATH = Path(self._tmpdir.name) / "config.yaml"

    def tearDown(self):
        main.CONFIG_PATH = self._old_config_path
        self._tmpdir.cleanup()

    def test_set_listen_host_preserves_other_settings_and_comment(self):
        main.CONFIG_PATH.write_text(
            "# 用户配置\nhost: 0.0.0.0 # 监听范围\nport: 9000\nai:\n  model: demo\n",
            encoding="utf-8",
        )
        main._set_listen_host("127.0.0.1")
        text = main.CONFIG_PATH.read_text(encoding="utf-8")
        self.assertIn("host: 127.0.0.1 # 监听范围", text)
        self.assertIn("port: 9000", text)
        self.assertIn("ai:\n  model: demo", text)
        self.assertEqual(text.count("host:"), 1)

    def test_set_listen_host_creates_config_and_rejects_unknown_value(self):
        main._set_listen_host("0.0.0.0")
        self.assertEqual(main.CONFIG_PATH.read_text(encoding="utf-8"), "host: 0.0.0.0\n")
        with self.assertRaises(ValueError):
            main._set_listen_host("*")
        self.assertEqual(main.CONFIG_PATH.read_text(encoding="utf-8"), "host: 0.0.0.0\n")


class TestImportResourceControls(unittest.TestCase):
    def test_zip_path_keeps_binary_attachment_out_of_memory(self):
        from importers import parse_import_path, preview_bundle
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "vault.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("note.md", "# Note\n\n![picture](picture.png)")
                bundle.writestr("picture.png", b"\x89PNG\r\n\x1a\n" + b"x" * 1024)
            parsed = parse_import_path(archive, archive.name, "obsidian")
            self.assertEqual(len(parsed["attachments"]), 1)
            asset = parsed["attachments"][0]
            self.assertNotIn("data", asset)
            self.assertEqual(asset["archive_path"], str(archive))
            self.assertEqual(preview_bundle(parsed)["attachmentBytes"], 1032)

    def test_legacy_zip_endpoint_is_gone(self):
        routes = {getattr(route, "path", "") for route in main.app.routes}
        self.assertNotIn("/api/import/zip", routes)


class TestRound23Concurrency(unittest.TestCase):
    """Round 23（2026-09-28 审计）：并发首注册唯一 admin、邀请令牌不可双花、link_previews 过期清理。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        cls.admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"}).json()["token"]
        cls.H = {"X-Auth-Token": cls.admin}

    @staticmethod
    def _register_concurrent(payloads):
        """barrier 同步后各起一个 TestClient 并发注册，返回 {名称: 状态码}。"""
        import threading as _th
        barrier = _th.Barrier(len(payloads))
        results = {}

        def _run(name, body):
            client = TestClient(main.app)
            barrier.wait(timeout=5)
            r = client.post("/api/auth/register", json=body)
            results[name] = r.status_code

        threads = [_th.Thread(target=_run, args=(n, b)) for n, b in payloads]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        return results

    def test_01_register_race_yields_single_admin(self):
        """空库上两个不同名并发注册：有且只有一个 admin（BEGIN IMMEDIATE 串行化）。"""
        fresh = Path(tempfile.gettempdir()) / "jianji-test-race.db"
        old_path, old_setup = main.DB_PATH, main._SETUP_CODE_FILE
        main.DB_PATH = str(fresh)
        # 首个 admin 成功后 register 会 unlink setup.code——指向临时路径，绝不碰真实部署口令
        main._SETUP_CODE_FILE = Path(tempfile.gettempdir()) / "jianji-test-race-nosetup"
        try:
            main.init_db()
            results = self._register_concurrent([
                ("竞态甲", {"name": "竞态甲", "pass": "racepass-1"}),
                ("竞态乙", {"name": "竞态乙", "pass": "racepass-1"}),
            ])
            # 串行化后：先拿到锁者成为首注册（200 admin），后者读到非空库且无凭据 → 拒绝。
            # 修复前两者都会 200 且均为 admin。
            # 拒绝码 2026-12-24 由 401「未登录」改为 403「只接受邀请注册」（说清下一步，
            # 见 TestM2_Lifecycle.test_06b）：被拒的本质是「这台已有管理员、自助注册关着」，不是要对方去登录。
            self.assertEqual(sorted(results.values()), [200, 403],
                             f"应一成一败（败者以 403 拒绝）: {results}")
            conn = main.get_db()
            try:
                total = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
                admins = conn.execute("SELECT COUNT(*) AS c FROM users WHERE role='admin'").fetchone()["c"]
            finally:
                conn.close()
            self.assertEqual(total, 1, "被拒的请求不得留下半注册状态")
            self.assertEqual(admins, 1, "并发首注册只允许产生一个 admin")
        finally:
            main.DB_PATH, main._SETUP_CODE_FILE = old_path, old_setup
            for suffix in ("", "-wal", "-shm"):
                p = Path(str(fresh) + suffix)
                if p.exists():
                    p.unlink()

    def test_02_invite_token_cannot_double_spend(self):
        """同一邀请令牌并发注册：恰好一成一败（串行临界区 + 条件占位双保险）。"""
        tok = self.client.post("/api/invitations", json={"name": "双花目标", "days": 1},
                               headers=self.H).json()["token"]
        results = self._register_concurrent([
            ("双花甲", {"name": "双花甲", "pass": "invitepass-1", "inviteToken": tok}),
            ("双花乙", {"name": "双花乙", "pass": "invitepass-1", "inviteToken": tok}),
        ])
        self.assertEqual(sorted(results.values()), [200, 400], f"恰好一成一败: {results}")
        conn = main.get_db()
        try:
            used = conn.execute("SELECT used_at FROM invitations WHERE token = ?", (tok,)).fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(used["used_at"], "令牌必须被占位")

    def test_03_purge_cleans_expired_link_previews(self):
        """purge_stale_rows 清 7 天前的链接预览缓存（含 NULL 行），新缓存保留。"""
        conn = main.get_db()
        try:
            now = main.now_ms()
            day = 24 * 3600 * 1000
            for url, ts in (("https://lp-old.example/a", now - 8 * day),
                            ("https://lp-fresh.example/b", now - 1000),
                            ("https://lp-null.example/c", None)):
                conn.execute("INSERT OR REPLACE INTO link_previews (url,title,description,image,fetched_at)"
                             " VALUES (?, 't', '', '', ?)", (url, ts))
            main.purge_stale_rows(conn)  # 内部自带 commit
            rows = {r["url"] for r in conn.execute("SELECT url FROM link_previews").fetchall()}
        finally:
            conn.close()
        self.assertNotIn("https://lp-old.example/a", rows, "超 7 天缓存应被清理")
        self.assertNotIn("https://lp-null.example/c", rows, "NULL fetched_at 行不应永存")
        self.assertIn("https://lp-fresh.example/b", rows, "未过期缓存应保留")

    def test_05_note_upsert_sql_rejects_stale_write(self):
        """审计 B2 回归：陈旧判定必须下推到 SQL 里由 SQLite 在写锁内裁决。
        sync 整段不是 BEGIN IMMEDIATE，WAL 下并发双方的读快照都早于对方提交，
        旧代码因此双双通过 Python 检查 → 后提交者静默覆盖先提交者，两边都回 applied。"""
        me = self.client.get("/api/me", headers=self.H).json()["user"]["id"]
        r = self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "r23nb", "name": "并发批", "createdAt": 1, "updatedAt": 1}],
            "upsertNotes": [{"id": "r23b2", "notebookId": "r23nb", "title": "T", "content": "较新内容",
                             "tags": [], "titleEdited": True, "createdAt": 1, "updatedAt": 7000}],
        }, headers=self.H)
        self.assertEqual(r.status_code, 200)
        try:
            def apply(ts, content):
                vals = main._note_values({"id": "r23b2", "notebookId": "r23nb", "title": "T",
                                          "content": content, "tags": [], "titleEdited": True,
                                          "createdAt": 1, "updatedAt": ts}, me)
                conn = main.get_db()
                try:
                    # Round51 起这条 SQL 末尾还有三个参数：来源码 / aiExcluded 的值 / 载荷是否带了 aiExcluded
                    cur = conn.execute(main.NOTE_UPSERT_SQL, (*vals, None, 0, 0))
                    conn.commit()
                    return cur.rowcount
                finally:
                    conn.close()

            def content():
                conn = main.get_db()
                try:
                    return conn.execute("SELECT content FROM notes WHERE id = 'r23b2'").fetchone()[0]
                finally:
                    conn.close()

            self.assertEqual(apply(6000, "较旧内容"), 0, "比库里更旧的写入必须被 SQL 守卫拒绝")
            self.assertEqual(content(), "较新内容", "陈旧写入绝不能覆盖已落库的新内容")
            self.assertEqual(apply(8000, "更新内容"), 1, "更新的写入仍应正常落库")
            self.assertEqual(content(), "更新内容")
        finally:
            self.client.post("/api/notes/sync", json={"deleteNoteIds": ["r23b2"], "deleteNotebookIds": ["r23nb"]},
                             headers=self.H)


class TestRound24Hygiene(unittest.TestCase):
    """Round 24（2026-09-30 审计）：422 中文口径、sync id 卫生、导入时间戳钳制。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            # 单跑本类（空库）时周可还不存在：空库首注册即 admin
            cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": admin.json()["token"]}

    def test_01_validation_error_is_chinese_without_input_echo(self):
        """Pydantic 422 默认回英文详情并回显原始 input——统一转中文摘要。"""
        r = self.client.post("/api/auth/login", json={"name": 123, "pass": "x"})
        self.assertEqual(r.status_code, 422)
        detail = r.json()["detail"]
        self.assertIn("请求参数格式不正确", detail, detail)
        self.assertNotIn("Input should", detail, detail)
        self.assertNotIn("123", detail, "不得回显原始输入")
        self.assertEqual(self.client.post("/api/auth/login",
                                          json={"name": "周可", "pass": "pass1234"}).status_code, 200)

    def test_02_sync_nonstring_id_is_rejected_not_coerced(self):
        """id 为非字符串曾被 str() 转字面量串入库——应进 rejected 且不落库。"""
        weird = {"a": 1}
        r = self.client.post("/api/notes/sync", headers=self.H, json={
            "upsertNotes": [{"id": weird, "notebookId": "", "title": "奇怪id",
                             "content": "x", "tags": [], "createdAt": 1, "updatedAt": 2}],
        })
        self.assertEqual(r.status_code, 200, r.text)
        applied = r.json()["applied"]
        self.assertEqual(applied.get("notes", 0), 0)
        self.assertTrue(applied.get("rejected"), "非字符串 id 应计入 rejected")
        conn = main.get_db()
        try:
            row = conn.execute("SELECT id FROM notes WHERE title = '奇怪id'").fetchone()
        finally:
            conn.close()
        self.assertIsNone(row, "非字符串 id 不得落库")

    def test_03_import_future_timestamp_is_clamped(self):
        """导入 frontmatter 的时间可任意伪造，必须钳到当前时刻——否则该笔记后续
        真实编辑会被 sync 判 stale（静默拒写）。"""
        body = "---\ntitle: 未来时间导入R24\ncreated: 99999999999999\nupdated: 99999999999999\n---\n未来正文".encode("utf-8")
        p = self.client.post("/api/import/preview?filename=future-r24.md", data=body, headers=self.H)
        self.assertEqual(p.status_code, 200, p.text)
        a = self.client.post("/api/import/apply?filename=future-r24.md&duplicate=skip", data=body, headers=self.H)
        self.assertEqual(a.status_code, 200, a.text)
        self.assertEqual(a.json()["notes"], 1)
        conn = main.get_db()
        try:
            row = conn.execute("SELECT id, created_at, updated_at FROM notes WHERE title = '未来时间导入R24'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(row)
        now = main.now_ms()
        self.assertLessEqual(row["created_at"], now + 2000, "created_at 不得来自未来的 frontmatter")
        self.assertLessEqual(row["updated_at"], now + 2000, "updated_at 不得来自未来的 frontmatter")
        # 后续真实编辑不被判 stale（钳制的最终目的）
        sync = self.client.post("/api/notes/sync", headers=self.H, json={
            "upsertNotes": [{"id": row["id"], "notebookId": "", "title": "未来时间导入R24",
                             "content": "编辑于真实时间", "tags": [],
                             "createdAt": row["created_at"], "updatedAt": now + 10}],
        })
        self.assertEqual(sync.json()["applied"].get("notes", 0), 1, "钳制后的笔记正常编辑必须可用")
        self.client.post("/api/notes/sync", json={"deleteNoteIds": [row["id"]]}, headers=self.H)


class TestZZ_R5_SyncDataProtection(unittest.TestCase):
    """Round 25（2026-09-30 R5 审计甲批）：sync 快照后置 / SAVEPOINT 防半写 / 503 锁分类 /
    回收站与已清理 id 的 upsert 拒写。反证基线：修复前 ①幽灵版本 ②半提交 ③锁死伪装成
    数据被拒 ④回收站内容被陈旧设备偷换 ⑤purge 掉的 id 被原样复活，全部会红。
    命名遵守「新类必须 Z 系」：本套按类名字典序调度，登录周可会触发每用户会话 LRU，
    排在 TestW 等类之前会把它们 setUpClass 依赖的 ADMIN_H 顶掉。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": admin.json()["token"]}

    def _sync(self, notes):
        return self.client.post("/api/notes/sync", headers=self.H, json={"upsertNotes": notes})

    def _note_row(self, nid):
        import sqlite3 as _s3  # 本文件 sqlite3 非模块级导入
        conn = main.get_db()
        try:
            return conn.execute("SELECT * FROM notes WHERE id = ?", (nid,)).fetchone()
        finally:
            conn.close()

    def _revisions(self, nid):
        conn = main.get_db()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT title, content FROM note_revisions WHERE note_id = ? ORDER BY id", (nid,)).fetchall()]
        finally:
            conn.close()

    def test_01_stale_drop_leaves_no_ghost_revision(self):
        """R5-M1：写被裁决丢弃时版本表必须零新增（不得留「从未是当前态」的幽灵版本）。
        说明：本用例同时注入一次「读完之后、写之前」的并发提交。Python sqlite3 的隐式事务
        会把这条注入挡在写锁外（实测旧实现也拦得住），因此这里不是旧缺陷的主要判据——
        顺序判据由 test_01b 的源码闸负责（旧实现的快照调用在 rowcount 裁决之前，必红）。
        本用例守的是结果不变量：无论对手提交成不成功，都不许出现幽灵版本。"""
        nid = "r5ghost"
        self._sync([{"id": nid, "notebookId": "", "title": "老标题", "content": "老内容",
                     "tags": [], "createdAt": 1000, "updatedAt": 1000}])
        conn = main.get_db()
        try:
            conn.execute("DELETE FROM note_revisions WHERE note_id = ?", (nid,))
            conn.commit()
        finally:
            conn.close()

        select_sql = ("SELECT id, user_id, updated_at, title, content, tags FROM notes"
                      " WHERE id = ?")   # 旧实现的读语句；新实现列更多，用前缀匹配
        fired = {"n": 0, "err": ""}

        def rival_commit():
            c = main.get_db()
            try:
                c.execute("PRAGMA busy_timeout = 400")   # 别把用例拖满 10s
                c.execute("UPDATE notes SET title='对手标题', content='对手内容',"
                          " updated_at = ? WHERE id = ?", (main.now_ms() + 5000, nid))
                c.commit()
            except Exception as e:
                fired["err"] = type(e).__name__ + ":" + str(e)[:60]
            finally:
                c.close()

        orig_get_db = main.get_db
        real_exec = main.NOTE_UPSERT_SQL

        class Racy:
            def __init__(self, c):
                self._c = c

            def execute(self, sql, *a, **kw):
                head = str(sql).strip()
                if head.startswith("SELECT id, user_id, updated_at") and fired["n"] == 0:
                    fired["n"] = 1
                    rival_commit()      # 就在「读完当前行」与「执行写入」之间
                    return self._c.execute(sql, *a, **kw)
                return self._c.execute(sql, *a, **kw)

            def __getattr__(self, n):
                return getattr(self._c, n)

        main.get_db = lambda: Racy(orig_get_db())
        try:
            r = self._sync([{"id": nid, "notebookId": "", "title": "老标题",
                             "content": "陈旧设备的重写", "tags": [],
                             "createdAt": 1000, "updatedAt": 2000}])
        finally:
            main.get_db = orig_get_db
        self.assertEqual(fired["n"], 1, "竞态注入必须被触发")
        applied = r.json()["applied"]
        revs = [x["content"] for x in self._revisions(nid)]
        if applied.get("notes", 0) == 0:
            # 写被裁决丢弃 → 版本表必须零新增。旧实现正是走这条路：对手提交挤进来，
            # 守卫拒绝本条写入，但快照已按陈旧读视图落库 →「老内容」成了幽灵版本。
            self.assertEqual(revs, [],
                             "被丢弃的写不得留下任何版本行（幽灵版）。实测 rival="
                             + (fired["err"] or "committed") + " revs=" + repr(revs))
        else:
            # 新实现：BEGIN IMMEDIATE 让对手提交被写锁挡下，读与裁决同一快照，不丢更新
            self.assertTrue(fired["err"] and "locked" in fired["err"],
                            "并发提交应被 sync 的写锁挡下，实测: " + repr(fired["err"]))
            self.assertEqual(self._note_row(nid)["content"], "陈旧设备的重写", "不得丢更新")

    def test_01b_snapshot_is_taken_only_after_write_verdict(self):
        """R5-M1 源码闸：快照调用必须落在 rowcount 裁决的 `continue` 之后。
        旧实现的顺序是「读→快照→写→裁决」，被丢弃的写已经在版本表留了行；
        该顺序判据在用例里无法用竞态稳定复现（隐式事务已挡住注入），故用源码闸守。"""
        import inspect
        import re as _re
        src = inspect.getsource(main.sync_notes)
        m_verdict = _re.search(r"if not res\.rowcount:", src)
        m_snap = _re.search(r"_snapshot_revision_if_changed\(conn", src)
        self.assertIsNotNone(m_verdict, "找不到 rowcount 裁决分支，sync 形态已变，请同步本闸")
        self.assertIsNotNone(m_snap, "找不到快照调用")
        self.assertGreater(m_snap.start(), m_verdict.end(),
                           "快照必须在写入裁决之后（旧顺序：快照在裁决前 → 幽灵版本）")

    def test_02_partial_failure_rolls_back_to_savepoint(self):
        """R5-M2：批中一条在 upsert 之后炸（如 _rebuild_links），
        旧实现留下「本条内容已改、双链没重建」的半写状态照常 commit；
        现在该条回滚到自己的 SAVEPOINT，其余条目照常落库。"""
        orig = main._rebuild_links

        def boom(conn, uid, nid, content):
            if nid == "r5half1":
                raise RuntimeError("夹具：链接重建炸")
            return orig(conn, uid, nid, content)

        main._rebuild_links = boom
        try:
            r = self._sync([
                {"id": "r5half1", "notebookId": "", "title": "半写甲", "content": "甲", "tags": [],
                 "createdAt": 1000, "updatedAt": 2000},
                {"id": "r5half2", "notebookId": "", "title": "半写乙", "content": "乙", "tags": [],
                 "createdAt": 1000, "updatedAt": 2000},
            ])
        finally:
            main._rebuild_links = orig
        self.assertEqual(r.status_code, 200, r.text)
        applied = r.json()["applied"]
        self.assertIn("r5half1", applied.get("rejected", []), "炸的那条计入 rejected")
        self.assertEqual(applied.get("notes"), 1, "同批其他条目不受牵连")
        self.assertIsNone(self._note_row("r5half1"), "SAVEPOINT 回滚必须干净：不得残留半写内容")
        self.assertIsNotNone(self._note_row("r5half2"))

    def test_03_write_lock_at_begin_is_503_not_silent_reject(self):
        """R5-M2：写锁等待超时是资源问题，必须整请求 503 可重试——
        旧实现落进逐条 except，伪装成「数据被拒」让客户端整批回脏无限重试。
        手法：真实地用另一条连接全程持有写锁（探针挂在必经的 BEGIN IMMEDIATE 上，
        修复前该位置不存在 → 写入照常成功返回 200，用例自然红）。"""
        import sqlite3 as _s3
        holder = _s3.connect(str(main.DB_PATH), timeout=0.2)
        holder.execute("BEGIN IMMEDIATE")
        holder.execute("INSERT INTO notebooks (id, user_id, name, created_at) VALUES ('r5hold','', '占位', 1)")
        try:
            r = self._sync([{"id": "r5lock", "notebookId": "", "title": "锁", "content": "x",
                             "tags": [], "createdAt": 1, "updatedAt": 1}])
        finally:
            holder.rollback()
            holder.close()
        self.assertEqual(r.status_code, 503, f"应整请求 503 可重试，实得 {r.status_code} {r.json()}")
        self.assertIn("本机", r.json()["detail"], "文案要说明改动仍在本机、会重试")
        self.assertIsNone(self._note_row("r5lock"), "503 不得留下任何部分写入")

    def test_03b_sync_wraps_whole_batch_in_immediate_txn(self):
        """静态闸：sync 端点必须先 BEGIN IMMEDIATE 再进逐条循环，且锁失败映射 503。"""
        import inspect
        src = inspect.getsource(main.sync_notes)
        self.assertLess(src.index("BEGIN IMMEDIATE"), src.index("for idx, n in enumerate"),
                        "写锁必须在循环入口一次性取得")
        self.assertIn("status_code=503", src, "锁等待超时须显式改判 503")
        self.assertIn("SAVEPOINT", src, "单条须有独立回滚点")

    def test_04_trashed_note_rejects_stale_rewrite(self):
        """R5-M3：回收站里的笔记不能被 upsert 改写（陈旧设备会偷换删除时的内容）。"""
        self._sync([{"id": "r5trash", "notebookId": "", "title": "待删", "content": "删除时的真内容",
                     "tags": [], "createdAt": 1000, "updatedAt": 1000}])
        self.client.post("/api/notes/sync", headers=self.H, json={"deleteNoteIds": ["r5trash"]})
        r = self._sync([{"id": "r5trash", "notebookId": "", "title": "待删", "content": "被偷换的内容",
                         "tags": [], "createdAt": 1000, "updatedAt": main.now_ms() + 60000}])
        applied = r.json()["applied"]
        self.assertEqual(applied.get("notes", 0), 0, "回收站笔记的 upsert 必须被拒")
        self.assertEqual(applied.get("stale", 0) >= 1, True)
        row = self._note_row("r5trash")
        self.assertIsNotNone(row["deleted_at"], "仍应在回收站")
        self.assertEqual(row["content"], "删除时的真内容", "内容不得被偷换")
        # restore 后拿到的还是用户删掉的那份
        got = self.client.get("/api/trash", headers=self.H).json()
        self.assertTrue(any(it["id"] == "r5trash" for it in got.get("notes", got.get("items", []))))
        self.client.post("/api/trash/r5trash/restore", headers=self.H, json={})
        self.assertEqual(self._note_row("r5trash")["content"], "删除时的真内容")

    def test_05_purged_id_is_not_resurrected(self):
        """R5 收口：id 已被 purge（行不存在）时，陈旧设备的 upsert 不能走 INSERT 支路把
        原内容整篇复活——归属/存在性检查必须在 INSERT 之前拦下。"""
        me = self.client.get("/api/me", headers=self.H).json()["user"]["id"]
        self._sync([{"id": "r5gone", "notebookId": "", "title": "将被清理", "content": "旧内容",
                     "tags": [], "createdAt": 1000, "updatedAt": 1000}])
        conn = main.get_db()
        try:
            conn.execute("DELETE FROM notes WHERE id = 'r5gone'")
            conn.commit()
        finally:
            conn.close()
        # 换个 user_id 也不该放行：先以他人身份占位该 id，再由本人 upsert
        other = str(me) + "-other"
        conn = main.get_db()
        try:
            conn.execute("INSERT INTO notes (id, user_id, notebook_id, title, content, tags,"
                         " title_edited, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                         ("r5gone", other, "", "占位", "别人的内容", "[]", 0, 1000, 999999999))
            conn.commit()
        finally:
            conn.close()
        r = self._sync([{"id": "r5gone", "notebookId": "", "title": "将被清理", "content": "旧内容",
                         "tags": [], "createdAt": 1000, "updatedAt": main.now_ms() + 60000}])
        self.assertEqual(r.json()["applied"].get("notes", 0), 0, "跨用户 id 的复活必须被拒")
        self.assertEqual(self._note_row("r5gone")["content"], "别人的内容")
        conn = main.get_db()
        try:
            conn.execute("DELETE FROM notes WHERE id = 'r5gone'")
            conn.commit()
        finally:
            conn.close()


class TestZZ2_R5_SSRF_And_Zip(unittest.TestCase):
    """Round 25 乙批：SSRF 网段黑名单 / DNS rebinding 复检 / zip 解压炸弹按实际字节设闸。"""

    def _ip(self, s):
        import ipaddress
        return ipaddress.ip_address(s)

    def test_01_lan_mode_blocks_metadata_and_pseudo_loopback(self):
        """R5-F2：局域网放行模式下这些段必须拦（修复前 is_global/is_loopback/
        is_link_local/is_reserved/is_unspecified 全 False → 一律放行）。"""
        for bad in ("0.1.2.3", "100.100.100.200", "192.0.0.1", "198.18.0.1",
                    "198.51.100.7", "203.0.113.9", "127.0.0.1", "169.254.169.254",
                    "224.0.0.1", "::ffff:127.0.0.1"):
            self.assertTrue(main._ip_is_denied(self._ip(bad)), f"{bad} 必须拦")
        for ok in ("192.168.1.10", "10.0.0.5", "172.16.9.9", "fd00::1", "93.184.216.34"):
            self.assertFalse(main._ip_is_denied(self._ip(ok)), f"{ok} 局域网目标应放行")

    def test_02_literal_ipv4_still_validated_in_lan_mode(self):
        """R5-F2：字面 IP 主机名在局域网模式下也要过黑名单（旧实现直接放行 0.x）。"""
        self.assertFalse(main._lp_url_is_safe("http://0.1.2.3/x", allow_private_lan=True))
        self.assertFalse(main._lp_url_is_safe("http://100.100.100.200/latest/meta-data",
                                              allow_private_lan=True))
        self.assertTrue(main._lp_url_is_safe("http://192.168.0.24:8080/ntfy",
                                             allow_private_lan=True))

    def test_03_dns_rebinding_is_refused(self):
        """R5-F1：校验通过后二次解析翻回回环——_pin_resolution 必须拒掉。"""
        real = main._resolve_ips
        seq = [
            [self._ip("93.184.216.34")],   # 第一次：公网，过检
            [self._ip("127.0.0.1")],       # urlopen 前复查：已重绑
        ]
        main._resolve_ips = lambda host, port: seq.pop(0)
        try:
            with self.assertRaises(ValueError) as ctx:
                main._pin_resolution("http://rebind.attacker.example/x")
            self.assertIn("rebinding", str(ctx.exception))
        finally:
            main._resolve_ips = real

    def test_04_stable_resolution_passes(self):
        real = main._resolve_ips
        ips = [self._ip("93.184.216.34")]
        main._resolve_ips = lambda host, port: list(ips)
        try:
            main._pin_resolution("http://ok.example/x")  # 不抛即通过
        finally:
            main._resolve_ips = real

    def test_04b_safe_fetch_closes_error_responses(self):
        """_safe_fetch 是后端外呼（链接预览 / Webhook 投递）的唯一出口：抛给调用方的 4xx/5xx、
        跟随重定向时的 3xx 响应都是一条打开的连接，必须关掉再走，不能等垃圾回收
        （全套日志里既有的「Implicitly cleaning up <HTTPError 500>」就是这里漏的；与 mcp_tools.HttpApi._call 同款）。"""
        import gc
        import http.server as _hs
        import socketserver as _ss
        import threading as _th
        import urllib.error as _ue
        import warnings
        seen = []

        class H(_hs.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                if self.path == "/hop":
                    self.send_response(302)
                    self.send_header("Location", "/ok")
                    self.end_headers()
                elif self.path == "/ok":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"{}")
                else:
                    self.send_response(500)
                    self.end_headers()
                    self.wfile.write(b"{}")

            def log_message(self, *a):
                pass

        srv = _ss.TCPServer(("127.0.0.1", 0), H)
        _th.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        real_denied = main._ip_is_denied
        main._ip_is_denied = lambda ip: False  # 本用例只验连接收尾：放行回环地址
        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", ResourceWarning)
                with main._safe_fetch(base + "/hop", allow_private_lan=True) as resp:
                    self.assertEqual(resp.status, 200, "跟随重定向后拿到最终响应")
                with self.assertRaises(_ue.HTTPError) as cm:
                    main._safe_fetch(base + "/boom", allow_private_lan=True)
                self.assertEqual(cm.exception.status, 500)
                self.assertTrue(cm.exception.closed, "抛给调用方的错误响应要先关掉")
                cm = None  # 放开异常引用后强制回收：没关的响应会在这里冒 ResourceWarning
                gc.collect()
            self.assertEqual(seen, ["/hop", "/ok", "/boom"])
            self.assertEqual([str(w.message) for w in caught], [], "3xx / 5xx 响应不能等垃圾回收才关")
        finally:
            main._ip_is_denied = real_denied
            srv.shutdown()
            srv.server_close()

    def test_05_zip_member_size_is_counted_not_declared(self):
        """R5-F3：zip 头 file_size 伪造成 1，实际 6MB——记账必须取实际字节，
        且真实超限（>10MB）的成员必须被拒而非整读进内存。"""
        import io
        import zipfile
        import importers
        payload = b"A" * (6 * 1024 * 1024)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            info = zipfile.ZipInfo("notes/boom.md")
            zf.writestr(info, "---\n标题: 炸弹R5\n---\n正文\n\n![图](img/a.png)")
            zf.writestr(zipfile.ZipInfo("img/a.png"), payload)
        forged = io.BytesIO(buf.getvalue())
        with zipfile.ZipFile(forged, "a", zipfile.ZIP_DEFLATED) as zf:
            i = zf.getinfo("img/a.png")
            i.file_size = 1          # 声明 1 字节，实际 6MB
        with zipfile.ZipFile(io.BytesIO(forged.getvalue())) as zf:
            real = zf.read("img/a.png")
        bundle = importers.parse_import(forged.getvalue(), "bomb.zip", source="obsidian")
        asset = [a for a in bundle["attachments"] if a["filename"] == "a.png"]
        self.assertTrue(asset, "正文已引用该成员，必须出现在附件里")
        self.assertEqual(asset[0]["size"], len(real), "附件记账必须取实际字节，不得缺省不得信声明")

    def test_05b_stream_member_size_is_actual_not_declared(self):
        """R5-F3/L11：落盘走流式引用的成员（parse_import_path 的 zip 分支），
        记账同样必须取实际解压字节——伪造的 file_size 会买到软配额判定。"""
        import io
        import tempfile
        import zipfile
        import importers
        from pathlib import Path as _P
        payload = b"C" * (3 * 1024 * 1024)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("notes/流式.md", "---\n标题: 流式炸弹R5\n---\n正文\n\n![图](img/big.png)")
            zf.writestr("img/big.png", payload)
        with zipfile.ZipFile(buf, "a", zipfile.ZIP_DEFLATED) as zf:
            zf.getinfo("img/big.png").file_size = 1
        tmp = _P(tempfile.mkdtemp()) / "stream.zip"
        tmp.write_bytes(buf.getvalue())
        bundle = importers.parse_import_path(str(tmp), "stream.zip", source="obsidian")
        asset = [a for a in bundle["attachments"] if a["filename"] == "big.png"]
        self.assertTrue(asset)
        self.assertEqual(asset[0]["size"], len(payload), "流式成员记账须为实际解压字节")
        self.assertNotEqual(asset[0]["size"], 1)

    def test_06_oversize_member_is_refused(self):
        """R5-F3：实际解压超过单成员上限必须抛错，绝不清单式 zf.read 整读。"""
        import io
        import zipfile
        import importers
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
            zf.writestr("big.md", b"B" * (importers.IMPORT_MEMBER_MAX_BYTES + 1024))
        with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
            with self.assertRaises(importers.ImportFormatError):
                importers._read_member_capped(zf, zf.getinfo("big.md"))


class TestZZ3_R5_Visibility(unittest.TestCase):
    """Round 25 丙批：孤儿收口覆盖面 / 清理结果可见 / 向量重建跨用户回报如实。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": admin.json()["token"]}
        cls.uid = cls.client.get("/api/me", headers=cls.H).json()["user"]["id"]

    def _counts(self, table, uid):
        conn = main.get_db()
        try:
            return conn.execute(f"SELECT COUNT(*) AS c FROM {table} WHERE user_id = ?", (uid,)).fetchone()["c"]
        finally:
            conn.close()

    def test_01_purge_covers_all_orphan_families(self):
        """R5-M4：note_revisions/links/templates/ai_prefs/conversations/messages/
        weekly_reports 的孤儿必须被 purge_stale_rows 收口（此前只有部分表兑现）。"""
        ghost_user = "r5ghost-user"
        ghost_note = "r5ghost-note"
        conn = main.get_db()
        try:
            conn.execute("INSERT OR REPLACE INTO note_revisions (note_id, user_id, title, content, tags, created_at)"
                         " VALUES (?,?,?,?,?,?)", (ghost_note, self.uid, "鬼", "x", "[]", 1))
            conn.execute("INSERT INTO links (note_id, target_note_id, target_title, user_id)"
                         " VALUES (?,?,?,?)", (ghost_note, None, "鬼", self.uid))
            conn.execute("INSERT OR REPLACE INTO templates (id, user_id, name, content, created_at, updated_at)"
                         " VALUES (?,?,?,?,?,?)", ("r5tpl", ghost_user, "t", "x", 1, 1))
            conn.execute("INSERT OR REPLACE INTO ai_prefs (user_id, auto_summary, auto_tag_mode)"
                         " VALUES (?,0,'suggest')", (ghost_user,))
            conn.execute("INSERT OR REPLACE INTO conversations (id, user_id, title, created_at, updated_at)"
                         " VALUES (?,?,?,?,?)", ("r5conv", ghost_user, "c", 1, 1))
            conn.execute("INSERT INTO messages (conversation_id, user_id, role, content, sources, created_at)"
                         " VALUES (?,?,?,?,?,?)", ("r5conv", ghost_user, "user", "m", "[]", 1))
            conn.execute("INSERT OR REPLACE INTO weekly_reports (week, user_id, note_id, created_at)"
                         " VALUES (?,?,?,?)", ("2026-01", ghost_user, ghost_note, 1))
            conn.commit()
        finally:
            conn.close()
        conn = main.get_db()
        try:
            counts = main.purge_stale_rows(conn)
        finally:
            conn.close()
        self.assertEqual(self._counts("templates", ghost_user), 0, "已删用户的模板必须收口")
        self.assertEqual(self._counts("ai_prefs", ghost_user), 0)
        self.assertEqual(self._counts("conversations", ghost_user), 0)
        self.assertIn("note_revisions", counts, "孤儿清理须回报计数（可见性）")
        self.assertGreaterEqual(counts.get("note_revisions", 0), 1)

    def test_02_delete_user_leaves_no_user_level_orphans(self):
        """R5-M4：delete_user（purge）后不得残留 templates/ai_prefs/weekly_reports 等用户级行。"""
        r = self.client.post("/api/auth/register", json={"name": "丙批临时号", "pass": "tmp12345678"},
                             headers=self.H)
        self.assertEqual(r.status_code, 200, r.text)
        uid = r.json()["user"]["id"]
        conn = main.get_db()
        try:
            conn.execute("INSERT INTO templates (id, user_id, name, content, created_at, updated_at)"
                         " VALUES (?,?,?,?,?,?)", ("r5tpl2", uid, "t", "x", 1, 1))
            conn.execute("INSERT INTO ai_prefs (user_id, auto_summary, auto_tag_mode)"
                         " VALUES (?,0,'suggest')", (uid,))
            conn.commit()
        finally:
            conn.close()
        d = self.client.delete(f"/api/users/{uid}?mode=purge", headers=self.H)
        self.assertEqual(d.status_code, 200, d.text)
        self.assertEqual(self._counts("templates", uid), 0, "purge 未覆盖 templates → 永久孤儿")
        self.assertEqual(self._counts("ai_prefs", uid), 0)

    def test_03_embed_rebuild_reports_honestly_across_users(self):
        """R5-L10：他人重建进行中时必须 409 明说，而不是给用户「已在进行中」的假成功。"""
        if not main._embed_configured():
            # 本机未配 embedding：端点会先 400，改不动真实派发；用状态桩绕过配置判定。
            real_cfg = main._embed_configured
            main._embed_configured = lambda: True
        else:
            real_cfg = None
        real_state = dict(main._embed_rebuild_state)
        try:
            main._embed_rebuild_state.update(running=True, total=5, done=1, user_id="另一个用户", at=main.now_ms())
            me = self.client.get("/api/me", headers=self.H).json()["user"]["id"]
            r = self.client.post("/api/ai/embeddings/rebuild", headers=self.H)
            self.assertEqual(r.status_code, 409, f"跨用户应如实拒绝而非假成功：{r.status_code} {r.text}")
            main._embed_rebuild_state.update(running=True, total=5, done=1, user_id=me, at=main.now_ms())
            r2 = self.client.post("/api/ai/embeddings/rebuild", headers=self.H)
            self.assertEqual(r2.status_code, 200, r2.text)
            self.assertEqual(r2.json().get("msg"), "重建已在进行中")
        finally:
            main._embed_rebuild_state.update(**real_state)
            if real_cfg:
                main._embed_configured = real_cfg


class TestZZ4_R5_PrivacyHygiene(unittest.TestCase):
    """Round 25 戊批：会话令牌不落明文、AI 配置按角色收敛、导入不回显内部异常、
    updated_at NULL 自愈、结构版本号真正参与护栏。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": admin.json()["token"]}
        cls.uid = cls.client.get("/api/me", headers=cls.H).json()["user"]["id"]

    def test_01_session_token_is_never_stored_plaintext(self):
        """R5-F8：登录后的会话只以 SHA-256 摘要入库；备份/读库途径拿不到可用凭据。"""
        tok = self.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"}).json()["token"]
        self.assertEqual(self.client.get("/api/me", headers={"X-Auth-Token": tok}).status_code, 200)
        conn = main.get_db()
        try:
            rows = conn.execute("SELECT token, token_hash FROM sessions").fetchall()
            plain = conn.execute("SELECT COUNT(*) AS c FROM sessions WHERE token = ?", (tok,)).fetchone()["c"]
        finally:
            conn.close()
        self.assertGreaterEqual(len(rows), 1)
        self.assertEqual(plain, 0, "库里不得存在等于客户端令牌的明文行")
        self.assertTrue(all(r["token_hash"] for r in rows), "每行都必须有摘要")
        self.assertTrue(all(len(r["token_hash"]) == 64 for r in rows))
        self.assertNotIn(tok, [r["token"] for r in rows], "明文列不得再存凭据（只存占位随机值）")
        # 摘要可解析会话，且旧式「按明文查」必然查不到
        probe = main.get_db()
        try:
            hit = probe.execute("SELECT token_hash FROM sessions WHERE token_hash = ?",
                                (main._sha_secret(tok),)).fetchone()
        finally:
            probe.close()
        self.assertEqual(main._sha_secret(tok), hit["token_hash"])

    def test_02_ai_config_fields_are_admin_scoped(self):
        """R5-F6：baseUrl / Key 掩码 / 下游模型名属部署方信息，非管理员不得从接口读到。"""
        r = self.client.get("/api/ai/config", headers=self.H)
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        # 本用例以 admin 身份跑：应能看到完整字段（证明收敛是「按角色」而非「一律不给」）
        self.assertIn("baseUrl", d)
        if d.get("canEdit"):
            self.assertTrue("apiKeyMasked" in d)
        # 以非管理员视角：直接调用函数注入普通用户角色
        me = self.client.get("/api/me", headers=self.H).json()["user"]
        plain = dict(me); plain["role"] = "user"
        out = main.ai_config_get(plain)
        self.assertEqual(out["baseUrl"], "", "非管理员不得看到服务商端点")
        self.assertEqual(out["apiKeyMasked"], "", "非管理员不得看到 Key 片段")
        self.assertEqual(out["reasonerModel"], "")
        self.assertEqual(out["canEdit"], False)
        self.assertIn("configured", out, "「配没配」仍要可见（界面要用）")

    def test_03_import_internal_error_is_not_echoed(self):
        """R5-F5：非格式类的解析异常（可能含服务器路径）只进日志，detail 是业务话术。"""
        import builtins
        real_open = builtins.open
        orig = main.parse_import_path

        def boom(*a, **kw):
            raise OSError(2, "No such file or directory", r"D:\secret\backend\data\tmp\import\spool-123.zip")

        main.parse_import_path = boom
        try:
            r = self.client.post("/api/import/preview?filename=boom.md",
                                 data=b"# whatever", headers=self.H)
        finally:
            main.parse_import_path = orig
        self.assertEqual(r.status_code, 400, r.text)
        detail = r.json()["detail"]
        self.assertIn("文件解析失败", detail)
        for leak in ("spool-123", "D:\\", "\tmp\\", "secret"):
            self.assertNotIn(leak, detail, f"detail 不得回显内部路径/文件名：{detail}")

    def test_04_null_updated_at_rows_are_backfilled(self):
        """R5-L9：updated_at 为 NULL 的历史行在 sync 守卫下恒判陈旧 → 永久无法同步；
        init_db 必须回填（幂等自愈）。"""
        conn = main.get_db()
        try:
            conn.execute("INSERT INTO notes (id, user_id, notebook_id, title, content, tags,"
                         " title_edited, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                         ("r5nullts", self.uid, "", "无时间戳", "正文", "[]", 0, 1000, None))
            conn.commit()
        finally:
            conn.close()
        main.init_db()
        conn = main.get_db()
        try:
            got = conn.execute("SELECT updated_at FROM notes WHERE id = 'r5nullts'").fetchone()
            conn.execute("DELETE FROM notes WHERE id = 'r5nullts'")
            conn.commit()
        finally:
            conn.close()
        self.assertIsNotNone(got["updated_at"], "NULL 时间戳必须被回填，否则该笔记永远同步不上")

    def test_05_notebook_future_created_at_is_clamped(self):
        """R5-L9：笔记本 createdAt 也要钳到不超过服务端当前时刻（归队排序依赖它）。"""
        future = main.now_ms() + 86400_000 * 365
        r = self.client.post("/api/notes/sync", headers=self.H, json={
            "upsertNotebooks": [{"id": "r5nbFuture", "name": "未来笔记本", "createdAt": future}]})
        self.assertEqual(r.status_code, 200, r.text)
        conn = main.get_db()
        try:
            got = conn.execute("SELECT created_at FROM notebooks WHERE id = 'r5nbFuture'").fetchone()
            conn.execute("DELETE FROM notebooks WHERE id = 'r5nbFuture'")
            conn.commit()
        finally:
            conn.close()
        self.assertLessEqual(got["created_at"], main.now_ms() + 2000, "未来 createdAt 必须被钳制")

    def test_06_schema_version_tracks_real_migrations(self):
        """R5-L8：结构版本号必须真实递增，且与库内 app_meta 一致（护栏不再是装饰）。"""
        self.assertGreaterEqual(main.DB_SCHEMA_VERSION, 2,
                                "本轮新增 sessions.token_hash 等结构，版本号必须递增")
        conn = main.get_db()
        try:
            stored = conn.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()["value"]
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
        finally:
            conn.close()
        self.assertEqual(int(stored), main.DB_SCHEMA_VERSION)
        self.assertIn("token_hash", cols, "迁移必须真把列建出来")


class TestZZ5_R5_B4_P1B(unittest.TestCase):
    """Round 25 追加：B4 webhook 有界队列派发（不再每事件裸开线程）+ P1-B 孤儿自检经 audit_log 露出。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": admin.json()["token"]}
        cls.uid = cls.client.get("/api/me", headers=cls.H).json()["user"]["id"]

    # ---------- B4 ----------
    def test_01_fire_path_creates_no_threads(self):
        """B4 反证主判据：fire_webhooks_for_user 派发不得每事件裸开线程。
        旧实现在函数里 `threading.Thread(target=deliver).start()` + 重试 `threading.Timer(...).start()`；
        新实现只 put 进有界队列，由常驻 worker 消费。连发 20 个事件后活动线程数必须不变。"""
        # 直接插一行 webhook（保存端点有 SSRF 预检会拦回环，这里绕开它，只测派发路径）
        conn = main.get_db()
        try:
            conn.execute("INSERT OR REPLACE INTO webhooks (user_id, url, secret, updated_at)"
                         " VALUES (?,?,?,?)", (self.uid, "http://10.0.0.1:1/hook", "s3cret", main.now_ms()))
            conn.commit()
        finally:
            conn.close()
        note = {"id": "b4note", "title": "T", "tags": [], "updatedAt": main.now_ms()}
        # 投递函数打桩成 no-op：只测 fire() 的排队是否裸开线程，不去真拨号
        orig_deliver = main._webhook_deliver
        main._webhook_deliver = lambda *a, **k: None
        try:
            before = threading.active_count()
            for _ in range(20):
                self.assertEqual(main.fire_webhooks_for_user(self.uid, "note.updated", note), 1)
            self.assertEqual(threading.active_count(), before,
                             "20 次派发不应新增任何线程（旧实现会 +20）")
        finally:
            main._webhook_deliver = orig_deliver

    def test_02_no_bare_thread_or_timer_in_source(self):
        """B4 源码闸：派发与投递函数里不得再出现裸 Thread/Timer；须走 _webhook_enqueue。"""
        for fn in (main.fire_webhooks_for_user, main._webhook_deliver):
            src = __import__("inspect").getsource(fn)
            self.assertNotIn("threading.Thread", src, fn.__name__ + " 不应裸开线程")
            self.assertNotIn("threading.Timer", src, fn.__name__ + " 不应裸开 Timer")
        self.assertIn("_webhook_enqueue", __import__("inspect").getsource(main.fire_webhooks_for_user))

    def test_03_retry_uses_delay_heap_not_timer(self):
        """B4：投递失败的重试经由延迟堆 + 调度线程，而非每次新建 Timer 线程。"""
        src = __import__("inspect").getsource(main._webhook_deliver)
        self.assertIn("heapq.heappush", src, "重试应压入延迟堆")
        self.assertNotIn("threading.Timer", src)
        self.assertTrue(hasattr(main, "_webhook_dispatcher_loop") and hasattr(main, "WEBHOOK_WORKERS"))
        # worker + dispatcher 线程确实是常驻的（进程启动即存在，数量固定）
        names = {t.name for t in threading.enumerate()}
        self.assertTrue(any(n.startswith("webhook-worker") for n in names), "常驻 worker 应在")
        self.assertIn("webhook-dispatcher", names, "重试调度线程应在")

    # ---------- P1-B ----------
    def test_04_orphan_purge_surfaces_in_audit_log(self):
        """P1-B 定案：不加外键，靠每小时自检收口；收口结果必须经 audit_log 露出（红线⑩），
        且只在真有孤儿时记（零孤儿不打扰）。"""
        conn = main.get_db()
        try:
            conn.execute("INSERT OR REPLACE INTO note_revisions (note_id, user_id, title, content, tags, created_at)"
                         " VALUES ('p1b-ghost', ?, 'x', 'y', '[]', 1)", (self.uid,))
            conn.commit()
        finally:
            conn.close()
        before = self._audit_count("db.orphan_purge")
        conn = main.get_db()
        try:
            counts = main.purge_stale_rows(conn)
        finally:
            conn.close()
        self.assertGreaterEqual(counts.get("note_revisions", 0), 1, "植入的孤儿应被收口")
        self.assertEqual(self._audit_count("db.orphan_purge") - before, 1,
                         "非零清理必须落一条 audit_log（管理台可见）")

    def test_05_zero_orphans_writes_no_audit(self):
        """P1-B：全库无孤儿时自检不打扰审计流水（无告警即正常，且能长期常跑）。"""
        conn = main.get_db()
        try:
            main.purge_stale_rows(conn)   # 先清干净
        finally:
            conn.close()
        before = self._audit_count("db.orphan_purge")
        conn = main.get_db()
        try:
            counts = main.purge_stale_rows(conn)
        finally:
            conn.close()
        self.assertEqual(sum(counts.values()), 0, "本轮应零孤儿")
        self.assertEqual(self._audit_count("db.orphan_purge"), before, "零孤儿不得记审计")

    def _audit_count(self, action):
        conn = main.get_db()
        try:
            return conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = ?", (action,)).fetchone()[0]
        finally:
            conn.close()


class TestZZZZ_R6_Fixes(unittest.TestCase):
    """Round 26（2026-09-30 R6 六车道审计）：sync 笔记本通道单条容错 / XFF 末元素 /
    导入跨成员实际解压累计闸。反证基线：修复前 ①非 dict 笔记本条目 → AttributeError
    整批 500 回滚（连批内合法改动一并丢）②非字符串笔记本 id 被 str() 收编入库
    ③client_ip 取 XFF 首元素（限速键可被客户端轮换伪造）④成员声明体量可整体伪造时
    无累计闸（<100MB 压缩包可放大数十 GB 内存）。命名 Z 系最后：登录周可会触发会话
    LRU，本类排最末不干扰其他类的 setUpClass。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": admin.json()["token"]}

    def test_01_sync_bad_notebook_entry_is_rejected_not_500(self):
        """upsertNotebooks 曾无元素约束：一条非 dict 元素让 _nb_values 的 nb.get
        冒泡 AttributeError → 整批 500 回滚、同步通道卡死。坏条目须进 rejected，
        批内合法笔记本与笔记照常应用。"""
        r = self.client.post("/api/notes/sync", headers=self.H, json={
            "upsertNotebooks": ["工作", {"id": "r6nbok", "name": "好本", "createdAt": 1}],
            "upsertNotes": [{"id": "r6n1", "notebookId": "", "title": "R6容错", "content": "x",
                             "tags": [], "createdAt": 1, "updatedAt": 2}],
        })
        self.assertEqual(r.status_code, 200, r.text)
        applied = r.json()["applied"]
        self.assertEqual(applied.get("notebooks", 0), 1, "合法笔记本应正常应用")
        self.assertEqual(applied.get("notes", 0), 1, "同批合法笔记不得被坏条目连坐")
        self.assertIn("?", applied.get("rejected", []), "非 dict 条目应计入 rejected")
        conn = main.get_db()
        try:
            row = conn.execute("SELECT id FROM notebooks WHERE id = 'r6nbok'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(row)

    def test_02_sync_notebook_nonstring_id_rejected_not_coerced(self):
        """对齐 notes 侧 R4 卫生口径：非字符串 id 不得 str() 收编入库。"""
        r = self.client.post("/api/notes/sync", headers=self.H, json={
            "upsertNotebooks": [{"id": 123, "name": "数字id本", "createdAt": 1}],
        })
        self.assertEqual(r.status_code, 200, r.text)
        applied = r.json()["applied"]
        self.assertEqual(applied.get("notebooks", 0), 0)
        self.assertTrue(applied.get("rejected"), "非字符串 id 应计入 rejected")
        conn = main.get_db()
        try:
            row = conn.execute("SELECT id FROM notebooks WHERE name = '数字id本'").fetchone()
        finally:
            conn.close()
        self.assertIsNone(row, "非字符串 id 不得落库")

    def test_03_client_ip_takes_last_xff_hop(self):
        """XFF 是追加链：首元素是客户端可伪造的一跳（旧写法让限速键可轮换绕过），
        已登记的可信 peer 在场时应取**末**元素；peer 未登记时完全不采信 XFF。"""
        def req_with(peer, xff):
            headers = []
            if xff is not None:
                headers.append((b"x-forwarded-for", xff.encode("ascii")))
            return main.Request(scope={"type": "http", "client": (peer, 12345), "headers": headers})
        saved = main.CFG["trusted_proxy"]
        try:
            main.CFG["trusted_proxy"] = "127.0.0.1, 10.9.9.9, [::1]"
            self.assertEqual(main.client_ip(req_with("127.0.0.1", "6.6.6.6, 9.9.9.9")), "9.9.9.9")
            self.assertEqual(main.client_ip(req_with("127.0.0.1", "6.6.6.6")), "6.6.6.6")
            self.assertEqual(main.client_ip(req_with("::1", "6.6.6.6")), "6.6.6.6", "方括号写法须匹配裸 IPv6")
            self.assertEqual(main.client_ip(req_with("::ffff:127.0.0.1", "6.6.6.6")), "6.6.6.6", "IPv4 映射地址须归一")
            self.assertEqual(main.client_ip(req_with("10.9.9.9", "6.6.6.6, 9.9.9.9")), "9.9.9.9", "逗号列表的第二个")
            self.assertEqual(main.client_ip(req_with("10.0.0.9", "6.6.6.6, 9.9.9.9")), "10.0.0.9",
                             "peer 未登记时不得采信 XFF")
            self.assertEqual(main.client_ip(req_with("10.0.0.9", None)), "10.0.0.9")
            self.assertEqual(main.client_ip(req_with("10.9.9.9", "unknown")), "10.9.9.9",
                             "反代写了非 IP 值时回落直连来源")
            # 默认配置（留空）：本机来源也不可信——经本机隧道暴露时伪造 XFF 绕登录锁定的口子
            main.CFG["trusted_proxy"] = ""
            self.assertEqual(main.client_ip(req_with("127.0.0.1", "6.6.6.6")), "127.0.0.1",
                             "trusted_proxy 留空时本机来源的 XFF 不得采信")
        finally:
            main.CFG["trusted_proxy"] = saved

    def test_04_import_note_bytes_total_cap(self):
        """单成员 10MB 闸挡不住「多个 9MB 成员」叠加——跨成员须有实际解压累计闸，
        否则 <100MB 高压缩包可把进程内存放大数十 GB（OOM 单进程全灭）。"""
        import io as _io
        import zipfile as _zf
        member = b"0" * (9 * 1024 * 1024)  # 9MB < 单成员 10MB 闸；10 个共 90MB > 64MB 累计闸
        buf = _io.BytesIO()
        with _zf.ZipFile(buf, "w", compression=_zf.ZIP_DEFLATED) as z:
            for i in range(10):
                z.writestr(f"笔记/n{i:02d}.md", member)
        body = buf.getvalue()
        self.assertLess(len(body), 5 * 1024 * 1024, "夹具应为零填充高压缩小包")
        r = self.client.post("/api/import/preview?filename=total-r6.zip", data=body, headers=self.H)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("实际解压总量", r.json()["detail"])


class TestZZZZZ_R7_Fixes(unittest.TestCase):
    """Round 27（2026-10-01 R7 审计按 MD 套件）：旧库升级路径 / token_hash 迁移守卫 /
    shares 唯一约束 / 422 日志不回显输入 / 非 zip 驻留闸 / OCR 有界化源码闸。
    反证基线：修复前 ①无任何「旧库→迁移→数据存活」用例且本类 01/02 必红
    ②shares 可并发双 token ③422 日志含 input 原值（数字形态口令落盘）
    ④>50MB 非 zip 整读无闸 ⑤OCR 仍每附件裸开线程。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": admin.json()["token"]}

    # ---------- 旧库构造（v1.0.x 形态：缺全部后续迁移列） ----------

    LEGACY_SCHEMA = """
        CREATE TABLE users (
            id TEXT PRIMARY KEY, name TEXT UNIQUE, role TEXT, obsidian INTEGER,
            salt TEXT, pass_hash TEXT, security_question TEXT, security_answer_hash TEXT,
            created_at INTEGER
        );
        CREATE TABLE notebooks (
            id TEXT PRIMARY KEY, user_id TEXT, name TEXT, created_at INTEGER
        );
        CREATE TABLE notes (
            id TEXT PRIMARY KEY, user_id TEXT, notebook_id TEXT, title TEXT, content TEXT,
            tags TEXT, title_edited INTEGER, obsidian_path TEXT,
            created_at INTEGER, updated_at INTEGER, deleted_at INTEGER
        );
        CREATE TABLE sessions (
            token TEXT PRIMARY KEY, user_id TEXT, created_at INTEGER
        );
        CREATE TABLE personal_tokens (
            id TEXT PRIMARY KEY, token TEXT, user_id TEXT, created_at INTEGER
        );
        CREATE TABLE shares (
            token TEXT PRIMARY KEY, note_id TEXT, user_id TEXT, created_at INTEGER
        );
        CREATE TABLE login_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, client_ip TEXT,
            ok INTEGER, created_at INTEGER
        );
    """

    def _build_legacy_db(self, path, sessions_token_hash_column=False):
        # 时间戳必须用「近期」值：init_db 收尾的启动清理会扫过期会话/登录尝试，
        # 1970 年的时间戳会让夹具数据在断言前就被当垃圾清掉（R7 实测踩坑）。
        ts = main.now_ms() - 3600_000
        conn = sqlite3.connect(path)
        try:
            conn.executescript(self.LEGACY_SCHEMA)
            if sessions_token_hash_column:
                # D6-001 场景：列已建但回填没跑完（迁移窗口崩溃的残留态）
                conn.execute("ALTER TABLE sessions ADD COLUMN token_hash TEXT")
            conn.execute(
                "INSERT INTO users (id, name, role, obsidian, salt, pass_hash, created_at)"
                " VALUES ('legacyuser', '古户', 'admin', 0, 'legsalt', 'leghash', ?)", (ts,))
            conn.execute(
                "INSERT INTO notebooks (id, user_id, name, created_at)"
                " VALUES ('legnb', 'legacyuser', '旧本', ?)", (ts,))
            conn.execute(
                "INSERT INTO notes (id, user_id, notebook_id, title, content, tags,"
                " title_edited, created_at, updated_at)"
                " VALUES ('legnote', 'legacyuser', 'legnb', '旧笔记', '旧内容', '[]', 1, ?, ?)", (ts, ts))
            conn.execute("INSERT INTO sessions (token, user_id, created_at)"
                         " VALUES ('legacy-session-token', 'legacyuser', ?)", (ts,))
            conn.execute("INSERT INTO personal_tokens (id, token, user_id, created_at)"
                         " VALUES ('legpat', 'jk8_legacytoken', 'legacyuser', ?)", (ts,))
            # D6-002 场景：同 (note_id, user_id) 两条分享（应用层查重漏掉的存量双花）
            conn.execute("INSERT INTO shares (token, note_id, user_id, created_at)"
                         " VALUES ('share-a', 'legnote', 'legacyuser', ?)", (ts,))
            conn.execute("INSERT INTO shares (token, note_id, user_id, created_at)"
                         " VALUES ('share-b', 'legnote', 'legacyuser', ?)", (ts + 1000,))
            conn.commit()
        finally:
            conn.close()

    def _init_legacy(self, **kw):
        tmp = Path(tempfile.gettempdir()) / f"jianji-legacy-{secrets.token_hex(8)}.db"
        self._build_legacy_db(str(tmp), **kw)
        old = main.DB_PATH
        main.DB_PATH = str(tmp)
        try:
            main.init_db()
            main.init_db()  # 幂等：二次启动必须零破坏
            conn = sqlite3.connect(str(tmp))
            conn.row_factory = sqlite3.Row
            return conn, tmp
        finally:
            main.DB_PATH = old

    def _drop_legacy(self, conn, tmp):
        try:
            conn.close()
        finally:
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.remove(str(tmp) + suffix)
                except OSError:
                    pass

    def test_01_legacy_db_upgrade_survives(self):
        """D4-001：v1.0.x 形态旧库跑完 init_db 后——用户/笔记数据存活、迁移列补齐回填、
        schema_version 递进到当前值。这是发版链路里后果最重而此前零覆盖的动作。"""
        conn, tmp = self._init_legacy()
        try:
            u = conn.execute("SELECT * FROM users WHERE id = 'legacyuser'").fetchone()
            self.assertIsNotNone(u)
            self.assertEqual((u["salt"], u["pass_hash"], u["name"]), ("legsalt", "leghash", "古户"),
                             "升级不得动用户凭据数据")
            self.assertEqual(u["cred_version"], 1, "补列后应回填 1")
            n = conn.execute("SELECT content, title FROM notes WHERE id = 'legnote'").fetchone()
            self.assertIsNotNone(n)
            self.assertEqual((n["title"], n["content"]), ("旧笔记", "旧内容"), "笔记数据必须存活")
            s = conn.execute("SELECT * FROM sessions WHERE user_id = 'legacyuser'").fetchone()
            self.assertIsNotNone(s)
            self.assertIsNotNone(s["token_hash"], "存量会话必须回填 token_hash")
            self.assertEqual(s["token_hash"], main._sha_secret("legacy-session-token"))
            self.assertNotEqual(s["token"], "legacy-session-token", "明文 token 应被占位值替换")
            self.assertTrue(s["sid"], "sid 应回填")
            p = conn.execute("SELECT * FROM personal_tokens WHERE id = 'legpat'").fetchone()
            self.assertEqual(p["pass_stamp"], main._pat_cred_stamp("legsalt", "leghash"),
                             "PAT pass_stamp 应按当前凭据回填")
            idx = conn.execute("SELECT 1 FROM sqlite_master WHERE type='index'"
                               " AND name='idx_sessions_token_hash'").fetchone()
            self.assertIsNotNone(idx, "token_hash 唯一索引应已创建")
            ver = conn.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()
            self.assertIsNotNone(ver, "app_meta 应记录 schema_version")
            self.assertEqual(int(ver[0]), main.DB_SCHEMA_VERSION, "版本应递进到当前值")
        finally:
            self._drop_legacy(conn, tmp)

    def test_02_legacy_crashed_token_hash_backfill_recovers(self):
        """D6-001：列已建、回填未跑（迁移窗口崩溃残留）→ 旧判据「列不存在才跑」永久跳过；
        新实现按数据状态重跑，NULL 行回填 + 唯一索引补建。"""
        conn, tmp = self._init_legacy(sessions_token_hash_column=True)
        try:
            s = conn.execute("SELECT * FROM sessions WHERE user_id = 'legacyuser'").fetchone()
            self.assertIsNotNone(s["token_hash"], "崩溃残留的 NULL token_hash 必须被补跑回填")
            self.assertEqual(s["token_hash"], main._sha_secret("legacy-session-token"))
            idx = conn.execute("SELECT 1 FROM sqlite_master WHERE type='index'"
                               " AND name='idx_sessions_token_hash'").fetchone()
            self.assertIsNotNone(idx, "唯一索引必须补建")
        finally:
            self._drop_legacy(conn, tmp)

    def test_03_share_unique_index_blocks_double_token(self):
        """D6-002：shares (note_id,user_id) 唯一索引 + 创建端点并发兜底。"""
        nid = "r7share" + secrets.token_hex(4)
        r = self.client.post("/api/notes/sync", headers=self.H, json={
            "upsertNotes": [{"id": nid, "notebookId": "", "title": "R7分享约束", "content": "x",
                             "tags": [], "createdAt": 1, "updatedAt": 2}]})
        self.assertEqual(r.json()["applied"].get("notes", 0), 1, r.text)
        first = self.client.post(f"/api/notes/{nid}/share", headers=self.H).json()
        self.assertTrue(first.get("token"))
        conn = main.get_db()
        try:
            uid = conn.execute("SELECT user_id FROM shares WHERE token = ?",
                               (first["token"],)).fetchone()[0]
            with self.assertRaises(sqlite3.IntegrityError,
                                   msg="同 (note_id,user_id) 第二个 token 必须被唯一索引拦下"):
                conn.execute("INSERT INTO shares (token, note_id, user_id, created_at)"
                             " VALUES ('r7-dup-token', ?, ?, ?)", (nid, uid, main.now_ms()))
        finally:
            conn.close()
        again = self.client.post(f"/api/notes/{nid}/share", headers=self.H).json()
        self.assertEqual(again.get("token"), first["token"], "重复创建应复用既有 token")
        self.assertTrue(again.get("existing"))
        self.client.post("/api/notes/sync", json={"deleteNoteIds": [nid]}, headers=self.H)

    def test_04_422_log_never_echoes_input(self):
        """D5-001：422 日志此前记 exc.errors() 全量——口令传成 JSON 数字即明文落 server.log。"""
        records = []
        handler = logging.Handler()
        handler.emit = lambda record: records.append(record.getMessage())
        lg = logging.getLogger("jianji")
        lg.addHandler(handler)
        prev_level = lg.level
        lg.setLevel(logging.INFO)
        try:
            r = self.client.post("/api/auth/login", json={"name": "x", "pass": 123456})
            self.assertEqual(r.status_code, 422)
        finally:
            lg.removeHandler(handler)
            lg.setLevel(prev_level)
        self.assertTrue(records, "422 应保留排障日志")
        joined = "\n".join(records)
        self.assertNotIn("123456", joined, "422 日志不得回显输入原值（数字形态口令）")
        self.assertIn("pass", joined, "字段路径仍应在（排障可用）")

    def test_05_import_nonzip_resident_cap(self):
        """D7-010：非 zip 单文件（docx/pdf/enex）必须整读进内存——50MB 驻留闸兜底。"""
        blob = b"0" * (50 * 1024 * 1024 + 1)
        r = self.client.post("/api/import/preview?filename=big-r7.pdf", data=blob, headers=self.H)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("50MB", r.json()["detail"])

    def test_06_ocr_uses_bounded_executor(self):
        """D7-001 源码闸：OCR 不得再每附件裸开线程（对齐 B4 源码闸形态）。"""
        src = inspect.getsource(main)
        self.assertNotIn("Thread(target=_ocr_async", src, "OCR 不得裸开线程")
        self.assertIn("_OCR_EXECUTOR.submit(_ocr_async", src, "OCR 应走有界线程池")


class TestZZZZZY6_AgentOps(unittest.TestCase):
    """Round44 AI 动手：提案执行/撤销治理（不调模型，直打 apply/revert 端点）。
    钉死：非法 op 拒绝、他人笔记不可动（归属闸）、坏批整体原子回滚、
    前状态入 agent_ops 日志且整批撤销还原（标签/正文/回收站）。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": admin.json()["token"]}
        r = cls.client.post("/api/tokens", json={"name": "ag"}, headers=cls.H)
        cls.P = {"X-Access-Token": r.json()["token"]}
        # 本类不依赖宿主 config.yaml（CI 上没有这个文件）：显式把对话上游配到就绪，
        # 否则 test_06 过 /api/ai/agent 的 _chat_ready 闸会 400。本地开发机有真实
        # config.yaml（含用户 Key）会掩盖这一点——2026-11-01 CI 首跑实抓。类结束还原。
        cls._saved_cfg = {k: main.AI_CFG.get(k) for k in ("api_key", "base_url", "model")}
        main.AI_CFG["api_key"] = "agent-stub-key"
        main.AI_CFG.pop("base_url", None)

    @classmethod
    def tearDownClass(cls):
        for k, v in cls._saved_cfg.items():
            if v is None:
                main.AI_CFG.pop(k, None)
            else:
                main.AI_CFG[k] = v

    def _seed(self, nid, title, tags=(), content="初始正文", nb="ag-nb"):
        self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": nb, "name": "测试本", "createdAt": 1}],
            "upsertNotes": [{"id": nid, "notebookId": nb, "title": title, "content": content,
                             "tags": list(tags), "createdAt": 1, "updatedAt": 10}]},
            headers=self.H)

    def _note(self, nid):
        r = self.client.get(f"/api/open/v1/notes/{nid}", headers=self.P)
        return r.json().get("note") if r.status_code == 200 else None

    def test_01_tag_apply_and_revert_roundtrip(self):
        self._seed("ag-1", "评审", tags=["a"])
        r = self.client.post("/api/ai/agent/apply", headers=self.H, json={
            "actions": [{"op": "tag", "noteIds": ["ag-1"], "add": ["b"], "remove": ["a"]}]})
        self.assertEqual(r.status_code, 200)
        batch = r.json()["batchId"]
        self.assertEqual(self._note("ag-1")["tags"], ["b"])
        rv = self.client.post("/api/ai/agent/revert", headers=self.H, json={"batchId": batch})
        self.assertEqual(rv.status_code, 200)
        self.assertEqual(self._note("ag-1")["tags"], ["a"], "撤销后标签必须回到前状态")
        again = self.client.post("/api/ai/agent/revert", headers=self.H, json={"batchId": batch})
        self.assertEqual(again.status_code, 404, "同一批只能撤销一次")

    def test_02_content_replace_snapshots_and_revert(self):
        self._seed("ag-2", "正文篇", content="初始正文")
        r = self.client.post("/api/ai/agent/apply", headers=self.H, json={
            "actions": [{"op": "content", "noteId": "ag-2", "content": "AI 重写后的正文"}]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self._note("ag-2")["content"], "AI 重写后的正文")
        rv = self.client.post("/api/ai/agent/revert", headers=self.H,
                              json={"batchId": r.json()["batchId"]})
        self.assertEqual(rv.status_code, 200)
        self.assertEqual(self._note("ag-2")["content"], "初始正文", "撤销后正文必须还原")

    def test_03_trash_then_revert_restores(self):
        self._seed("ag-3", "待删篇")
        r = self.client.post("/api/ai/agent/apply", headers=self.H, json={
            "actions": [{"op": "trash", "noteIds": ["ag-3"]}]})
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(self._note("ag-3"), "trash 后存活接口必须查不到（进回收站）")
        rv = self.client.post("/api/ai/agent/revert", headers=self.H,
                              json={"batchId": r.json()["batchId"]})
        self.assertEqual(rv.status_code, 200)
        self.assertIsNotNone(self._note("ag-3"), "撤销后笔记必须回到库里")

    def test_04_foreign_note_rejected(self):
        self.client.post("/api/auth/register", json={"name": "ag-user2", "pass": "pass1234"},
                         headers=self.H)
        login = self.client.post("/api/auth/login", json={"name": "ag-user2", "pass": "pass1234"})
        h2 = {"X-Auth-Token": login.json()["token"]}
        self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [{"id": "ag-nb2", "name": "别人的", "createdAt": 1}],
            "upsertNotes": [{"id": "ag-foreign", "notebookId": "ag-nb2", "title": "他人的",
                             "content": "私有", "tags": [], "createdAt": 1, "updatedAt": 10}]},
            headers=h2)
        r = self.client.post("/api/ai/agent/apply", headers=self.H, json={
            "actions": [{"op": "trash", "noteIds": ["ag-foreign"]}]})
        self.assertEqual(r.status_code, 400, "他人笔记必须被归属闸拦下")
        p2 = {"X-Access-Token": self.client.post("/api/tokens", json={"name": "ag2"},
                                                 headers=h2).json()["token"]}
        alive = self.client.get("/api/open/v1/notes/ag-foreign", headers=p2)
        self.assertEqual(alive.status_code, 200, "被拦截的批次不得改动任何数据")

    def test_05_bad_batch_is_atomic(self):
        self._seed("ag-5", "原子篇", tags=["keep"])
        r = self.client.post("/api/ai/agent/apply", headers=self.H, json={
            "actions": [{"op": "tag", "noteIds": ["ag-5"], "add": ["tmp"]},
                        {"op": "hack", "noteIds": ["ag-5"]}]})
        self.assertEqual(r.status_code, 400, "含非法 op 的批次必须整体拒绝")
        self.assertEqual(self._note("ag-5")["tags"], ["keep"], "事务原子性：合法那条也不得生效")

    def test_06_tool_loop_progress_and_final(self):
        """Round44-2 工具循环：模型第一轮 search、第二轮收尾；SSE 先 progress 后 final；
        编造 id 的提案被服务端静默剔除，真实 id 正常返回。"""
        from unittest.mock import patch

        self._seed("ag-loop", "循环篇", tags=["工作"])
        scripted = [
            {"choices": [{"message": {"content": json.dumps(
                {"tool": "search", "query": "工作"}, ensure_ascii=False)}}]},
            {"choices": [{"message": {"content": json.dumps(
                {"reply": "找到了", "actions": [
                    {"op": "tag", "noteIds": ["ag-loop"], "add": ["重点"]},
                    {"op": "tag", "noteIds": ["fabricated"], "add": ["假"]},
                ]}, ensure_ascii=False)}}]},
        ]

        class QueuedOpener:
            def __init__(self, q):
                self.q = q

            def open(self, req, timeout=None):
                item = self.q.pop(0)

                class R:
                    def __enter__(self):
                        return self

                    def __exit__(self, *a):
                        return False

                    def read(self):
                        return json.dumps(item).encode("utf-8")
                return R()

        opener = QueuedOpener(scripted)
        with patch.object(main, "_urllib_opener", lambda url: opener):
            # SSE 流式响应：hold_open 模拟客户端全程在线（首包后不发 disconnect）
            r = self.client.post("/api/ai/agent", headers=self.H,
                                 json={"question": "给工作笔记加重点标签"}, hold_open=True)
        self.assertEqual(r.status_code, 200)
        events = [json.loads(l[5:]) for l in r.text.splitlines() if l.startswith("data:")]
        kinds = [e["type"] for e in events]
        self.assertEqual(kinds, ["progress", "final"], "先 progress 后 final")
        self.assertEqual(events[0]["note"], "检索「工作」")
        final = events[1]
        self.assertEqual(final["reply"], "找到了")
        self.assertEqual(len(final["actions"]), 1, "编造 id 的提案必须被剔除")
        self.assertEqual(final["actions"][0]["noteIds"], ["ag-loop"])

    def test_08_read_outline_section_protocol(self):
        """Round47：read 工具 outline→section 两级导航（Joplin 同思路，token 效率）。
        覆盖：大纲提取（跳代码块内 # 行）、按节精读、越界/畸形 section 安全报错、
        无大纲笔记回落提示、默认读向后兼容不变。"""
        self._seed("ag-long", "长文", content=(
            "开头段落。\n\n# 第一章\n第一章正文，共一段。\n\n# 第二章\n"
            "第二章正文。\n```python\n# 这是代码块里的注释，不是标题\n```\n"
            "第二章续。\n\n## 小节\n二级标题内容。"))
        uid = self.client.get("/api/me", headers=self.H).json()["user"]["id"]
        conn = main.get_db()
        try:
            # 大纲：两个一级标题 + 一个二级标题（代码块内 # 行必须被跳过；全级别入大纲）
            o = main._agent_tool_exec(conn, uid, {"tool": "read", "noteId": "ag-long", "mode": "outline"})
            self.assertEqual([x["title"] for x in o["outline"]], ["第一章", "第二章", "小节"])
            self.assertEqual([x["section"] for x in o["outline"]], [1, 2, 3])
            self.assertEqual([x["level"] for x in o["outline"]], [1, 1, 2])
            self.assertTrue(all(x["chars"] > 0 for x in o["outline"]))
            self.assertTrue(o["head"].startswith("开头段落"))
            self.assertIsInstance(o["totalChars"], int)
            self.assertGreater(o["totalChars"], 50)
            # 按节精读：第 1 节 = 第一章标题行到第二章之前
            s1 = main._agent_tool_exec(conn, uid, {"tool": "read", "noteId": "ag-long", "section": 1})
            self.assertEqual(s1["heading"], "第一章")
            self.assertTrue(s1["content"].startswith("# 第一章"))
            self.assertNotIn("第二章正文", s1["content"])
            # 第 2 节应包含续写（到下一标题前截止），不含第一章内容
            s2 = main._agent_tool_exec(conn, uid, {"tool": "read", "noteId": "ag-long", "section": 2})
            self.assertEqual(s2["heading"], "第二章")
            self.assertIn("第二章续", s2["content"])
            self.assertNotIn("第一章正文", s2["content"])
            # 第 3 节 = 二级标题「小节」到文末
            s3 = main._agent_tool_exec(conn, uid, {"tool": "read", "noteId": "ag-long", "section": 3})
            self.assertEqual(s3["heading"], "小节")
            self.assertTrue(s3["content"].startswith("## 小节"))
            # 越界与畸形：安全报错，不抛异常
            for bad in (0, 99, "abc"):
                e = main._agent_tool_exec(conn, uid, {"tool": "read", "noteId": "ag-long", "section": bad})
                self.assertIn("error", e)
            # 无大纲笔记：section 请求给回落提示
            self._seed("ag-plain", "无标题")
            e = main._agent_tool_exec(conn, uid, {"tool": "read", "noteId": "ag-plain", "section": 1})
            self.assertIn("没有标题大纲", e["error"])
            o2 = main._agent_tool_exec(conn, uid, {"tool": "read", "noteId": "ag-plain", "mode": "outline"})
            self.assertEqual(o2["outline"], [])
            # 默认读向后兼容：仍回 tags + 前 2000 字
            d = main._agent_tool_exec(conn, uid, {"tool": "read", "noteId": "ag-long"})
            self.assertIn("tags", d)
            self.assertTrue(d["content"].startswith("开头段落"))
        finally:
            conn.close()

    def test_09_create_with_sources(self):
        """Round49：create 带来源——服务端按真实标题在文末附来源链接（对标 Heptabase 带引用建卡）。
        钉死：编造/重复 id 剔除、含特殊字符的标题退化为纯文本、两趟校验幂等不重复追加、
        执行后双链已建、无来源时正文原样。"""
        self._seed("ag-src-a", "来源甲", content="甲的内容")
        self._seed("ag-src-b", "来源乙#带井号", content="乙的内容")
        uid = self.client.get("/api/me", headers=self.H).json()["user"]["id"]
        conn = main.get_db()
        try:
            a = main._agent_validate_action({
                "op": "create", "title": "汇总", "content": "正文内容。",
                "sourceNoteIds": ["ag-src-a", "fabricated", "ag-src-b", "ag-src-a"]}, conn, uid)
            self.assertEqual(a["sourceNoteIds"], ["ag-src-a", "ag-src-b"], "编造与重复 id 必须剔除、保序")
            self.assertTrue(a["content"].startswith("正文内容。\n\n---\n来源\n"), "正文后空一行再接来源块: " + repr(a["content"]))
            self.assertIn("1. [[来源甲]]", a["content"])
            self.assertIn("2. 来源乙#带井号", a["content"], "含 # 的标题不成链")
            self.assertNotIn("[[来源乙", a["content"])
            self.assertNotIn("fabricated", a["content"])
            # 两趟校验（提案 → 执行）幂等：不重复追加
            a2 = main._agent_validate_action(a, conn, uid)
            self.assertEqual(a2["content"], a["content"])
            # 两趟之间来源改了名：整块按最新标题重接，旧名不残留
            conn.execute("UPDATE notes SET title = '来源甲改' WHERE id = 'ag-src-a'")
            conn.commit()
            a3 = main._agent_validate_action(a, conn, uid)
            self.assertIn("1. [[来源甲改]]", a3["content"])
            self.assertNotIn("来源甲]]", a3["content"])
            self.assertEqual(a3["content"].count("---\n来源"), 1, "来源块只能有一份")
            # 执行后双链已建：只有成链的那条进 links（纯文本来源不成链）
            r = self.client.post("/api/ai/agent/apply", headers=self.H, json={"actions": [a3]})
            self.assertEqual(r.status_code, 200, r.text)
            linked = conn.execute(
                "SELECT l.target_title FROM links l JOIN notes n ON n.id = l.note_id"
                " WHERE n.user_id = ? AND n.title = '汇总'", (uid,)).fetchall()
            self.assertEqual([x["target_title"] for x in linked], ["来源甲改"])
            # 没带来源：正文原样返回（不凭空加来源块）
            plain = main._agent_validate_action({"op": "create", "title": "无源", "content": "纯正文"}, conn, uid)
            self.assertEqual(plain["content"], "纯正文")
            self.assertNotIn("sourceNoteIds", plain)
        finally:
            conn.close()

    def test_10_create_sources_flow_through_ask(self):
        """Round49：提问阶段（/api/ai/agent）产出的提案已带来源块与过滤后的 sourceNoteIds——
        提案卡上看到的就是最终落库的正文。"""
        self._seed("ag-flow-src", "流程来源", content="内容")
        scripted = [{"choices": [{"message": {"content": json.dumps(
            {"reply": "已整理", "actions": [
                {"op": "create", "title": "流程汇总", "content": "整理后的正文。",
                 "sourceNoteIds": ["ag-flow-src", "nope"]}]}, ensure_ascii=False)}}]}]

        class QueuedOpener:
            def open(self, req, timeout=None):
                item = scripted.pop(0)

                class R:
                    def __enter__(self):
                        return self

                    def __exit__(self, *a):
                        return False

                    def read(self):
                        return json.dumps(item).encode("utf-8")
                return R()

        from unittest.mock import patch
        with patch.object(main, "_urllib_opener", lambda url: QueuedOpener()):
            r = self.client.post("/api/ai/agent", headers=self.H, json={"question": "新建一篇汇总"}, hold_open=True)
        self.assertEqual(r.status_code, 200, r.text)
        final = next(e for e in (json.loads(l[5:]) for l in r.text.splitlines() if l.startswith("data:"))
                     if e.get("type") == "final")
        act = final["actions"][0]
        self.assertEqual(act["sourceNoteIds"], ["ag-flow-src"])
        self.assertTrue(act["content"].endswith("1. [[流程来源]]"), act["content"])

    def test_07_per_user_daily_limit(self):
        """Round44：按用户每日上限——未设者跟随全局，设了按单独的算（用户拍板语义）。
        覆盖：解析器优先级（覆盖/全局/0=不限）+ 端点显式 null 清除覆盖 + 列表带回。"""
        self.client.post("/api/auth/register", json={"name": "ag-user3", "pass": "pass1234"},
                         headers=self.H)
        login = self.client.post("/api/auth/login", json={"name": "ag-user3", "pass": "pass1234"})
        h3 = {"X-Auth-Token": login.json()["token"]}
        uid3 = self.client.get("/api/me", headers=h3).json()["user"]["id"]
        saved = dict(main.AI_CFG)
        main.AI_CFG["daily_limit_per_user"] = 2  # 全局临时调 2
        conn = main.get_db()
        try:
            # 未设覆盖 → 跟全局
            self.assertEqual(main._ai_effective_limit(conn, uid3), 2)
            # 设单独 1 → 按单独的算，第二次调用即 429
            r = self.client.put(f"/api/users/{uid3}", headers=self.H, json={"aiDailyLimit": 1})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(main._ai_effective_limit(conn, uid3), 1)
            main._ai_count_usage(conn, uid3)
            with self.assertRaises(main.HTTPException) as cm:
                main._ai_count_usage(conn, uid3)
            self.assertEqual(cm.exception.status_code, 429)
            # 0 = 不限
            self.client.put(f"/api/users/{uid3}", headers=self.H, json={"aiDailyLimit": 0})
            for _ in range(6):
                main._ai_count_usage(conn, uid3)
            # 显式 null = 清除覆盖回跟随全局
            self.client.put(f"/api/users/{uid3}", headers=self.H, json={"aiDailyLimit": None})
            self.assertEqual(main._ai_effective_limit(conn, uid3), 2)
            # 列表带回覆盖值（清除后为 null）
            users = self.client.get("/api/users", headers=self.H).json()["users"]
            me3 = next(u for u in users if u["id"] == uid3)
            self.assertIsNone(me3["aiDailyLimit"])
        finally:
            main.AI_CFG.clear()
            main.AI_CFG.update(saved)
            conn.close()


class TestZZZZZY7_PersonalAi(unittest.TestCase):
    """Round45：每用户个人 AI 服务（自带 Key）。钉死：保存/回显语义（Key 只回掩码、
    留空=不修改）、收口函数优先级（个人完整 > 全局；不完整/mode=global 回落全局）、
    全局未配时 configured 反映个人就绪、非法 mode/协议拒绝。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        # 注册已收归管理员（961c8d3）：先有 admin 会话，再由 admin 代建普通用户
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": admin.json()["token"]}
        cls.client.post("/api/auth/register", json={"name": "pa-user", "pass": "pass1234"}, headers=cls.H)
        login = cls.client.post("/api/auth/login", json={"name": "pa-user", "pass": "pass1234"})
        cls.U = {"X-Auth-Token": login.json()["token"]}
        cls.uid = cls.client.get("/api/me", headers=cls.U).json()["user"]["id"]

    def tearDown(self):
        conn = main.get_db()
        try:
            conn.execute("UPDATE ai_prefs SET chat_mode=NULL, chat_base_url=NULL, "
                         "chat_api_key=NULL, chat_model=NULL WHERE user_id=?", (self.uid,))
            conn.commit()
        finally:
            conn.close()

    def _public_dns(self):
        """密闭：个人 AI 地址闸会解析主机名（2026-11 安全专项自查 #5）——测试不依赖真实 DNS，
        离线与 CI 上都稳定；被测的只是「解析结果过闸」这一步。"""
        import ipaddress
        from unittest.mock import patch
        return patch.object(main, "_resolve_ips", lambda host, port: [ipaddress.ip_address("1.1.1.1")])

    def test_01_put_get_mask_and_key_keep(self):
        secret = "sk-personal-secret-9876"
        with self._public_dns():
            r = self.client.put("/api/ai/personal", headers=self.U, json={
                "mode": "custom", "baseUrl": "https://open.bigmodel.cn/api/paas/v4",
                "apiKey": secret, "model": "glm-5.3-flash"})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d["mode"], "custom")
        self.assertTrue(d["keySet"])
        self.assertNotIn(secret, d["keyMasked"])
        g = self.client.get("/api/ai/personal", headers=self.U).json()
        self.assertNotIn(secret, json.dumps(g))  # Key 明文绝不回传浏览器
        self.assertEqual(g["model"], "glm-5.3-flash")
        self.assertTrue(g["ready"])
        # apiKey 留空 = 不修改（换模型不丢 Key）
        r2 = self.client.put("/api/ai/personal", headers=self.U, json={"model": "glm-5.2"})
        self.assertTrue(r2.json()["keySet"])

    def test_02_resolution_priority_and_fallback(self):
        conn = main.get_db()
        try:
            # 未配置 → 全局
            self.assertIsNone(main._chat_cfg_for(self.uid).get("source"))
            # 个人配置就绪 → 个人优先（免 Key 本地地址也行：_chat_ready 已放行自定义 base_url）
            conn.execute(
                "INSERT INTO ai_prefs (user_id, chat_mode, chat_base_url, chat_api_key, chat_model) "
                "VALUES (?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET chat_mode=excluded.chat_mode, "
                "chat_base_url=excluded.chat_base_url, chat_api_key=excluded.chat_api_key, "
                "chat_model=excluded.chat_model",
                (self.uid, "custom", "http://127.0.0.1:11434", "", "llama3"))
            conn.commit()
            cfg = main._chat_cfg_for(self.uid)
            self.assertEqual(cfg.get("source"), "personal")
            self.assertEqual(cfg["base_url"], "http://127.0.0.1:11434")
            self.assertEqual(cfg["model"], "llama3")
            # 不完整（缺 model）→ 宁可回落全局，不用错
            conn.execute("UPDATE ai_prefs SET chat_model='' WHERE user_id=?", (self.uid,))
            conn.commit()
            self.assertIsNone(main._chat_cfg_for(self.uid).get("source"))
            # mode=global → 回落全局（个人字段保留，前端可随时切回）
            conn.execute("UPDATE ai_prefs SET chat_model='llama3', chat_mode='global' WHERE user_id=?", (self.uid,))
            conn.commit()
            self.assertIsNone(main._chat_cfg_for(self.uid).get("source"))
        finally:
            conn.close()

    def test_03_configured_reflects_personal_when_global_off(self):
        saved = dict(main.AI_CFG)
        try:
            for k in ("api_key", "base_url", "model"):
                main.AI_CFG.pop(k, None)  # 全局未配置态
            with self._public_dns():
                r = self.client.put("/api/ai/personal", headers=self.U, json={
                    "mode": "custom", "baseUrl": "https://api.example.com/v1",
                    "apiKey": "sk-x-123456789", "model": "m1"})
            self.assertEqual(r.status_code, 200, r.text)
            d = self.client.get("/api/ai/config", headers=self.U).json()
            self.assertTrue(d["configured"])
            self.assertEqual(d["source"], "personal")
            self.assertEqual(d["model"], "m1")
        finally:
            main.AI_CFG.clear()
            main.AI_CFG.update(saved)

    def test_04_bad_mode_and_bad_scheme_rejected(self):
        self.assertEqual(self.client.put("/api/ai/personal", headers=self.U,
                                         json={"mode": "magic"}).status_code, 400)
        self.assertEqual(self.client.put("/api/ai/personal", headers=self.U,
                                         json={"baseUrl": "ftp://x"}).status_code, 400)


class TestZZZZZY8_AnthropicAdapter(unittest.TestCase):
    """Round48：Anthropic（Claude）协议适配。钉死：payload 转换（system 提取/角色过滤/
    max_tokens 必填）、非流式响应转换（content 块拼接/usage 映射/OpenAI 形状透传）、
    流式 SSE 翻译（text_delta→delta.content、message_stop→[DONE]、error 事件抛错）、
    全局与个人 protocol 字段的校验与持久化。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": admin.json()["token"]}
        cls.uid = cls.client.get("/api/me", headers=cls.H).json()["user"]["id"]

    def tearDown(self):
        conn = main.get_db()
        try:
            conn.execute("UPDATE ai_prefs SET chat_protocol=NULL WHERE user_id=?", (self.uid,))
            conn.commit()
        finally:
            conn.close()

    def test_01_payload_conversion(self):
        cfg = {"model": "glm-5.3", "max_tokens": 8192}
        p = main._anthropic_payload(cfg, {
            "model": "glm-5.3",
            "messages": [{"role": "system", "content": "你是助手。"},
                         {"role": "user", "content": "你好"},
                         {"role": "assistant", "content": "嗨"},
                         {"role": "system", "content": "补充规则"},
                         {"role": "tool", "content": "不该出现"}],
            "stream": True, "temperature": 0.3, "max_tokens": 2048})
        self.assertEqual(p["system"], "你是助手。\n\n补充规则")
        self.assertEqual([m["role"] for m in p["messages"]], ["user", "assistant"])
        self.assertEqual(p["max_tokens"], 2048)
        self.assertTrue(p["stream"])
        self.assertEqual(p["temperature"], 0.3)
        # max_tokens 缺省时回落 cfg（anthropic 必填）
        p2 = main._anthropic_payload(cfg, {"model": "glm-5.3", "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(p2["max_tokens"], 8192)

    def test_02_nonstream_response_conversion(self):
        raw = json.dumps({"content": [{"type": "text", "text": "第一段"},
                                       {"type": "tool_use", "id": "x"},
                                       {"type": "text", "text": "第二段"}],
                          "usage": {"input_tokens": 12, "output_tokens": 34},
                          "stop_reason": "end_turn"}).encode("utf-8")
        obj = json.loads(main._anthropic_response_to_openai(raw))
        self.assertEqual(obj["choices"][0]["message"]["content"], "第一段第二段")
        self.assertEqual(obj["usage"], {"prompt_tokens": 12, "completion_tokens": 34})
        # OpenAI 形状透传 / 坏 JSON 原样
        openai_raw = json.dumps({"choices": []}).encode("utf-8")
        self.assertEqual(main._anthropic_response_to_openai(openai_raw), openai_raw)
        self.assertEqual(main._anthropic_response_to_openai(b"<html>err</html>"), b"<html>err</html>")

    def test_03_stream_translation(self):
        lines = [
            b'event: message_start\ndata: {"type":"message_start"}\n\n',
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"你好"}}\n\n'.encode("utf-8"),
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"，世界"}}\n\n'.encode("utf-8"),
            b'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":5}}\n\n',
            b'data: {"type":"message_stop"}\n\n',
        ]

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def __iter__(self):
                return iter(lines)

        adapter = main._AnthropicUpstreamAdapter(FakeResp())
        out = [l.decode("utf-8") for l in adapter]
        joined = "".join(out)
        self.assertIn("你好", joined)
        self.assertIn("，世界", joined)  # 逐块出现（分块输出，不要求连续子串）
        self.assertTrue(out[-1].strip().endswith("[DONE]"))
        # error 事件必须抛错（消费方走既有失败路径：退额度+error 事件下发）
        class ErrResp(FakeResp):
            def __iter__(self):
                return iter(['data: {"type":"error","error":{"type":"overloaded","message":"忙"}}\n\n'.encode("utf-8")])
        with self.assertRaises(RuntimeError):
            list(main._AnthropicUpstreamAdapter(ErrResp()))

    def test_04_global_protocol_validation_and_persist(self):
        self.assertEqual(self.client.put("/api/ai/config", headers=self.H,
                                         json={"protocol": "grpc"}).status_code, 400)
        r = self.client.put("/api/ai/config", headers=self.H, json={"protocol": "anthropic"})
        self.assertEqual(r.status_code, 200)
        saved = dict(main.AI_CFG)
        try:
            d = self.client.get("/api/ai/config", headers=self.H).json()
            self.assertEqual(d["protocol"], "anthropic")
        finally:
            main.AI_CFG.clear()
            main.AI_CFG.update(saved)
            # 落盘快照同步还原（协议回到 openai 默认值）
            self.client.put("/api/ai/config", headers=self.H, json={"protocol": "openai"})

    def test_05_personal_protocol_persist(self):
        r = self.client.put("/api/ai/personal", headers=self.H, json={"protocol": "anthropic"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["protocol"], "anthropic")
        g = self.client.get("/api/ai/personal", headers=self.H).json()
        self.assertEqual(g["protocol"], "anthropic")
        self.assertEqual(self.client.put("/api/ai/personal", headers=self.H,
                                         json={"protocol": "ws"}).status_code, 400)


class TestZZZZZY9_OpenTranscribe(unittest.TestCase):
    """Round49：语音转写令牌端点 POST /api/open/v1/transcribe（iOS 快捷指令等无会话客户端）。
    钉死：只认 PAT、无令牌 401、未配置 400 提示、声明类型直通、octet-stream 按文件头识别、
    认不出拒绝、计入本人每日额度；且会话端点 /api/ai/transcribe 不因它接受 PAT。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": admin.json()["token"]}
        r = cls.client.post("/api/tokens", json={"name": "ot"}, headers=cls.H)
        cls.P = {"X-Access-Token": r.json()["token"]}
        cls.uid = cls.client.get("/api/me", headers=cls.H).json()["user"]["id"]

    def _clear_usage(self):
        conn = main.get_db()
        try:
            conn.execute("DELETE FROM ai_usage WHERE user_id = ?", (self.uid,))
            conn.commit()
        finally:
            conn.close()

    def test_01_open_transcribe(self):
        WAV = b"RIFF" + b"\x24\x00\x00\x00" + b"WAVEfmt " + b"\x00" * 16
        saved = dict(main.AI_CFG)
        orig_up = main._transcribe_upstream
        seen = {}

        def fake_upstream(cfg, data, mime):
            seen["mime"] = mime
            return {"text": "快捷指令录音内容"}

        self._clear_usage()
        try:
            # 未配置 → 400 且提示去配置语音服务；无令牌 → 401；会话令牌不能冒充 PAT
            r = self.client.post("/api/open/v1/transcribe", data=WAV,
                                 headers={**self.P, "Content-Type": "audio/wav"})
            self.assertEqual(r.status_code, 400)
            self.assertIn("语音转录", r.json()["detail"])
            self.assertEqual(self.client.post("/api/open/v1/transcribe", data=WAV,
                                              headers={"Content-Type": "audio/wav"}).status_code, 401)
            self.assertEqual(self.client.post("/api/open/v1/transcribe", data=WAV,
                                              headers={**self.H, "Content-Type": "audio/wav"}).status_code, 401)
            main.AI_CFG["audio_api_key"] = "sk-a"
            main.AI_CFG["audio_model"] = "test-model"
            main.AI_CFG["audio_base_url"] = "https://audio.example"
            main._transcribe_upstream = fake_upstream
            # 声明类型正确：直通
            r = self.client.post("/api/open/v1/transcribe", data=WAV, headers={**self.P, "Content-Type": "audio/x-m4a"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["text"], "快捷指令录音内容")
            self.assertEqual(seen["mime"], "audio/x-m4a")
            # 快捷指令常见形态：application/octet-stream → 按文件头认出 WAV
            r = self.client.post("/api/open/v1/transcribe", data=WAV,
                                 headers={**self.P, "Content-Type": "application/octet-stream"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(seen["mime"], "audio/wav")
            # 认不出的字节流 → 400；空音频 → 400
            r = self.client.post("/api/open/v1/transcribe", data=b"not-audio-at-all-xxxx",
                                 headers={**self.P, "Content-Type": "application/octet-stream"})
            self.assertEqual(r.status_code, 400)
            self.assertIn("不支持的音频类型", r.json()["detail"])
            self.assertEqual(self.client.post("/api/open/v1/transcribe", data=b"",
                                              headers={**self.P, "Content-Type": "audio/wav"}).status_code, 400)
            # 成功两次 → 计入本人每日额度两次（与 App 内语音速记共用）
            conn = main.get_db()
            try:
                self.assertEqual(main._ai_quota_used(conn, self.uid), 2)
            finally:
                conn.close()
            # 会话端点不因它接受 PAT（权限面不变）
            r = self.client.post("/api/ai/transcribe", data=WAV, headers={**self.P, "Content-Type": "audio/wav"})
            self.assertEqual(r.status_code, 401)
            # 会话端点也不做文件头识别：octet-stream 仍被拒
            r = self.client.post("/api/ai/transcribe", data=WAV, headers={**self.H, "Content-Type": "application/octet-stream"})
            self.assertEqual(r.status_code, 400)
        finally:
            main._transcribe_upstream = orig_up
            main.AI_CFG.clear()
            main.AI_CFG.update(saved)
            self._clear_usage()

    def test_02_sniff_table(self):
        s = main._audio_mime_sniff
        self.assertEqual(s(b"RIFF\x10\x00\x00\x00WAVEfmt "), "audio/wav")
        self.assertEqual(s(b"RIFF\x10\x00\x00\x00AVI fmt "), "", "RIFF 但不是 WAVE 不算音频")
        self.assertEqual(s(b"OggS\x00\x02"), "audio/ogg")
        self.assertEqual(s(b"\x00\x00\x00\x18ftypM4A "), "audio/mp4")
        self.assertEqual(s(b"ID3\x03\x00"), "audio/mpeg")
        self.assertEqual(s(b"\xff\xfb\x90\x44"), "audio/mpeg")
        self.assertEqual(s(b"\x1a\x45\xdf\xa3"), "audio/webm")
        self.assertEqual(s(b""), "")
        self.assertEqual(s(b"\x89PNG\r\n\x1a\n"), "", "PNG 不是音频")


class TestZZZZZ_McpServer(unittest.TestCase):
    """R7 审计 D4-002：mcp_server.py 此前 137 行 8 个工具零测试。直调工具函数 +
    本地 stub HTTP 服务，钉死：鉴权头、路径编码、限额 clamp、无 token 响亮失败。
    2026-11-30 起工具实现挪到 mcp_tools.py（本地 / 远程接入共用），这里测的是本地接入那条通道
    （HttpApi）：stdio 入口 mcp_server.api_of 每次调用现读模块属性 API / TOKEN。"""

    @classmethod
    def setUpClass(cls):
        import mcp_server
        import mcp_tools
        cls.mcp_tools = mcp_tools
        cls.svc = mcp_server
        cls.tools = mcp_tools.register_tools(mcp_tools.MCPServer("jianji-test"), mcp_server.api_of)
        cls.calls = []
        import http.server as _hs
        import socketserver as _ss

        class H(_hs.BaseHTTPRequestHandler):
            def _respond(self, obj, code=200):
                body = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _capture(self):
                cls.calls.append((self.command, self.path, dict(self.headers),
                                  self.rfile.read(int(self.headers.get("Content-Length") or 0))))

            def do_GET(self):
                self._capture()
                if self.path.startswith("/api/search"):
                    self._respond({"hits": [{"id": "n1", "title": "命中", "snippet": "片段"}]})
                elif "/outline" in self.path:
                    self._respond({"id": "n1", "title": "标题", "totalChars": 900,
                                   "outline": [{"section": 1, "level": 1, "title": "甲", "chars": 400},
                                               {"section": 2, "level": 1, "title": "乙", "chars": 480}],
                                   "head": "开头预览"})
                elif "/revisions" in self.path:
                    self._respond({"items": [{"id": 7, "title": "旧标题", "charLen": 12, "createdAt": 5,
                                              "source": "web", "sourceText": "网页端"}],
                                   "current": {"source": "api", "sourceText": "外部应用"}})
                elif "/notes/missing" in self.path:
                    self._respond({"detail": "笔记不存在"}, 404)
                elif "/notes/" in self.path:
                    if "section=" in self.path:
                        self._respond({"note": {"id": "n1", "title": "标题", "heading": "乙",
                                                "section": 2, "totalChars": 900, "content": "第二节", "tags": ["a"]}})
                    else:
                        self._respond({"note": {"id": "n1", "title": "标题", "content": "正文", "tags": ["a"],
                                                "updatedAt": 9}})
                elif self.path.startswith("/api/open/v1/notes"):
                    self._respond({"items": [{"id": "n1", "title": "标题", "updatedAt": 1}]})
                elif self.path.startswith("/api/open/v1/notebooks"):
                    self._respond({"items": [{"id": "nb", "name": "本", "noteCount": 2}]})
                elif self.path.startswith("/api/open/v1/tags"):
                    self._respond({"items": [{"tag": "t", "count": 3}]})
                else:
                    self._respond({"ok": False, "error": "not found"}, 404)

            def do_POST(self):
                self._capture()
                if self.path.startswith("/denied/"):
                    self._respond({"detail": "该令牌是只读令牌，只能查询和读取"}, 403)
                elif self.path.endswith("/append"):
                    self._respond({"note": {"id": "n1", "updatedAt": 10}})
                elif self.path.endswith("/replace"):
                    self._respond({"note": {"id": "n1", "updatedAt": 11}, "replaced": 2})
                elif self.path.endswith("/revert"):
                    self._respond({"note": {"id": "n1", "title": "旧标题", "updatedAt": 12},
                                   "restored": {"id": 7, "title": "旧标题", "createdAt": 5}})
                else:
                    self._respond({"note": {"id": "new1", "title": "新标题", "updatedAt": 9}})

            def do_PUT(self):
                self._capture()
                if json.loads(cls.calls[-1][-1]).get("expectedUpdatedAt", 9) != 9:
                    self._respond({"detail": "不应转发冲突详情"}, 409)
                    return
                self._respond({"note": {"id": "n1", "updatedAt": 10}})

            def do_DELETE(self):
                self._capture()
                self._respond({"ok": True})

            def log_message(self, *a):
                pass

        srv = _ss.TCPServer(("127.0.0.1", 0), H)
        cls._srv = srv
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        cls.orig = (mcp_server.API, mcp_server.TOKEN)
        mcp_server.API = f"http://127.0.0.1:{srv.server_address[1]}"
        mcp_server.TOKEN = "jk8_r7_test_token"

    @classmethod
    def tearDownClass(cls):
        cls.svc.API, cls.svc.TOKEN = cls.orig
        cls._srv.shutdown()
        cls._srv.server_close()

    def test_01_search_carries_auth_header_and_clamps_limit(self):
        out = json.loads(self.tools["search_notes"]("关键词", limit=999))
        method, path, headers, _ = self.calls[-1]
        self.assertEqual(method, "GET")
        self.assertTrue(path.startswith("/api/search?q="), path)
        self.assertIn("limit=50", path, "limit 应被 clamp 到 50")
        self.assertEqual(headers.get("X-Access-Token"), "jk8_r7_test_token", "必须带 PAT 头")
        self.assertEqual(out[0]["id"], "n1")

    def test_02_note_path_is_url_encoded(self):
        self.tools["get_note"]("a b/c?d")
        _, path, _, _ = self.calls[-1]
        self.assertEqual(path, "/api/open/v1/notes/a%20b%2Fc%3Fd",
                         "note_id 特殊字符必须整体 URL 编码，不得拼出别的路径/查询串")

    def test_03_create_update_delete_roundtrip(self):
        self.tools["create_note"]("标题", "正文", ["t1"])
        method, path, headers, body = self.calls[-1]
        self.assertEqual((method, path), ("POST", "/api/open/v1/notes"))
        payload = json.loads(body)
        self.assertEqual((payload["title"], payload["tags"]), ("标题", ["t1"]))
        self.tools["update_note"]("n1", content="新正文")
        method, path, _, body = self.calls[-1]
        self.assertEqual((method, path), ("PUT", "/api/open/v1/notes/n1"))
        self.assertEqual(json.loads(body), {"content": "新正文"}, "只传需要改的字段")
        self.tools["delete_note"]("n1")
        method, path, _, _ = self.calls[-1]
        self.assertEqual((method, path), ("DELETE", "/api/open/v1/notes/n1"))

    def test_round59_update_version_over_http(self):
        version = json.loads(self.tools["get_note"]("n1"))["updatedAt"]
        self.assertEqual(version, 9)
        result = self.tools["update_note"]("n1", content="新正文", expected_updated_at=version)
        self.assertEqual(json.loads(self.calls[-1][-1]), {"content": "新正文", "expectedUpdatedAt": 9})
        self.assertEqual(json.loads(result)["updatedAt"], 10)
        with self.assertRaises(self.mcp_tools.ToolError) as cm:
            self.tools["update_note"]("n1", content="旧稿", expected_updated_at=0)
        self.assertEqual(json.loads(self.calls[-1][-1])["expectedUpdatedAt"], 0)
        self.assertRegex(str(cm.exception), "409.*get_note.*合并")
        self.assertNotIn("不应转发冲突详情", str(cm.exception))

    def test_04_round44_new_tools(self):
        """Round44 三新工具：notes_by_notebook（notebook_id 过滤+clamp）、
        tag_note（增量加/删标签，去重保序）、append_to_note（空行分隔文末追加）。
        Round54 起 append_to_note 改为服务端一步追加（POST /append）——不再读全文后整篇写回。"""
        mod = self.tools
        out = json.loads(mod["notes_by_notebook"]("nb 44", limit=999))
        path = [p for m, p, h, b in self.calls if "notebook_id=" in p][-1]
        self.assertIn("notebook_id=nb%2044", path, "notebook_id 须 URL 编码")
        self.assertIn("limit=100", path, "limit 应被 clamp 到 100")
        self.assertEqual(out[0]["id"], "n1")
        self.calls.clear()
        out = json.loads(mod["tag_note"]("n1", add_tags=["b", "a"], remove_tags=["x"]))
        put = [b for m, p, h, b in self.calls if m == "PUT"][-1]
        self.assertEqual(json.loads(put), {"tags": ["a", "b"]}, "读现有组→增删→去重保序整组写回")
        self.assertEqual(out["tags"], ["a", "b"])
        self.calls.clear()
        out = json.loads(mod["append_to_note"]("n1", "追加内容"))
        self.assertEqual([(m, p, json.loads(b)) for m, p, h, b in self.calls],
                         [("POST", "/api/open/v1/notes/n1/append", {"text": "追加内容"})],
                         "一步追加：只有一次 POST，不先读全文、不走整篇写回")
        self.assertEqual(out, {"id": "n1", "updatedAt": 10})

    def test_05_outline_section_navigation(self):
        """Round48：get_note_outline（大纲）+ get_note(section=N)（按节精读）——
        外部 agent 长笔记先目录后选段，token 效率对齐内部 agent（Round47 同款）。"""
        mod = self.tools
        out = json.loads(mod["get_note_outline"]("n1"))
        path = [p for m, p, h, b in self.calls if m == "GET"][-1]
        self.assertTrue(path.endswith("/outline"), "大纲工具应打 /outline 端点")
        self.assertEqual([o["title"] for o in out["outline"]], ["甲", "乙"])
        self.calls.clear()
        out = json.loads(mod["get_note"]("n1", section=2))
        path = [p for m, p, h, b in self.calls if m == "GET"][-1]
        self.assertIn("section=2", path, "按节读应带 section 查询参数")
        self.assertEqual(out["section"], 2)

    def test_06_missing_token_fails_loudly(self):
        """没配令牌：模型要读到「未配置 JIANJI_TOKEN」的原话（ToolError），
        而不是被 SDK 当成意外崩溃、只回一句笼统的执行失败。"""
        saved = self.svc.TOKEN
        self.svc.TOKEN = ""
        try:
            with self.assertRaises(self.mcp_tools.ToolError) as cm:
                self.tools["list_notes"]()
        finally:
            self.svc.TOKEN = saved
        self.assertIn("JIANJI_TOKEN", str(cm.exception))

    def test_07_backend_errors_reach_the_model(self):
        """后端的 4xx 原话交给模型去纠正（ToolError）；连不上要明说是连不上。"""
        import socket
        import gc
        import warnings
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            with self.assertRaises(self.mcp_tools.ToolError) as cm:
                self.tools["get_note"]("missing")
            self.assertIn("笔记不存在", str(cm.exception))
            cm = None  # 放开对异常链的引用后强制回收：错误响应若没关，这里会冒 ResourceWarning
            gc.collect()
        self.assertEqual([str(w.message) for w in caught], [], "错误响应也是一条打开的连接：读完就关，不等垃圾回收")
        self.calls.clear()
        saved = self.svc.API
        with socket.socket() as probe:  # 找一个确定没人监听的端口
            probe.bind(("127.0.0.1", 0))
            closed = probe.getsockname()[1]
        self.svc.API = f"http://127.0.0.1:{closed}"
        try:
            with self.assertRaises(self.mcp_tools.ToolError) as cm:
                self.tools["list_notes"]()
        finally:
            self.svc.API = saved
        self.assertIn("连不上简记服务", str(cm.exception))

    def test_08_stdio_entry_exposes_the_canonical_tool_set(self):
        """本地接入入口（mcp_server.server）注册的工具 = mcp_tools.TOOL_NAMES：
        远程 /mcp 与本地 stdio 共用这一份，清单漂移在这里先红。"""
        import asyncio
        listed = asyncio.run(self.svc.server.list_tools())
        self.assertEqual([t.name for t in listed], list(self.mcp_tools.TOOL_NAMES))
        self.assertEqual(sorted(self.tools), sorted(self.mcp_tools.TOOL_NAMES))

    def test_09_round54_local_channel(self):
        """Round54：只改一段 / 历史版本 / 回到上一版在本地接入通道（HttpApi）上的请求形态。
        只读令牌的拒绝发生在简记服务端（403），这条通道不在本地另判——这里钉住它的原话能到模型。"""
        mod = self.tools
        self.calls.clear()
        out = json.loads(mod["replace_in_note"]("a/b", "旧 一段", "新\n一段", replace_all=True))
        method, path, headers, body = self.calls[-1]
        self.assertEqual((method, path), ("POST", "/api/open/v1/notes/a%2Fb/replace"), "note_id 仍整体 URL 编码")
        self.assertEqual(json.loads(body), {"oldText": "旧 一段", "newText": "新\n一段", "replaceAll": True})
        self.assertEqual(out, {"id": "n1", "replaced": 2, "updatedAt": 11})
        out = json.loads(mod["list_note_versions"]("n1"))
        self.assertEqual(self.calls[-1][:2], ("GET", "/api/open/v1/notes/n1/revisions"))
        self.assertEqual(out, [{"id": 7, "title": "旧标题", "charLen": 12, "createdAt": 5, "source": "网页端"}])
        out = json.loads(mod["revert_note"]("n1"))
        method, path, _, body = self.calls[-1]
        self.assertEqual((method, json.loads(body)), ("POST", {"revisionId": None}), "不传版本号 = 回到上一版")
        self.assertEqual(out, {"id": "n1", "title": "旧标题", "restoredRevisionId": 7, "restoredAt": 5})
        mod["revert_note"]("n1", revision_id=7)
        self.assertEqual(json.loads(self.calls[-1][3]), {"revisionId": 7})
        # 服务端拒绝（只读令牌的 403）原话交给模型
        import mcp_server as entry
        saved = entry.API
        entry.API = f"http://127.0.0.1:{self._srv.server_address[1]}/denied"
        try:
            with self.assertRaises(self.mcp_tools.ToolError) as cm:
                mod["replace_in_note"]("n1", "a", "b")
        finally:
            entry.API = saved
        self.assertIn("403", str(cm.exception))


class _McpRpc:
    """远程 MCP 测试的公共件：按 JSON-RPC 调 /mcp。每个请求都带 lifespan——SDK 的会话管理器
    只在应用启动流程里启动（mcp_http.attach）。老流程（握手 + 会话）与新修订版（2026-07-28）都有。"""

    INIT = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}
    MODERN = "2026-07-28"

    def _rpc(self, method, params=None, headers=None, rid=1, path="/mcp", **kw):
        body = {"jsonrpc": "2.0", "method": method}
        if rid is not None:
            body["id"] = rid
        if params is not None:
            body["params"] = params
        kw.setdefault("lifespan", True)
        return self.c.request("POST", path, json=body, headers=headers, **kw)

    def _call(self, name, args, bearer):
        r = self._rpc("tools/call", {"name": name, "arguments": args}, headers=bearer, rid=7)
        res = r.json().get("result", {}) if r.status_code == 200 else {}
        return r, res, (res.get("content") or [{}])[0].get("text", "")

    def _modern(self, method, bearer, params=None, rid=1):
        """新修订版（2026-07-28）：没有握手，方法与版本写在请求头，每个请求自带信封（params._meta）。"""
        headers = dict(bearer, **{"MCP-Protocol-Version": self.MODERN, "Mcp-Method": method})
        params = dict(params or {})
        named = {"tools/call": "name", "prompts/get": "name", "resources/read": "uri"}.get(method)
        if named:  # 带名字的方法，请求头里的名字必须与正文一致
            headers["Mcp-Name"] = params[named]
        params["_meta"] = {"io.modelcontextprotocol/protocolVersion": self.MODERN,
                           "io.modelcontextprotocol/clientCapabilities": {}}
        return self._rpc(method, params, headers=headers, rid=rid)

    @staticmethod
    def _bearer(token):
        return {"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream"}


class TestRound53_RemoteMcp(_McpRpc, unittest.TestCase):
    """2026-11-30 远程 MCP：MCP 客户端直接连 POST /mcp（官方 SDK 进程内，无状态 + JSON）。
    令牌鉴权与开放 API 走同一个校验（main._user_from_token），工具与本地接入同一份实现（mcp_tools.py）。
    每个请求都带 lifespan=True：SDK 的会话管理器只在应用启动流程里启动（mcp_http.attach）。"""

    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(main.app)
        if ADMIN_H:
            # 整套运行：复用 TestAuth.test_02 建好的管理员会话，**不要再登录一次**。每用户并发会话有上限
            # （SESSION_MAX_PER_USER=10，登录时按最近使用淘汰），全套跑到本类时管理员的会话正好满额——
            # 这里多登录一次会把共享的 ADMIN_H 挤掉，后面 TestW / TestZ* 的 setUpClass 就当不了管理员
            # （2026-11-30 实测：全量回归 6 个类在 setUpClass 报 KeyError: 'token'）。
            cls.admin_h = ADMIN_H
            return
        # 单独跑本类时（整套运行不会走到这里）：自建管理员会话
        admin = cls.c.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.c.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.c.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.admin_h = {"X-Auth-Token": admin.json()["token"]}

    def _user(self, name):
        """建用户并签发个人令牌，返回 (会话头, 令牌明文, Bearer 请求头)。"""
        r = self.c.post("/api/auth/register", json={"name": name, "pass": "pass1234"}, headers=self.admin_h)
        self.assertEqual(r.status_code, 200, f"建用户 {name} 失败：{r.text[:160]}")
        tok = self.c.post("/api/auth/login", json={"name": name, "pass": "pass1234"}).json()["token"]
        h = {"X-Auth-Token": tok}
        pat = self.c.post("/api/tokens", json={"name": "mcp53"}, headers=h).json()["token"]
        return h, pat, {"Authorization": "Bearer " + pat, "Accept": "application/json, text/event-stream"}

    def _seed(self, h, tag):
        """两篇笔记：一篇公开、一篇「不参与 AI」（外部应用读不到）。"""
        r = self.c.post("/api/notes/sync", headers=h, json={
            "upsertNotebooks": [{"id": f"nb-{tag}", "name": "MCP 本", "createdAt": 1}],
            "upsertNotes": [
                {"id": f"pub-{tag}", "notebookId": f"nb-{tag}", "title": "公开笔记", "tags": [tag],
                 "content": "# 甲\n\n正文甲\n\n# 乙\n\n正文乙", "createdAt": 1, "updatedAt": 2},
                {"id": f"sec-{tag}", "notebookId": f"nb-{tag}", "title": "私密笔记", "tags": [],
                 "content": "外部不该读到", "createdAt": 1, "updatedAt": 2, "aiExcluded": True},
            ]})
        self.assertEqual(r.status_code, 200, r.text[:200])

    def test_01_token_required_and_disabled_user(self):
        h, pat, bearer = self._user("mcp53-a")
        r = self._rpc("initialize", self.INIT, headers={"Accept": "application/json"})
        self.assertEqual(r.status_code, 401, "没有令牌不能进 /mcp")
        self.assertIn("Bearer", r.headers.get("www-authenticate", ""), "401 要带标准的 Bearer 质询头")
        self.assertEqual(self._rpc("initialize", self.INIT, headers={"Authorization": "Bearer jk8_wrong"})
                         .status_code, 401)
        r = self._rpc("initialize", self.INIT, headers=bearer)
        self.assertEqual(r.status_code, 200, r.text[:200])
        info = r.json()["result"]["serverInfo"]
        self.assertEqual((info["name"], info["version"]), ("jianji", main.APP_VERSION))
        self.assertIn("application/json", r.headers.get("content-type", ""), "无状态 + JSON，不走 SSE 流")
        uid = self.c.get("/api/me", headers=h).json()["user"]["id"]
        conn = main.get_db()
        conn.execute("UPDATE users SET status = 'disabled' WHERE id = ?", (uid,))
        conn.commit()
        conn.close()
        try:
            self.assertEqual(self._rpc("tools/list", headers=bearer).status_code, 403, "禁用用户令牌随之失效")
        finally:
            conn = main.get_db()
            conn.execute("UPDATE users SET status = 'active' WHERE id = ?", (uid,))
            conn.commit()
            conn.close()
        self.assertEqual(self._rpc("tools/list", headers=bearer).status_code, 200, "重新启用自动恢复")

    def test_02_tool_catalog(self):
        import mcp_tools
        _, _, bearer = self._user("mcp53-b")
        tools = self._rpc("tools/list", headers=bearer).json()["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], list(mcp_tools.TOOL_NAMES))
        for t in tools:
            self.assertNotIn("ctx", t["inputSchema"].get("properties", {}), f"{t['name']}：Context 参数不能暴露给客户端")
        by = {t["name"]: t for t in tools}
        self.assertEqual(by["get_note"]["inputSchema"]["properties"]["section"]["anyOf"][1]["type"], "null")
        self.assertTrue(by["list_notes"]["annotations"]["readOnlyHint"], "读工具标只读，客户端免确认")
        self.assertIs(by["update_note"]["annotations"]["destructiveHint"], False, "改笔记先留历史版本，不算破坏性更新")
        self.assertNotIn("destructiveHint", by["delete_note"].get("annotations") or {},
                         "删除不加注解：按 SDK 默认（破坏性）让客户端弹确认")
        self.assertTrue(by["get_note"]["description"].strip(), "工具说明来自函数文档串")

    def test_03_roundtrip_and_ai_excluded_notes(self):
        h, _, bearer = self._user("mcp53-c")
        self._seed(h, "c")
        r, res, text = self._call("create_note", {"title": "MCP 建的", "content": "来自 MCP", "tags": ["mcp"]}, bearer)
        self.assertIsNot(res.get("isError"), True, text)
        nid = json.loads(text)["id"]
        _, _, text = self._call("list_notes", {"limit": 50}, bearer)
        ids = [n["id"] for n in json.loads(text)]
        self.assertIn("pub-c", ids, "本人的笔记能列出")
        self.assertNotIn("sec-c", ids, "「不参与 AI」的笔记不列出")
        _, _, text = self._call("get_note", {"note_id": "pub-c", "section": 2}, bearer)
        self.assertEqual(json.loads(text)["heading"], "乙", "按大纲节号精读")
        _, _, text = self._call("get_note_outline", {"note_id": "pub-c"}, bearer)
        self.assertEqual([o["title"] for o in json.loads(text)["outline"]], ["甲", "乙"])
        r, res, text = self._call("get_note", {"note_id": "sec-c"}, bearer)
        self.assertIs(res.get("isError"), True, "「不参与 AI」的笔记按不存在处理，不暴露「有但读不了」")
        self.assertIn("笔记不存在", text)
        _, _, text = self._call("search_notes", {"query": "外部不该读到"}, bearer)
        self.assertEqual(json.loads(text), [], "搜索同样搜不到")
        _, _, text = self._call("tag_note", {"note_id": nid, "add_tags": ["新标签"]}, bearer)
        self.assertEqual(json.loads(text)["tags"], ["mcp", "新标签"])
        self._call("append_to_note", {"note_id": nid, "text": "追加一行"}, bearer)
        _, _, text = self._call("get_note", {"note_id": nid}, bearer)
        self.assertEqual(json.loads(text)["content"], "来自 MCP\n\n追加一行")
        for tool in ("list_notebooks", "notes_by_notebook", "list_tags"):
            r, res, text = self._call(tool, {"notebook_id": "nb-c"} if tool == "notes_by_notebook" else {}, bearer)
            self.assertIsNot(res.get("isError"), True, f"{tool}: {text[:120]}")
        _, res, _ = self._call("delete_note", {"note_id": nid}, bearer)
        self.assertIsNot(res.get("isError"), True)
        _, _, text = self._call("restore_note", {"note_id": nid}, bearer)
        self.assertEqual(json.loads(text)["id"], nid, "误删可即时撤销")

    def test_04_users_are_isolated(self):
        h_a, _, bearer_a = self._user("mcp53-d")
        self._seed(h_a, "d")
        _, _, bearer_b = self._user("mcp53-e")
        for tool, args in (("get_note", {"note_id": "pub-d"}), ("update_note", {"note_id": "pub-d", "title": "改掉"}),
                           ("delete_note", {"note_id": "pub-d"}), ("restore_note", {"note_id": "pub-d"})):
            _, res, text = self._call(tool, args, bearer_b)
            self.assertIs(res.get("isError"), True, f"别人的令牌不能 {tool} 我的笔记")
            if tool != "restore_note":  # 恢复的回包是「回收站中没有这篇笔记」——同样不暴露这篇笔记存在
                self.assertIn("笔记不存在", text)
        _, _, text = self._call("list_notes", {"limit": 50}, bearer_b)
        self.assertNotIn("pub-d", [n["id"] for n in json.loads(text)])
        _, _, text = self._call("search_notes", {"query": "正文甲"}, bearer_b)
        self.assertEqual(json.loads(text), [], "搜索只在自己的笔记里")

    def test_05_transport_details(self):
        import asyncio
        import mcp_server
        h, pat, bearer = self._user("mcp53-f")
        self.assertEqual(self._rpc("tools/list", path="/mcp/", headers=bearer).status_code, 200,
                         "地址带不带尾斜杠都能用（不能靠 POST 不跟随的 307）")
        # MCP 规范要求客户端声明 Accept（什么类型都不声明回 406）；两种令牌写法都验
        self.assertEqual(self._rpc("tools/list", headers={"X-Access-Token": pat}).status_code, 406,
                         "不带 Accept 头回 406（规范要求客户端声明能接受的类型）")
        self.assertEqual(self._rpc("tools/list", headers={"X-Access-Token": pat, "Accept": "application/json"}).status_code,
                         200, "旧写法 X-Access-Token 照样认；只接受 JSON 的客户端也可用")
        for method in ("GET", "DELETE", "PUT"):
            r = self.c.request(method, "/mcp", headers=bearer, lifespan=True)
            self.assertEqual(r.status_code, 405, f"{method} /mcp 应回 405")
            self.assertEqual(r.headers.get("allow"), "POST")
        r = self._rpc("tools/list", headers=bearer, lifespan=False)
        self.assertEqual(r.status_code, 503, "启动流程没执行时给明确的 503，而不是 500")
        # 只带登录会话、不带令牌：/mcp 不认 cookie
        cookie = self.c.post("/api/auth/login", json={"name": "mcp53-f", "pass": "pass1234"}).headers["set-cookie"]
        self.assertEqual(self._rpc("tools/list", headers={"Cookie": cookie.split(";")[0]}).status_code, 401,
                         "/mcp 只认个人令牌，带着登录会话也不放行")
        r = self._rpc("tools/list", headers=dict(bearer, **{"MCP-Protocol-Version": "2025-06-18"}))
        self.assertEqual(r.status_code, 200)
        r = self._rpc("notifications/initialized", rid=None, headers=bearer)
        self.assertEqual(r.status_code, 202, "通知回 202 无正文")
        # 无状态模式下 SDK 每个请求收尾都打一行 INFO「Terminating session: None」（它的正常收尾，不是故障）：
        # 自托管用户翻日志会被吓到，mcp_http.attach 静音的只有这一条，其余日志照常
        import logging
        import mcp_http
        with self.assertNoLogs("mcp.server.streamable_http", level="INFO"):
            self.assertEqual(self._rpc("tools/list", headers=bearer).status_code, 200)
        quiet = mcp_http._QuietStatelessTermination()

        def rec(level, msg, *args):
            return logging.LogRecord("mcp.server.streamable_http", level, __file__, 1, msg, args, None)

        self.assertFalse(quiet.filter(rec(logging.INFO, "Terminating session: %s", None)), "无状态的那一行被静音")
        self.assertTrue(quiet.filter(rec(logging.INFO, "Terminating session: %s", "abc")), "真有会话的终止照常记")
        self.assertTrue(quiet.filter(rec(logging.WARNING, "Error handling POST request")), "其它日志不受影响")
        # 本地接入入口与远程端点暴露同一份工具清单
        stdio_names = [t.name for t in asyncio.run(mcp_server.server.list_tools())]
        remote_names = [t["name"] for t in self._rpc("tools/list", headers=bearer).json()["result"]["tools"]]
        self.assertEqual(stdio_names, remote_names)

    def test_06_errors_reach_the_model_without_internals(self):
        h, _, bearer = self._user("mcp53-g")
        self._seed(h, "g")
        r, res, text = self._call("no_such_tool", {}, bearer)
        self.assertIs(res.get("isError"), True, "未知工具是可读错误，不是传输层崩溃")
        _, res, text = self._call("get_note", {"note_id": "pub-g", "section": "abc"}, bearer)
        self.assertIs(res.get("isError"), True, "参数类型不对由 schema 校验拦下")
        _, res, text = self._call("update_note", {"note_id": "pub-g", "notebook_id": "no-such-nb"}, bearer)
        self.assertIn("目标笔记本不存在", text, "后端原话交给模型")
        from unittest.mock import patch
        with patch.object(main, "open_tags", side_effect=RuntimeError("secret-internal-detail")):
            _, res, text = self._call("list_tags", {}, bearer)
        self.assertIs(res.get("isError"), True)
        self.assertNotIn("secret-internal-detail", text, "意外异常的细节只留在服务端日志")

    def test_07_open_api_accepts_bearer(self):
        """令牌取值点收口（AGENTS 12）：开放 API 与 /mcp 都认 Authorization: Bearer，旧头照旧。
        Bearer 刻意不是 CSRF 豁免（反向代理可能给所有请求注入该头）：带登录 cookie 的写操作仍要 CSRF 头。"""
        h, pat, bearer = self._user("mcp53-h")
        self._seed(h, "h")
        self.assertEqual(self.c.get("/api/open/v1/notes", headers={"Authorization": "Bearer " + pat}).status_code, 200)
        self.assertEqual(self.c.get("/api/open/v1/notes", headers={"X-Access-Token": pat}).status_code, 200)
        self.assertEqual(self.c.get("/api/open/v1/notes", headers={"Authorization": "Bearer   "}).status_code, 401)
        self.assertEqual(self.c.get("/api/open/v1/notes", headers={"Authorization": "Basic abc"}).status_code, 401,
                         "非 Bearer 的 Authorization 原样忽略")
        r = self.c.post("/api/open/v1/notes", json={"title": "Bearer 建的"},
                        headers={"Authorization": "Bearer " + pat})
        self.assertEqual(r.status_code, 200, r.text[:160])
        r = self.c.get("/api/search", params={"q": "正文甲"}, headers={"Authorization": "Bearer " + pat})
        self.assertEqual([x["id"] for x in r.json()["hits"]], ["pub-h"], "搜索认 Bearer，且读不到「不参与 AI」的笔记")
        cookie = self.c.post("/api/auth/login", json={"name": "mcp53-h", "pass": "pass1234"}).headers["set-cookie"]
        both = {"Authorization": "Bearer " + pat, "Cookie": cookie.split(";")[0]}
        r = self.c.post("/api/open/v1/notes", json={"title": "带 cookie 无 CSRF 头"}, headers=both)
        self.assertEqual(r.status_code, 403, "Bearer 不豁免 CSRF")
        r = self.c.post("/api/open/v1/notes", json={"title": "带 cookie 带 CSRF 头"},
                        headers=dict(both, **{"X-Jianji-CSRF": "1"}))
        self.assertEqual(r.status_code, 200, r.text[:160])

    def test_08_wiring_guards(self):
        """规则 12 守卫：/mcp 的两条路由端点必须是令牌鉴权层，且令牌取值 / 用户校验就是 main 的那两个函数；
        未带令牌的请求在读请求体之前就被拒绝。新增第 7 个带令牌的入口时若绕开这里，先红。"""
        import asyncio
        from starlette.datastructures import Headers
        import mcp_http
        routes = {r.path: r for r in main.app.routes if getattr(r, "path", "") in ("/mcp", "/mcp/")}
        self.assertEqual(sorted(routes), ["/mcp", "/mcp/"], "/mcp 与带尾斜杠的地址都要登记")
        for path, route in routes.items():
            self.assertIsInstance(route.endpoint, mcp_http.McpTokenGuard, f"{path} 端点必须是令牌鉴权层")
            self.assertIs(route.endpoint.token_from_headers, main._access_token_from_headers)
            self.assertIs(route.endpoint.user_from_token, main._user_from_token)
        take = main._access_token_from_headers  # 入参是 Starlette Headers（头名大小写不敏感）
        self.assertEqual(take(Headers({"Authorization": "Bearer jk8_a"})), "jk8_a")
        self.assertEqual(take(Headers({"authorization": "bearer   jk8_b  "})), "jk8_b",
                         "scheme 不分大小写、令牌两侧空白去掉")
        self.assertEqual(take(Headers({"X-Access-Token": " jk8_c "})), "jk8_c")
        self.assertEqual(take(Headers({"Authorization": "Bearer jk8_a", "X-Access-Token": "jk8_c"})), "jk8_a",
                         "Bearer 优先")
        self.assertEqual(take(Headers({"Authorization": "Basic abc", "X-Access-Token": "jk8_c"})), "jk8_c")
        self.assertEqual(take(Headers({})), "")
        # 鉴权层直测：令牌无效时不读请求体、不转交 SDK
        seen = {"receive": 0, "app": 0}

        def reject(token):
            raise main.HTTPException(status_code=401, detail="令牌无效或已删除")

        async def receive():
            seen["receive"] += 1
            return {"type": "http.request", "body": b"x" * 100000, "more_body": False}

        async def app(scope, receive, send):
            seen["app"] += 1

        out = []

        async def send(message):
            out.append(message)

        scope = {"type": "http", "method": "POST", "path": "/mcp", "headers": [(b"content-length", b"100000")]}
        asyncio.run(mcp_http.McpTokenGuard(app, take, reject, lambda: True)(scope, receive, send))
        self.assertEqual(seen, {"receive": 0, "app": 0}, "未带令牌：请求体一个字节都不读")
        self.assertEqual(out[0]["status"], 401)
        self.assertEqual(dict((k.decode(), v.decode()) for k, v in out[0]["headers"])["www-authenticate"],
                         'Bearer realm="jianji"')


class TestZZZZZZZ_A30_OpenMoveRestore(unittest.TestCase):
    """2026-10-03 AI 批 A1+A2：①语义召回命中带 hitType=语义（前端徽章可区分融合结果）
    ②开放 API 更新支持 notebookId 移动笔记本 ③PAT 回收站恢复端点（与 open_delete 对称，
    与会话侧同一 _trash_restore 单一数据源）。反证基线：AI 只能改内容不能归档；
    delete 后 PAT 无恢复通道，误删只能等 30 天或去应用里点。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": admin.json()["token"]}
        r = cls.client.post("/api/tokens", json={"name": "a30"}, headers=cls.H)
        cls.P = {"X-Access-Token": r.json()["token"]}

    def test_01_semantic_hits_carry_yuyi_badge(self):
        """A1：语义召回命中必须带 hitType=语义——融合模式的可见性（Joplin 3.7 模式）。"""
        r = self.client.post("/api/open/v1/notes",
                             json={"title": "A1语义源", "content": "向量占位内容"}, headers=self.P)
        self.assertEqual(r.status_code, 200)
        nid = r.json()["note"]["id"]
        conn = main.get_db()
        try:
            row = conn.execute("SELECT * FROM notes WHERE id = ?", (nid,)).fetchone()
        finally:
            conn.close()
        real_cfg, real_search = main._embed_configured, main._semantic_search
        main._embed_configured = lambda: True
        main._semantic_search = lambda conn, uid, q, limit, exclude, for_ai=False: [(0.99, row)]
        try:
            d = self.client.get("/api/search",
                                params={"q": "完全不同的字面词组"}, headers=self.H).json()
        finally:
            main._embed_configured, main._semantic_search = real_cfg, real_search
        hit = next(h for h in d["hits"] if h["id"] == nid)
        self.assertEqual(hit["hitType"], "语义", "语义召回必须打标，否则与全文命中不可区分")

    def test_02_open_update_moves_notebook(self):
        r = self.client.post("/api/notes/sync", headers=self.H, json={
            "upsertNotebooks": [{"id": "a2nb", "name": "A2目标本", "createdAt": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.post("/api/open/v1/notes",
                             json={"title": "A2移动源", "content": "m"}, headers=self.P)
        self.assertEqual(r.status_code, 200)
        nid = r.json()["note"]["id"]
        r = self.client.put("/api/open/v1/notes/" + nid, json={"notebookId": "a2nb"}, headers=self.P)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["note"]["notebookId"], "a2nb", "notebookId 移动必须生效")
        # 历史版本不得因纯移动产生（移动不算内容变更）
        conn = main.get_db()
        try:
            revs = conn.execute("SELECT COUNT(*) AS c FROM note_revisions WHERE note_id = ?", (nid,)).fetchone()["c"]
        finally:
            conn.close()
        self.assertEqual(revs, 0, "纯移动笔记本不应写版本快照")
        # 目标笔记本不存在 → 400
        r = self.client.put("/api/open/v1/notes/" + nid, json={"notebookId": "不存在"}, headers=self.P)
        self.assertEqual(r.status_code, 400)
        self.assertIn("目标笔记本", r.json().get("detail", ""))

    def test_03_open_restore_roundtrip_and_fallback(self):
        r = self.client.post("/api/open/v1/notes",
                             json={"title": "A2恢复源", "content": "r"}, headers=self.P)
        nid = r.json()["note"]["id"]
        # 删（进回收站）→ 列表不可见 → 恢复 → 内容完好、笔记本归位
        self.assertEqual(self.client.delete("/api/open/v1/notes/" + nid, headers=self.P).status_code, 200)
        self.assertEqual(self.client.get("/api/open/v1/notes/" + nid, headers=self.P).status_code, 404)
        r = self.client.post("/api/open/v1/notes/" + nid + "/restore", headers=self.P)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["note"]["title"], "A2恢复源")
        self.assertEqual(self.client.get("/api/open/v1/notes/" + nid, headers=self.P).status_code, 200)
        # 不在回收站的笔记再恢复 → 404
        self.assertEqual(self.client.post("/api/open/v1/notes/" + nid + "/restore", headers=self.P).status_code, 404)

    def test_04_restore_notebook_deleted_falls_back_to_first(self):
        """原笔记本已删：恢复自动归入第一个笔记本（_trash_restore 兜底语义）。"""
        self.client.post("/api/notes/sync", headers=self.H, json={
            "upsertNotebooks": [{"id": "a2nbgone", "name": "A2将删本", "createdAt": 2}]})
        r = self.client.post("/api/open/v1/notes",
                             json={"title": "A2孤儿", "content": "o", "notebookId": "a2nbgone"}, headers=self.P)
        nid = r.json()["note"]["id"]
        self.client.delete("/api/open/v1/notes/" + nid, headers=self.P)
        # 笔记本删除走 sync 通道（deleteNotebookIds）：删本连带其下存活笔记软删
        r = self.client.post("/api/notes/sync", headers=self.H, json={"deleteNotebookIds": ["a2nbgone"]})
        self.assertEqual(r.status_code, 200, r.text)
        conn = main.get_db()
        try:
            gone = conn.execute("SELECT id FROM notebooks WHERE id = 'a2nbgone'").fetchone()
        finally:
            conn.close()
        self.assertIsNone(gone, "前提：目标笔记本必须已删除（否则本测试没测到兜底分支）")
        r = self.client.post("/api/open/v1/notes/" + nid + "/restore", headers=self.P)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotEqual(r.json()["note"]["notebookId"], "a2nbgone", "不得恢复进已删笔记本")

    def test_05_cross_user_restore_denied(self):
        """user_id 守卫：别家的回收站笔记不可借 PAT 恢复（对齐 R6 审计口径）。"""
        self.client.post("/api/auth/register", json={"name": "A2邻居", "pass": "pass1234"}, headers=self.H)
        login = self.client.post("/api/auth/login", json={"name": "A2邻居", "pass": "pass1234"})
        nh = {"X-Auth-Token": login.json()["token"]}
        # 邻居建自己的令牌、写一篇并删除进回收站
        r = self.client.post("/api/tokens", json={"name": "a2n"}, headers=nh)
        np = {"X-Access-Token": r.json()["token"]}
        r = self.client.post("/api/open/v1/notes",
                             json={"title": "邻居回收站", "content": "y"}, headers=np)
        nid = r.json()["note"]["id"]
        self.client.delete("/api/open/v1/notes/" + nid, headers=np)
        # 周可的 PAT 恢复邻居的回收站笔记 → 404（user_id 守卫）
        self.assertEqual(self.client.post("/api/open/v1/notes/" + nid + "/restore", headers=self.P).status_code, 404)

    def test_06_open_outline_and_section(self):
        """Round48：开放 API 大纲/分节读——MCP 外部 agent 与内部 agent（Round47）同能力。
        钉死：outline 端点结构（节号/字数/预览）、section 越界 400、section 内容边界。"""
        r = self.client.post("/api/open/v1/notes", headers=self.P, json={
            "title": "导航笔记", "content": "开头。\n\n# 一\n甲的内容。\n\n# 二\n乙的内容。"})
        self.assertEqual(r.status_code, 200)
        nid = r.json()["note"]["id"]
        o = self.client.get(f"/api/open/v1/notes/{nid}/outline", headers=self.P).json()
        self.assertEqual([x["title"] for x in o["outline"]], ["一", "二"])
        self.assertEqual([x["section"] for x in o["outline"]], [1, 2])
        self.assertTrue(o["head"].startswith("开头。"))
        s = self.client.get(f"/api/open/v1/notes/{nid}", params={"section": 2}, headers=self.P).json()
        self.assertEqual(s["note"]["heading"], "二")
        self.assertIn("乙的内容", s["note"]["content"])
        self.assertNotIn("甲的内容", s["note"]["content"])
        self.assertEqual(self.client.get(f"/api/open/v1/notes/{nid}",
                                         params={"section": 9}, headers=self.P).status_code, 400)
        # 无大纲笔记的 section 请求同样 400 并说明
        r2 = self.client.post("/api/open/v1/notes", headers=self.P,
                              json={"title": "没大纲", "content": "纯文本"})
        self.assertEqual(self.client.get(f"/api/open/v1/notes/{r2.json()['note']['id']}",
                                         params={"section": 1}, headers=self.P).status_code, 400)


class TestZZZZZZZB_Round36_AiAuth(unittest.TestCase):
    """2026-10-05 Round36：按用户 AI 授权——users.ai_enabled 列 + 管理员开关 +
    四个 AI 端点 403 门 + /api/me·login 载荷 aiEnabled（前端据此联动空态）。
    管理员恒放行；日限额管「能用多少」，本开关管「允许谁用」，两者正交。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": admin.json()["token"]}

    def _register(self, name):
        r = self.client.post("/api/auth/register", json={"name": name, "pass": "pass1234"}, headers=self.H)
        self.assertEqual(r.status_code, 200, r.text)
        login = self.client.post("/api/auth/login", json={"name": name, "pass": "pass1234"})
        return {"X-Auth-Token": login.json()["token"]}

    def test_01_register_defaults_enabled_and_me_carries_flag(self):
        h = self._register("R36默认开")
        me = self.client.get("/api/me", headers=h).json()["user"]
        self.assertIs(me["aiEnabled"], True, "新注册用户默认开通 AI（aiEnabled 必须下发）")

    def test_02_admin_toggle_persists_and_audits(self):
        self._register("R36被关的人")
        login = self.client.post("/api/auth/login", json={"name": "R36被关的人", "pass": "pass1234"})
        uid = login.json()["user"]["id"]
        r = self.client.put("/api/users/" + uid, json={"aiEnabled": False}, headers=self.H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIs(r.json()["user"]["aiEnabled"], False, "开关必须持久化并回显")
        me = self.client.get("/api/users", headers=self.H).json()["users"]
        row = next(u for u in me if u["id"] == uid)
        self.assertIs(row["aiEnabled"], False, "admin 用户列表必须带 aiEnabled")
        # 审计留痕（与 rename/reset 同型）
        audit = self.client.get("/api/audit", params={"action": "user.ai_toggle"}, headers=self.H)
        if audit.status_code == 200:
            items = audit.json().get("items") or audit.json().get("logs") or []
            self.assertTrue(any("R36被关的人" in json.dumps(i, ensure_ascii=False) for i in items),
                            "user.ai_toggle 必须进审计日志")
        # 恢复开通（避免影响其他用例）
        self.client.put("/api/users/" + uid, json={"aiEnabled": True}, headers=self.H)

    def test_03_non_admin_cannot_toggle(self):
        h = self._register("R36想自助开关")
        login = self.client.post("/api/auth/login", json={"name": "R36想自助开关", "pass": "pass1234"})
        uid = login.json()["user"]["id"]
        r = self.client.put("/api/users/" + uid, json={"aiEnabled": False}, headers=h)
        self.assertEqual(r.status_code, 403, "AI 开关仅管理员可调")

    def test_04_disabled_user_ai_chat_returns_403(self):
        self._register("R36关AI提问")
        login = self.client.post("/api/auth/login", json={"name": "R36关AI提问", "pass": "pass1234"})
        uid = login.json()["user"]["id"]
        h = {"X-Auth-Token": login.json()["token"]}
        self.client.put("/api/users/" + uid, json={"aiEnabled": False}, headers=self.H)
        r = self.client.post("/api/ai/chat", json={"q": "在吗"}, headers=h)
        self.assertEqual(r.status_code, 403, "未开通用户 AI 问答必须 403（管理员未为你开通 AI）")
        self.assertIn("开通", r.json()["detail"])
        # 重开 → 403 解除（门随开关即时生效）
        self.client.put("/api/users/" + uid, json={"aiEnabled": True}, headers=self.H)
        r2 = self.client.post("/api/ai/chat", json={"q": "在吗"}, headers=h)
        self.assertNotEqual(r2.status_code, 403, "重开后 403 必须解除")

    def test_05_admin_bypasses_own_disabled_flag(self):
        """管理员恒放行：即使 ai_enabled 被误置 0，admin 调 AI 也不得 403。"""
        conn = main.get_db()
        try:
            conn.execute("UPDATE users SET ai_enabled = 0 WHERE role = 'admin'")
            conn.commit()
        finally:
            conn.close()
        try:
            r = self.client.post("/api/ai/chat", json={"q": "管理员还在吗"}, headers=self.H)
            self.assertNotEqual(r.status_code, 403, "管理员必须恒放行（_ai_user_allowed 短路）")
        finally:
            conn = main.get_db()
            try:
                conn.execute("UPDATE users SET ai_enabled = 1 WHERE role = 'admin'")
                conn.commit()
            finally:
                conn.close()

    def test_06_ai_assist_disabled_user_403(self):
        self._register("R36关AI助手")
        login = self.client.post("/api/auth/login", json={"name": "R36关AI助手", "pass": "pass1234"})
        uid = login.json()["user"]["id"]
        h = {"X-Auth-Token": login.json()["token"]}
        self.client.put("/api/users/" + uid, json={"aiEnabled": False}, headers=self.H)
        # 造一篇笔记供 assist 引用（content ≥ 最短长度，触发路径只看门不看效果）
        r = self.client.post("/api/notes/sync", headers=h, json={
            "upsertNotebooks": [{"id": "r36nb", "name": "R36本", "createdAt": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.post("/api/notes/sync", headers=h, json={
            "upsertNotes": [{"id": "r36n", "notebookId": "r36nb", "title": "R36笔记",
                             "content": "内容" * 60, "tags": [], "createdAt": 1, "updatedAt": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.post("/api/ai/assist", json={"noteId": "r36n"}, headers=h)
        self.assertEqual(r.status_code, 403, "未开通用户 AI 助手必须 403")


class TestZZZZZZZC_SecurityFix2026_11(unittest.TestCase):
    """2026-11 安全专项自查修复的回归守卫（编号对应 KB 报告 jianji-security-audit-2026-11）。
    覆盖：#1 动手模式额度用尽不泄漏并发槽、#3 导入放大闸、#5 个人 AI 上游地址闸、
    #8 未登记来源的伪造 X-Forwarded-For 不能轮换登录锁定、#9 未登录大请求体读前即拒，
    以及低危清理（分享密码每令牌总闸、改密失败限流、问答长度上限、SSE 查询串令牌退役、
    彻底删除连带清分享）。同类不重复的条目在各自原有的测试类里：#6 → test_update_download、
    #7 与回收站恢复 → TestZ3_Phase2、XFF 取值 → TestZZZZ_R6_Fixes、Secure 位 → TestM1。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        if admin.status_code != 200:
            cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
            admin = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
        cls.H = {"X-Auth-Token": admin.json()["token"]}
        # 密闭：不依赖宿主 config.yaml（本类会走 /api/ai/agent 与 /api/ai/chat 的就绪闸）
        cls._saved_cfg = {k: main.AI_CFG.get(k) for k in ("api_key", "base_url", "model")}
        main.AI_CFG["api_key"] = "secfix-stub-key"
        main.AI_CFG.pop("base_url", None)

    @classmethod
    def tearDownClass(cls):
        for k, v in cls._saved_cfg.items():
            if v is None:
                main.AI_CFG.pop(k, None)
            else:
                main.AI_CFG[k] = v

    def _user(self, name, password="pass1234"):
        """管理员代建普通用户并登录，返回 (鉴权头, 用户 id)。"""
        self.client.post("/api/auth/register", json={"name": name, "pass": password}, headers=self.H)
        tok = self.client.post("/api/auth/login", json={"name": name, "pass": password}).json()["token"]
        h = {"X-Auth-Token": tok}
        return h, self.client.get("/api/me", headers=h).json()["user"]["id"]

    def _sql(self, statements):
        conn = main.get_db()
        try:
            for sql, args in statements:
                conn.execute(sql, args)
            conn.commit()
        finally:
            conn.close()

    # ---------- #1 AI 动手模式：额度用尽 ----------
    def test_01_agent_quota_exhausted_returns_429_and_keeps_slots(self):
        hq, uid = self._user("sec-quota")
        # 当日额度 1 次、且已用完（直接落账，等价于「用户今天已经用过一次」）
        self._sql([("INSERT INTO ai_prefs (user_id, daily_limit) VALUES (?, 1)"
                    " ON CONFLICT(user_id) DO UPDATE SET daily_limit = 1", (uid,)),
                   ("INSERT INTO ai_usage (user_id, day, count) VALUES (?,?,1)"
                    " ON CONFLICT(user_id, day) DO UPDATE SET count = 1", (uid, main._ai_today()))])
        before = main._AI_SEM._value
        for i in range(main.AI_MAX_CONCURRENT + 4):
            r = self.client.post("/api/ai/agent", headers=hq, json={"question": "帮我整理一下"})
            self.assertEqual(r.status_code, 429,
                             f"第 {i + 1} 次超额调用必须如实回 429（修复前是 500）：{r.text[:120]}")
        self.assertEqual(main._AI_SEM._value, before,
                         "超额调用一次都不能泄漏并发槽（修复前每次漏一个，漏满后全站 AI 持续「繁忙」）")
        # 行为验证：额度充足的管理员此刻仍能正常使用动手模式（修复前第 9 次起所有人 429）
        self.client.post("/api/notes/sync", headers=self.H, json={
            "upsertNotebooks": [{"id": "sec-nb", "name": "安全测试本", "createdAt": 1}],
            "upsertNotes": [{"id": "sec-a1", "notebookId": "sec-nb", "title": "顺手一记", "content": "今天把安全自查的修复都做完了。",
                             "tags": [], "createdAt": 1, "updatedAt": 10}]})
        final = {"choices": [{"message": {"content": json.dumps(
            {"reply": "处理好了", "actions": []}, ensure_ascii=False)}}]}

        class Opener:
            def open(self, req, timeout=None):
                class R:
                    def __enter__(self):
                        return self

                    def __exit__(self, *a):
                        return False

                    def read(self):
                        return json.dumps(final).encode("utf-8")
                return R()

        from unittest.mock import patch
        with patch.object(main, "_urllib_opener", lambda url: Opener()):
            r = self.client.post("/api/ai/agent", headers=self.H, json={"question": "整理我的笔记"},
                                 hold_open=True)
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(main._AI_SEM._value, before, "正常调用结束后槽位必须如数归还")

    # ---------- #9 未登录请求在读体前拒绝 ----------
    def test_02_unauthenticated_big_body_rejected_before_read(self):
        from unittest.mock import patch
        from starlette.requests import Request
        calls = {"n": 0}
        orig = Request.body

        async def spy(self):
            calls["n"] += 1
            return await orig(self)

        big = {"upsertNotebooks": [{"id": "x-nb", "name": "本", "createdAt": 1}],
               "upsertNotes": [{"id": "x", "notebookId": "x-nb", "title": "t", "content": "测" * 20000,
                                "tags": [], "createdAt": 1, "updatedAt": 2}]}
        with patch.object(Request, "body", spy):
            r = self.client.post("/api/notes/sync", json=big)
        self.assertEqual(r.status_code, 401)
        self.assertEqual(calls["n"], 0, "未登录的大请求体必须在读取之前被拒绝（修复前先整包解析再 401）")
        calls["n"] = 0
        with patch.object(Request, "body", spy):
            r = self.client.post("/api/open/v1/notes", json={"title": "x", "content": "测" * 20000})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(calls["n"], 0, "令牌通道同理")
        # 已登录的大请求体照常处理：鉴权先行只拦未登录，不是请求体上限
        h, _ = self._user("sec-body")
        big["upsertNotebooks"][0]["id"] = "sec-body-nb"
        big["upsertNotes"][0]["notebookId"] = "sec-body-nb"
        r = self.client.post("/api/notes/sync", headers=h, json=big)
        self.assertEqual(r.status_code, 200, r.text[:200])

    def test_03_preauth_registry_matches_real_auth_dependencies(self):
        """规则 12 守卫：全仓「凭请求头/cookie 判身份」的依赖必须全部登记在鉴权先行名单里。
        新写第四个鉴权依赖而没登记 → 这里先红。"""
        src = (BACKEND / "main.py").read_text(encoding="utf-8")
        # 探针函数里的 Depends(auth) 是运行时套用名单内依赖的转发点，不算新增依赖
        used = set(re.findall(r"Depends\(\s*(?!auth\b)([A-Za-z_][A-Za-z0-9_]*)", src))
        self.assertEqual(used, set(main._PREAUTH_DEPENDENCY_NAMES),
                         "新增了鉴权依赖？必须同步登记 main._PREAUTH_DEPENDENCY_NAMES（否则其端点的"
                         "未登录大请求体又会被先解析）")
        seen = set()
        for route in main.app.routes:
            if not isinstance(route, main.APIRoute):
                continue
            hit = {getattr(d.call, "__name__", "") for d in route.dependant.dependencies} & used
            if hit:
                self.assertIsInstance(route, main._AuthBeforeBodyRoute, f"{route.path} 未走鉴权先行路由类")
                seen |= hit
        self.assertEqual(seen, used, "三种鉴权依赖都应有端点在用（名单不应有死条目）")

    # ---------- #8 伪造来源不能轮换登录锁定 ----------
    def _clear_login_attempts(self):
        self._sql([("DELETE FROM login_attempts WHERE client_ip = '127.0.0.1'", ()),
                   ("DELETE FROM login_attempts WHERE name = 'sec-xff'", ())])

    def test_04_forged_xff_cannot_rotate_login_lock_from_unregistered_loopback(self):
        self.client.post("/api/auth/register", json={"name": "sec-xff", "pass": "pass1234"}, headers=self.H)
        self._clear_login_attempts()   # 本类最后运行：清掉前面用例留在同一来源上的失败计数
        saved = main.CFG["trusted_proxy"]
        try:
            # 默认配置（trusted_proxy 留空）：本机来源自带的 XFF 一概不采信——每次换一个伪造
            # 地址也全都算在同一个来源上，错满阈值即锁定
            main.CFG["trusted_proxy"] = ""
            for i in range(main.LOCK_MAX_TRUSTED - 1):   # 第 20 次起即锁定（429）
                r = self.client.post("/api/auth/login", json={"name": "sec-xff", "pass": "wrong-pass"},
                                     headers={"X-Forwarded-For": f"198.51.100.{i + 1}"})
                self.assertEqual(r.status_code, 401, f"第 {i + 1} 次错误口令应 401：{r.status_code}")
            for i in range(6):   # 每次都换一个全新地址：修复前永远 401、永不锁定
                r = self.client.post("/api/auth/login", json={"name": "sec-xff", "pass": "wrong-pass"},
                                     headers={"X-Forwarded-For": f"198.51.100.{200 + i}"})
                self.assertEqual(r.status_code, 429, "伪造新的来源地址也必须已经被锁定")
            self._clear_login_attempts()
            # 管理员显式登记了同机反代：XFF 重新生效，按真实来源分别计（原行为保留，只是改成显式）
            main.CFG["trusted_proxy"] = "127.0.0.1"
            for i in range(40):
                r = self.client.post("/api/auth/login", json={"name": "sec-xff", "pass": "wrong-pass"},
                                     headers={"X-Forwarded-For": f"198.51.100.{i + 1}"})
                self.assertEqual(r.status_code, 401, "已登记的反代按真实来源分别计数")
        finally:
            main.CFG["trusted_proxy"] = saved
            self._sql([("DELETE FROM login_attempts WHERE name = 'sec-xff'", ())])

    # ---------- #5 个人 AI 上游地址闸 ----------
    def test_05_personal_upstream_address_guard(self):
        import ipaddress
        from unittest.mock import patch
        h, _ = self._user("sec-ssrf")

        def resolves(*ips):
            return lambda host, port: [ipaddress.ip_address(x) for x in ips]

        def url(ip):
            return f"http://[{ip}]:11434/v1" if ":" in ip else f"http://{ip}:11434/v1"

        denied = ["127.0.0.1", "::1", "::ffff:127.0.0.1", "169.254.169.254", "100.100.100.200",
                  "fd00:ec2::254", "0.0.0.0"]
        allowed = ["192.168.1.50", "10.0.0.5", "172.16.3.9", "1.1.1.1", "2606:4700::1111"]
        saved = main.CFG["ai_personal_allow_private"]
        try:
            for ip in denied:
                with patch.object(main, "_resolve_ips", resolves(ip)):
                    self.assertTrue(main._personal_base_url_error(url(ip)), f"默认配置下 {ip} 必须被拒")
                    r = self.client.put("/api/ai/personal", headers=h, json={
                        "mode": "custom", "baseUrl": url(ip), "model": "m"})
                    self.assertEqual(r.status_code, 400, f"保存接口必须拒绝指向 {ip} 的地址")
            for ip in allowed:
                with patch.object(main, "_resolve_ips", resolves(ip)):
                    self.assertEqual(main._personal_base_url_error(url(ip)), "",
                                     f"局域网与公网地址 {ip} 必须放行")
            # 域名解析到回环同样被拒（不看的只是字面量）；解析不出 → 明确报错；混合地址从严
            with patch.object(main, "_resolve_ips", resolves("127.0.0.1")):
                self.assertTrue(main._personal_base_url_error("https://evil.example/v1"))
            with patch.object(main, "_resolve_ips", lambda h_, p: []):
                self.assertIn("无法解析", main._personal_base_url_error("https://nope.example/v1"))
            with patch.object(main, "_resolve_ips", resolves("1.1.1.1", "127.0.0.1")):
                self.assertTrue(main._personal_base_url_error("https://mixed.example/v1"))
            # 管理员开关：只放行回环；链路本地与云元数据无论如何不放行
            main.CFG["ai_personal_allow_private"] = True
            with patch.object(main, "_resolve_ips", resolves("127.0.0.1")):
                self.assertEqual(main._personal_base_url_error("http://127.0.0.1:11434/v1"), "")
                r = self.client.put("/api/ai/personal", headers=h, json={
                    "mode": "custom", "baseUrl": "http://127.0.0.1:11434/v1", "model": "m"})
                self.assertEqual(r.status_code, 200, r.text[:200])
            for ip in ("169.254.169.254", "100.100.100.200", "fd00:ec2::254"):
                with patch.object(main, "_resolve_ips", resolves(ip)):
                    self.assertTrue(main._personal_base_url_error(f"http://{ip}/v1"), f"开关打开也不得放行 {ip}")
            main.CFG["ai_personal_allow_private"] = False
            # 调用时复检：库里残留回环地址（升级前存的、或绕过保存接口直接写的）→ 出网前拦下
            conn = main.get_db()
            try:
                conn.execute("UPDATE ai_prefs SET chat_mode='custom', chat_base_url=?, chat_model='m'"
                             " WHERE user_id = (SELECT id FROM users WHERE name = 'sec-ssrf')",
                             ("http://127.0.0.1:9/v1",))
                conn.commit()
                cfg = main._chat_cfg_for(conn.execute("SELECT id FROM users WHERE name = 'sec-ssrf'").fetchone()["id"])
            finally:
                conn.close()
            self.assertEqual(cfg.get("source"), "personal")
            touched = []

            def boom(url):
                touched.append(url)
                raise AssertionError("地址不通过时不得触网")

            with patch.object(main, "_urllib_opener", boom):
                for call in (lambda: main._list_upstream_models(cfg), lambda: main._ai_stream_upstream(cfg, {})):
                    with self.assertRaises(ValueError):
                        call()
            self.assertEqual(touched, [], "两个上游出口都必须在触网之前拒绝")
            # 管理员配的共享服务（source 非 personal）不受此闸影响
            main._assert_personal_upstream({"base_url": "http://127.0.0.1:11434", "model": "m"})
        finally:
            main.CFG["ai_personal_allow_private"] = saved
            self._sql([("DELETE FROM ai_prefs WHERE user_id = (SELECT id FROM users WHERE name = 'sec-ssrf')", ())])

    # ---------- #3 导入放大闸 ----------
    def _md(self, front, body="正文内容"):
        return f"---\n{front}\n---\n{body}\n".encode("utf-8")

    def test_07_import_frontmatter_bomb_caps(self):
        import importers as imp
        import time
        for levels in (8, 12, 16):   # 修复前 12 层量级即需数十秒，每加一层约 ×4
            lines = ["title: *t" + str(levels - 1)]
            for i in range(levels):
                lines.append(f"t{i}: &t{i} [*t{i - 1}, *t{i - 1}, *t{i - 1}, *t{i - 1}]" if i else f"t{i}: &t{i} [x]")
            t0 = time.perf_counter()
            note = imp._markdown_file(self._md("\n".join(lines)), "炸弹.md", "导入", "炸弹.md")
            self.assertLess(time.perf_counter() - t0, 1.0, f"{levels} 层别名炸弹必须在 1 秒内返回")
            self.assertEqual(note["title"], "炸弹", "含别名的属性区整块忽略，标题回落文件名")
            self.assertEqual(note["content"], "正文内容")
        note = imp._markdown_file(self._md("title: " + "[" * 20000 + "]" * 20000), "深.md", "导入", "深.md")
        self.assertEqual(note["title"], "深", "超深嵌套不得递归溢出，按无属性处理")
        note = imp._markdown_file(self._md("tags: [" + ",".join(f"t{i}" for i in range(30000)) + "]",
                                           body="超大属性区"), "大.md", "导入", "大.md")
        self.assertEqual((note["title"], note["content"], note["tags"]), ("大", "超大属性区", []),
                         "超过 64KB 的属性区整块忽略，正文照常")
        t0 = time.perf_counter()
        tags = imp._tags({"tags": [f"t{i}" for i in range(30000)]})
        self.assertLess(time.perf_counter() - t0, 0.5, "标签去重不得是平方级")
        self.assertEqual(len(tags), 100)
        self.assertEqual(imp._tags({"tags": [[["x"]], "a", "a"]}), ["a"], "容器项不展开")
        note = imp._markdown_file(self._md("title: [不是, 标题]\ncreated: 2024-01-02"), "回退.md", "导入", "回退.md")
        self.assertEqual(note["title"], "回退", "标题写成列表时回落文件名")
        # YAML 把裸日期解析成 date 对象 → 当天零点（按服务器本地时区，与修复前一致）
        self.assertEqual(datetime.datetime.fromtimestamp(note["created_at"] / 1000).date().isoformat(), "2024-01-02")
        note = imp._markdown_file(self._md("title: 正常笔记\ntags: [a, b, a]\ndate: 2024-03-04"), "x.md", "导入", "x.md")
        self.assertEqual((note["title"], note["tags"]), ("正常笔记", ["a", "b"]))
        self.assertEqual(datetime.datetime.fromtimestamp(note["created_at"] / 1000).date().isoformat(), "2024-03-04",
                         "正常日期解析不受影响")

    def _docx(self, xml_pad=0, media=()):
        import io
        import zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("word/document.xml",
                       "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'>"
                       "<w:body><w:p><w:r><w:t>正文一段</w:t></w:r></w:p>"
                       + ("<!--" + "x" * xml_pad + "-->" if xml_pad else "") + "</w:body></w:document>")
            z.writestr("word/_rels/document.xml.rels", "<Relationships>" + "".join(
                f"<Relationship Id='rId{i}' Target='{name}'/>" for i, (name, _) in enumerate(media)) + "</Relationships>")
            for name, size in media:
                z.writestr("word/" + name, b"\x89PNG" + b"\0" * size)
        return buf.getvalue()

    def test_08_import_docx_inner_member_caps(self):
        import importers as imp
        note, assets, warnings = imp._docx_file(self._docx(), "正常.docx", "导入", "正常.docx")
        self.assertIn("正文一段", note["content"])
        self.assertEqual(warnings, [])
        with self.assertRaises(imp.ImportFormatError) as cm:
            imp._docx_file(self._docx(xml_pad=12 * 1024 * 1024), "大正文.docx", "导入", "大正文.docx")
        self.assertIn("超过单成员上限", str(cm.exception), "document.xml 必须按实际解压字节设闸（修复前整读无上限）")
        note, assets, warnings = imp._docx_file(
            self._docx(media=tuple((f"media/image{i}.png", 9 * 1024 * 1024) for i in range(12))),
            "多图.docx", "导入", "多图.docx")
        kept = [a for a in assets if a["key"].startswith("docx:")]
        self.assertEqual(len(kept), 7, "9MB×8 超过 64MB 总量闸：只留前 7 张")
        self.assertEqual([w["code"] for w in warnings], ["docx_media_skipped"])
        self.assertIn("正文一段", note["content"], "图片超限不影响正文导入")

    def _pdf(self, pages):
        import io
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument.new()
        for width in pages:
            side = width if width else 595
            page = doc.new_page(side, side)
            page.close()
        buf = io.BytesIO()
        doc.save(buf)
        doc.close()
        return buf.getvalue()

    def test_09_import_pdf_render_caps(self):
        import importers as imp
        import struct
        import time

        def png_size(raw: bytes) -> tuple[int, int]:
            self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n", "扫描页输出必须是合法 PNG")
            return struct.unpack(">II", raw[16:24])

        note, assets, _ = imp._pdf_file(_make_text_pdf("Hello text page"), "文字.pdf", "导入", "文字.pdf")
        self.assertIn("Hello text page", note["content"])
        t0 = time.perf_counter()
        note, assets, _ = imp._pdf_file(self._pdf([7200]), "巨页.pdf", "导入", "巨页.pdf")   # 修复前 1.08 亿像素/1.5 秒
        self.assertLess(time.perf_counter() - t0, 1.5)
        w, h = png_size(assets[0]["data"])
        self.assertLessEqual(max(w, h), imp.PDF_MAX_SIDE_PX, "单页最长边像素必须封顶")
        note, assets, _ = imp._pdf_file(self._pdf([595]), "常规.pdf", "导入", "常规.pdf")
        w, h = png_size(assets[0]["data"])
        self.assertEqual((w, h), (893, 893), "A4 宽度的页仍按 1.5 倍渲染（常规文档不受影响）")
        with self.assertRaises(imp.ImportFormatError):
            imp._pdf_file(self._pdf([100] * (imp.PDF_MAX_PAGES + 1)), "厚.pdf", "导入", "厚.pdf")
        note, assets, warnings = imp._pdf_file(self._pdf([300] * 260), "扫描.pdf", "导入", "扫描.pdf")
        self.assertEqual(len(assets) - 1, imp.PDF_SCAN_MAX_PAGES, "扫描页转图片的数量必须封顶")
        self.assertIn("pdf_scan_skipped", [w["code"] for w in warnings], "被跳过的页必须有提示")
        self.assertIn("未转成图片", note["content"])

    def test_10_import_notion_id_strip_is_linear(self):
        import importers as imp
        import time
        t0 = time.perf_counter()
        spaces = " " * 200000
        self.assertEqual(imp._strip_notion_id(spaces), spaces, "全空白输入按原样返回（与修复前一致），不得回溯爆炸")
        self.assertLess(time.perf_counter() - t0, 0.5, "16000 空格原需 1.45 秒")
        self.assertEqual(imp._strip_notion_id("项目计划 abcdef0123456789abcdef0123456789"), "项目计划")
        self.assertEqual(imp._strip_notion_id("项目计划 ABCDEF0123456789ABCDEF0123456789"), "项目计划")
        self.assertEqual(imp._strip_notion_id("abcdef0123456789abcdef0123456789"), "abcdef0123456789abcdef0123456789",
                         "整串正好是 id 的不剥")
        self.assertEqual(imp._strip_notion_id("  项目  "), "项目")

    def test_11_import_attachment_ext_is_allowlist(self):
        for ext, want in ((".png", ".png"), (".PDF", ".pdf"), (".docx", ".docx"), (".mp3", ".mp3"),
                          (".html", ".bin"), (".svg", ".bin"), (".xhtml", ".bin"), (".xml", ".bin"),
                          (".js", ".bin"), (".exe", ".bin"), (".emf", ".bin"), ("", ".bin")):
            self.assertEqual(main._import_ext({"ext": ext, "filename": "f" + ext}), want, ext)

    # ---------- 低危清理 ----------
    def test_13_share_password_has_token_wide_throttle(self):
        self.client.post("/api/notes/sync", headers=self.H, json={
            "upsertNotebooks": [{"id": "sec-share-nb", "name": "分享本", "createdAt": 1}],
            "upsertNotes": [{"id": "sec-share-n", "notebookId": "sec-share-nb", "title": "带密码的分享",
                             "content": "内容", "tags": [], "createdAt": 1, "updatedAt": 2}]})
        token = self.client.post("/api/notes/sec-share-n/share", headers=self.H,
                                 json={"password": "123456"}).json()["token"]
        saved = main.CFG["trusted_proxy"]
        main.CFG["trusted_proxy"] = "127.0.0.1"   # 让 XFF 生效，才能模拟「换着来源猜密码」
        try:
            statuses = []
            for i in range(40):
                r = self.client.get("/api/public/notes/" + token,
                                    headers={"X-Share-Pass": "000000", "X-Forwarded-For": f"203.0.113.{i % 5 + 1}"})
                statuses.append(r.status_code)
            self.assertEqual(statuses[:main._SHARE_FAIL_TOKEN_MAX], [401] * main._SHARE_FAIL_TOKEN_MAX)
            self.assertEqual(set(statuses[main._SHARE_FAIL_TOKEN_MAX:]), {429},
                             "换来源也必须撞上每令牌总闸（修复前换 IP 即可无限猜）")
        finally:
            main.CFG["trusted_proxy"] = saved
            main._SHARE_FAIL.clear()
        r = self.client.get("/api/public/notes/" + token, headers={"X-Share-Pass": "123456"})
        self.assertEqual(r.status_code, 200, "窗口重置后正确密码照常放行")

    def test_14_change_password_failures_are_throttled(self):
        password = "old-pass-123"
        h, uid = self._user("sec-pw", password)
        self._sql([("DELETE FROM login_attempts WHERE client_ip = '127.0.0.1'", ())])
        try:
            for i in range(main.LOCK_MAX_TRUSTED):
                r = self.client.post("/api/auth/change-pass", headers=h,
                                     json={"oldPass": "wrong-pass", "newPass": "new-pass-456"})
                self.assertEqual(r.status_code, 401, f"第 {i + 1} 次错误原密码应 401")
            r = self.client.post("/api/auth/change-pass", headers=h,
                                 json={"oldPass": password, "newPass": "new-pass-456"})
            self.assertEqual(r.status_code, 429, "错满阈值后即使原密码正确也必须先等一等")
        finally:
            self._sql([("DELETE FROM login_attempts WHERE name = ?", ("pw:" + uid,))])
        r = self.client.post("/api/auth/change-pass", headers=h,
                             json={"oldPass": password, "newPass": "new-pass-456"})
        self.assertEqual(r.status_code, 200, "窗口外改密照常可用")

    def test_15_chat_question_length_is_capped(self):
        r = self.client.post("/api/ai/chat", headers=self.H, json={"question": "问" * (main.AI_QUESTION_MAX_CHARS + 1)})
        self.assertEqual(r.status_code, 400)
        self.assertIn("问题太长", r.json()["detail"])
        self.assertEqual(self.client.post("/api/ai/chat", headers=self.H,
                                          json={"question": "问" * main.AI_QUESTION_MAX_CHARS}).status_code, 200,
                         "上限以内照常受理（200 = 已进入流式回答）")

    def test_16_sse_query_token_channel_is_retired(self):
        h, _ = self._user("sec-sse")
        token = h["X-Auth-Token"]
        self.assertEqual(self.client.get("/api/events", params={"token": token}).status_code, 401,
                         "查询串里的令牌不再被接受（会进反代日志与浏览器历史）")
        r = self.client.get("/api/events", headers={"Cookie": f"{main.SESSION_COOKIE}={token}"})
        self.assertEqual(r.status_code, 200, "cookie 通道照常建立")

    def test_17_hard_delete_removes_shares(self):
        self.client.post("/api/notes/sync", headers=self.H, json={
            "upsertNotebooks": [{"id": "sec-nb", "name": "安全测试本", "createdAt": 1}],
            "upsertNotes": [{"id": "sec-purge", "notebookId": "sec-nb", "title": "将被彻底删除",
                             "content": "x", "tags": [], "createdAt": 1, "updatedAt": 2}]})
        self.client.post("/api/notes/sec-purge/share", headers=self.H)
        self.client.post("/api/notes/sync", headers=self.H, json={
            "upsertNotebooks": [], "upsertNotes": [], "deleteNotebookIds": [], "deleteNoteIds": ["sec-purge"]})
        conn = main.get_db()
        try:
            conn.execute("UPDATE notes SET deleted_at = ? WHERE id = 'sec-purge'", (main.now_ms() - main.TRASH_TTL_MS - 1000,))
            conn.commit()
            self.assertGreater(conn.execute("SELECT COUNT(*) AS c FROM shares WHERE note_id = 'sec-purge'").fetchone()["c"], 0)
            main.purge_expired_trash(conn)
            self.assertEqual(conn.execute("SELECT COUNT(*) AS c FROM shares WHERE note_id = 'sec-purge'").fetchone()["c"], 0,
                             "定时清理彻底删除笔记时必须连带清掉分享记录（明文令牌不该留在库里）")
        finally:
            conn.close()


    # ---------- Round50：个人 AI 地址限制的界面开关（安全专项 #5 的配套） ----------
    def test_18_personal_allow_private_switch_via_api(self):
        """设置中心管理员卡 ↔ /api/ai/config 的 personalAllowPrivate：管理员读到真实值；保存即生效
        并写回 config.yaml 顶层键（不混进 ai: 块、不冲掉注释）、记审计；成员不可改；打开后本机地址
        才存得下来；写盘失败时内存与文件都保持原值并如实报错。"""
        import shutil
        import tempfile as _tf
        from unittest.mock import patch
        h, _ = self._user("sec-switch")
        real_path, real_val = main.CONFIG_PATH, main.CFG["ai_personal_allow_private"]
        had_model, old_model = "model" in main.AI_CFG, main.AI_CFG.get("model")
        # 密闭：全新临时目录，绝不碰真实 config.yaml
        cfg_dir = Path(_tf.mkdtemp(prefix="jianji-test-allow-private-"))
        main.CONFIG_PATH = cfg_dir / "config.yaml"
        main.CONFIG_PATH.write_text(
            "# 我的注释：端口\nport: 18000\n# 旧值说明\nai_personal_allow_private: false\n\nai:\n  model: m1\n",
            encoding="utf-8")

        def admin_sees():
            return self.client.get("/api/ai/config", headers=self.H).json()["personalAllowPrivate"]

        def member_saves_loopback():
            return self.client.put("/api/ai/personal", headers=h, json={
                "mode": "custom", "baseUrl": "http://127.0.0.1:11434/v1", "model": "m"})

        def audit_count():
            conn = main.get_db()
            try:
                return conn.execute("SELECT COUNT(*) AS c FROM audit_log"
                                    " WHERE action = 'ai.personal_allow_private'").fetchone()["c"]
            finally:
                conn.close()

        try:
            main.CFG["ai_personal_allow_private"] = False
            # 读取：管理员拿真实值，成员恒为 false
            self.assertIs(admin_sees(), False)
            self.assertIs(self.client.get("/api/ai/config", headers=h).json()["personalAllowPrivate"], False)
            # 默认关：成员存本机地址被拒；提示指向设置里的开关，不再让人去改配置文件
            r = member_saves_loopback()
            self.assertEqual(r.status_code, 400, r.text[:200])
            self.assertIn("请管理员打开「允许填服务器本机地址」", r.json()["detail"])
            self.assertNotIn("config.yaml", r.json()["detail"])
            # 成员提交开关字段：随整张管理员表单 403，服务端值不动
            self.assertEqual(self.client.put("/api/ai/config", headers=h,
                                             json={"personalAllowPrivate": True}).status_code, 403)
            self.assertIs(admin_sees(), False)
            audits = audit_count()
            # 管理员打开：立即生效，写回配置文件顶层键（注释、其他键、ai: 块原样保留），记审计
            r = self.client.put("/api/ai/config", headers=self.H, json={"personalAllowPrivate": True})
            self.assertEqual(r.status_code, 200, r.text[:200])
            self.assertIs(admin_sees(), True)
            self.assertTrue(main.CFG["ai_personal_allow_private"])
            self.assertIs(self.client.get("/api/ai/config", headers=h).json()["personalAllowPrivate"], False,
                          "开关的真实状态只回给管理员")
            raw = main.CONFIG_PATH.read_text(encoding="utf-8")
            self.assertIn("ai_personal_allow_private: true", raw)
            self.assertNotIn("ai_personal_allow_private: false", raw)
            for kept in ("# 我的注释：端口", "port: 18000", "# 旧值说明", "ai:\n  model: m1"):
                self.assertIn(kept, raw, f"写回顶层键不得冲掉文件其余内容：{kept}")
            self.assertEqual(audit_count(), audits + 1, "改动必须留审计（谁、何时、开还是关）")
            # 打开后同一个成员马上存得下本机地址（保存即生效，不用重启）
            r = member_saves_loopback()
            self.assertEqual(r.status_code, 200, r.text[:200])
            # 提交相同的值：不写盘、不再留审计
            with patch.object(main, "_write_top_level_scalar",
                              side_effect=AssertionError("值没变不该重写配置文件")):
                self.assertEqual(self.client.put("/api/ai/config", headers=self.H,
                                                 json={"personalAllowPrivate": True}).status_code, 200)
            self.assertEqual(audit_count(), audits + 1, "值没变不该再留一条审计")
            # 关回去：成员再存本机地址又被拒（库里已存的本机地址在每次调用前复检时拦下，见 test_05）
            r = self.client.put("/api/ai/config", headers=self.H, json={"personalAllowPrivate": False})
            self.assertEqual(r.status_code, 200, r.text[:200])
            self.assertIs(admin_sees(), False)
            self.assertIn("ai_personal_allow_private: false", main.CONFIG_PATH.read_text(encoding="utf-8"))
            self.assertEqual(member_saves_loopback().status_code, 400)
            self.assertEqual(audit_count(), audits + 2)
            # 与 ai: 块字段同一次提交：各写各的——顶层键不进 ai: 块，ai: 块字段照常写回
            r = self.client.put("/api/ai/config", headers=self.H,
                                json={"personalAllowPrivate": True, "model": "m2"})
            self.assertEqual(r.status_code, 200, r.text[:200])
            raw = main.CONFIG_PATH.read_text(encoding="utf-8")
            self.assertIn("ai_personal_allow_private: true", raw)
            self.assertIn('\n  model: "m2"\n', raw, "同一次提交的 ai: 块字段照常写回（字符串值由 yaml_str 加引号）")
            self.assertFalse([ln for ln in raw.splitlines()
                              if ln.startswith((" ", "\t")) and "ai_personal_allow_private" in ln],
                             "顶层键不得混进 ai: 块")
            self.assertEqual(main.AI_CFG["model"], "m2")
            # 写盘失败（只读挂载 / 磁盘满）：内存与文件都保持原值，如实报错——
            # 不能变成「这次生效、重启后悄悄变回去」
            with patch.object(main, "_write_top_level_scalar", side_effect=OSError("disk full")):
                r = self.client.put("/api/ai/config", headers=self.H, json={"personalAllowPrivate": False})
            self.assertEqual(r.status_code, 500, r.text[:200])
            self.assertIn("没能写入配置文件", r.json()["detail"])
            self.assertIs(admin_sees(), True, "写盘失败时内存不得先行生效")
            self.assertIn("ai_personal_allow_private: true", main.CONFIG_PATH.read_text(encoding="utf-8"))
            self.assertEqual(audit_count(), audits + 3, "没生效的改动不留审计")
        finally:
            main.CFG["ai_personal_allow_private"] = real_val
            if had_model:
                main.AI_CFG["model"] = old_model
            else:
                main.AI_CFG.pop("model", None)
            main.CONFIG_PATH = real_path
            shutil.rmtree(cfg_dir, ignore_errors=True)
            self._sql([("DELETE FROM ai_prefs WHERE user_id = (SELECT id FROM users WHERE name = 'sec-switch')", ())])


class TestDocsSurfaceDisabled(unittest.TestCase):
    """2026-10-11 审计：FastAPI 默认的 /docs /redoc /openapi.json 未鉴权即暴露全量
    API 面（含更新通道、开放 API、内部端点清单）——已在 app 定义处一并关闭。
    谁要是为了调试把 docs_url 加回来，这条守卫必须先红。"""

    def setUp(self):
        self.client = TestClient(main.app)

    def test_01_docs_redoc_openapi_are_404(self):
        for path in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 404, f"{path} 必须关闭（404），回的是 {r.status_code}")


class TestRound51_DefaultModelAndTagSuggest(unittest.TestCase):
    """Round51 两件小修的回归守卫（2026-11-29 竞品 v8 扫描后的建议批次）。

    A. 管理员卡「默认模型」回填。GET /api/ai/config 的 model 是「本人生效模型」——管理员自己配了
       个人服务时就是个人模型名；Web 与安卓的管理员表单都曾拿它回填、再随保存原样提交，于是
       管理员的个人模型名被写进全员共用的 ai.model。现在另回 defaultModel（全员共用的那个；
       没单独配过 = 空串；只回给管理员），两端表单回填它。这里钉住的不变量：
       「读回填值 → 原样提交」一个来回之后，共享默认模型不变。
    B. AI 标签建议优先落在已有标签上（对标 Memos 26.11.3）：提示词带「用户已有标签」与优先规则；
       建议若与已有标签只差大小写或前导 #，按已有写法归一；没有已有标签时提示词与从前逐字相同。
    """

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        # 复用全量运行时已有的管理员会话 ADMIN_H，不另登录：本类按字母序排在依赖 ADMIN_H 的
        # TestW/TestZ* 之前，而每用户并发会话有上限（登录即 LRU 淘汰更旧的），这里多登一次
        # 管理员会把后面那些类手里的 ADMIN_H 挤掉（2026-11-29 首跑就这样连挂了 6 个类）。
        # 单跑本类（没有 ADMIN_H）才自己登录；空库则先注册（首个注册者即管理员）。
        if ADMIN_H:
            cls.H = dict(ADMIN_H)
        else:
            r = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
            if r.status_code != 200:
                cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
                r = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
            cls.H = {"X-Auth-Token": r.json()["token"]}
        cls.admin_id = cls.client.get("/api/me", headers=cls.H).json()["user"]["id"]
        # 密闭：固定共享配置（不依赖宿主 config.yaml），结束时逐键还原
        cls._saved = {k: main.AI_CFG.get(k) for k in ("api_key", "base_url", "model")}
        main.AI_CFG["api_key"] = "r51-stub-key"
        main.AI_CFG.pop("base_url", None)
        main.AI_CFG["model"] = "shared-glm"

    @classmethod
    def tearDownClass(cls):
        for k, v in cls._saved.items():
            if v is None:
                main.AI_CFG.pop(k, None)
            else:
                main.AI_CFG[k] = v

    def _user(self, name, password="pass1234"):
        """管理员代建普通用户并登录，返回 (鉴权头, 用户 id)。"""
        self.client.post("/api/auth/register", json={"name": name, "pass": password}, headers=self.H)
        tok = self.client.post("/api/auth/login", json={"name": name, "pass": password}).json()["token"]
        h = {"X-Auth-Token": tok}
        return h, self.client.get("/api/me", headers=h).json()["user"]["id"]

    def _sql(self, statements):
        conn = main.get_db()
        try:
            for sql, args in statements:
                conn.execute(sql, args)
            conn.commit()
        finally:
            conn.close()

    _PREF_COLS = ("chat_mode", "chat_base_url", "chat_api_key", "chat_model", "chat_protocol")

    def _admin_personal(self):
        """管理员个人 AI 配置的原值（ai_prefs 里整行可能不存在 → None）。"""
        conn = main.get_db()
        try:
            row = conn.execute("SELECT * FROM ai_prefs WHERE user_id = ?", (self.admin_id,)).fetchone()
        finally:
            conn.close()
        return dict(row) if row else None

    def _set_admin_personal(self, model):
        """model 传空串 = 个人配置不完整（等价于没配），服务端回落全局。"""
        self._sql([(
            "INSERT INTO ai_prefs (user_id, chat_mode, chat_base_url, chat_api_key, chat_model) VALUES (?,?,?,?,?)"
            " ON CONFLICT(user_id) DO UPDATE SET chat_mode=excluded.chat_mode, chat_base_url=excluded.chat_base_url,"
            " chat_api_key=excluded.chat_api_key, chat_model=excluded.chat_model",
            (self.admin_id, "custom", "https://personal.example/v1", "pk", model))])

    def _restore_admin_personal(self, saved):
        if saved is None:
            self._sql([("DELETE FROM ai_prefs WHERE user_id = ?", (self.admin_id,))])
            return
        self._sql([("UPDATE ai_prefs SET chat_mode=?, chat_base_url=?, chat_api_key=?, chat_model=?, chat_protocol=?"
                    " WHERE user_id = ?",
                    tuple(saved.get(c) for c in self._PREF_COLS) + (self.admin_id,))])

    def test_a_default_model_roundtrip_keeps_shared_config(self):
        """管理员配了个人服务后：生效模型是个人模型名，表单回填值仍是共用默认；来回一趟共享配置不变。"""
        import shutil
        import tempfile as _tf
        # 密闭：PUT 会落盘，配置文件指向全新临时目录（绝不碰真实 config.yaml）
        cfg_dir = Path(_tf.mkdtemp(prefix="jianji-test-r51-model-"))
        real_path = main.CONFIG_PATH
        main.CONFIG_PATH = cfg_dir / "config.yaml"
        main.CONFIG_PATH.write_text("ai:\n  model: shared-glm\n", encoding="utf-8")
        saved = self._admin_personal()
        try:
            # 没配个人服务：生效模型就是共用默认模型
            self._set_admin_personal("")
            d = self.client.get("/api/ai/config", headers=self.H).json()
            self.assertEqual((d["source"], d["model"], d["defaultModel"], d["modelIsDefault"]),
                             ("global", "shared-glm", "shared-glm", False))
            # 配好个人服务（模型 m）：生效模型变 m；回填值仍是共用默认模型
            self._set_admin_personal("m")
            d = self.client.get("/api/ai/config", headers=self.H).json()
            self.assertEqual((d["source"], d["model"]), ("personal", "m"), "model 仍是本人生效模型（状态行要用）")
            self.assertEqual(d["defaultModel"], "shared-glm", "管理员表单的回填值必须是全员共用的默认模型")
            # 来回：按修复后的客户端做法把回填值原样提交 → 共享默认模型不变
            r = self.client.put("/api/ai/config", headers=self.H, json={"model": d["defaultModel"]})
            self.assertEqual(r.status_code, 200, r.text[:200])
            self.assertEqual(main.AI_CFG["model"], "shared-glm", "回填值提交回去不得改动共享默认模型")
            self.assertIn('\n  model: "shared-glm"\n', main.CONFIG_PATH.read_text(encoding="utf-8"))
            # 成员读不到这个管理员字段（与其余管理员字段同一口径；此时共用默认模型是有值的），
            # 生效模型也不跟管理员的个人配置走
            h, _ = self._user("r51-member")
            dm = self.client.get("/api/ai/config", headers=h).json()
            self.assertEqual((dm["source"], dm["defaultModel"], dm["model"]), ("global", "", "shared-glm"))
            # 共用默认模型没单独配过：回填值是空串（两端表单留空 = 不提交），不把个人模型名漏出来
            main.AI_CFG.pop("model", None)
            d = self.client.get("/api/ai/config", headers=self.H).json()
            self.assertEqual((d["model"], d["defaultModel"], d["modelIsDefault"]), ("m", "", True))
        finally:
            main.CONFIG_PATH = real_path
            shutil.rmtree(cfg_dir, ignore_errors=True)
            self._restore_admin_personal(saved)
            main.AI_CFG["model"] = "shared-glm"

    def _fake_upstream(self, reply_text):
        """替换上游：记下每次的 payload，返回一段固定的模型回复。"""
        from unittest.mock import patch
        seen = []

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"choices": [{"message": {"content": reply_text}}]}).encode("utf-8")

        def fake(cfg, payload):
            seen.append(payload)
            return _Resp()

        p = patch.object(main, "_ai_stream_upstream", fake)
        p.start()
        self.addCleanup(p.stop)
        return seen

    @staticmethod
    def _msgs(payload):
        return payload["messages"][0]["content"], payload["messages"][1]["content"]

    def test_b_assist_prompt_prefers_known_tags(self):
        cfg = {"model": "x"}
        reply = json.dumps({"summary": "摘要", "tags": ["#工作", "AI", "全新标签"]}, ensure_ascii=False)
        # 有已有标签：带清单与优先规则；建议按已有写法归一（前导 # / 大小写），全新的照留
        seen = self._fake_upstream(reply)
        summary, tags = main._ai_call_assist_model(cfg, "标题", "正文", ["工作", "ai", "生活"])
        system, user = self._msgs(seen[-1])
        self.assertIn("优先从「用户已有标签」里选", system)
        self.assertTrue(user.startswith("标题：标题\n\n正文\n\n用户已有标签：工作、ai、生活"), user)
        self.assertEqual((summary, tags), ("摘要", ["工作", "ai", "全新标签"]))
        # 已有标签先归一（去 # / 去空白 / 去空 / 去重）再进提示词
        main._ai_call_assist_model(cfg, "标题", "正文", ["工作", "#工作", "", None, " 生活 "])
        self.assertTrue(self._msgs(seen[-1])[1].endswith("用户已有标签：工作、生活"), self._msgs(seen[-1])[1])
        # 没有已有标签：提示词与从前逐字相同（一个字都不多）
        main._ai_call_assist_model(cfg, "标题", "正文")
        system, user = self._msgs(seen[-1])
        self.assertEqual(user, "标题：标题\n\n正文")
        self.assertEqual(system, "你是笔记助手。阅读用户笔记，只输出一个 JSON 对象："
                         "{\"summary\":\"不超过100字的中文摘要\",\"tags\":[\"最多3个建议标签\"]}。"
                         "标签要简短（可用 / 分层），不要输出任何其他文字。")

    def test_c_assist_endpoint_passes_users_own_tags(self):
        """已有标签只算本人存活笔记、按使用次数降序；手动「AI 摘要与标签」发给模型的提示词带上它们；
        开放 API 的标签聚合改走同一个取数口后结果不变。"""
        from unittest.mock import patch
        h, uid = self._user("r51-tagger")
        nb = {"id": "r51nb", "name": "R51", "createdAt": 1, "updatedAt": 1}
        notes = [("r51a", ["工作"]), ("r51b", ["工作", "生活"]), ("r51c", ["工作", "生活", "灵感"]),
                 ("r51d", ["已删笔记的标签"])]
        for nid, tags in notes:
            r = self.client.post("/api/notes/sync", json={
                "upsertNotebooks": [nb],
                "upsertNotes": [{"id": nid, "notebookId": "r51nb", "title": nid, "content": "正文" * 20,
                                 "tags": tags, "createdAt": 1, "updatedAt": 1}]}, headers=h)
            self.assertEqual(r.status_code, 200, r.text[:200])
        self._sql([("UPDATE notes SET deleted_at = 1 WHERE id = ? AND user_id = ?", ("r51d", uid))])
        conn = main.get_db()
        try:
            self.assertEqual(main._known_tags_for_assist(conn, uid), ["工作", "生活", "灵感"])
            with patch.object(main, "ASSIST_KNOWN_TAGS_MAX", 2):
                self.assertEqual(main._known_tags_for_assist(conn, uid), ["工作", "生活"], "条数封顶")
            with patch.object(main, "ASSIST_KNOWN_TAGS_CHARS", 4):
                self.assertEqual(main._known_tags_for_assist(conn, uid), ["工作"], "总字数封顶（至少保留一个）")
        finally:
            conn.close()
        pat = self.client.post("/api/tokens", json={"name": "r51 令牌"}, headers=h).json()["token"]
        items = self.client.get("/api/open/v1/tags", headers={"X-Access-Token": pat}).json()["items"]
        self.assertEqual(items, [{"tag": "工作", "count": 3}, {"tag": "生活", "count": 2}, {"tag": "灵感", "count": 1}])
        seen = self._fake_upstream(json.dumps({"summary": "s", "tags": ["工作", "ai"]}, ensure_ascii=False))
        r = self.client.post("/api/ai/assist", json={"noteId": "r51a"}, headers=h)
        self.assertEqual(r.status_code, 200, r.text[:200])
        user_msg = self._msgs(seen[-1])[1]
        self.assertTrue(user_msg.endswith("用户已有标签：工作、生活、灵感"), user_msg)
        self.assertEqual(r.json()["tags"], ["工作", "ai"])

    def test_d_auto_assist_passes_users_own_tags(self):
        """保存后自动助手是另一个调用点：发给模型的提示词同样带上本人已有标签。
        顺序有讲究：保存钩子无条件往后台队列丢任务，worker 什么时候消费到它不可控（全量运行时
        队列里还排着别的测试的任务）。所以假上游先就位、再开偏好、再同步笔记；结束时先删笔记、
        再关偏好、最后才撤假上游——迟到的任务在闸门处直接放弃，任何时候都碰不到真实网络。"""
        h, uid = self._user("r51-auto")
        seen = self._fake_upstream(json.dumps({"summary": "s", "tags": ["工作"]}, ensure_ascii=False))
        self._sql([("INSERT INTO ai_prefs (user_id, auto_summary, auto_tag_mode) VALUES (?,?,?)"
                    " ON CONFLICT(user_id) DO UPDATE SET auto_summary=1, auto_tag_mode='suggest'",
                    (uid, 1, "suggest"))])
        self.addCleanup(self._sql, [("DELETE FROM ai_prefs WHERE user_id = ?", (uid,))])
        nb = {"id": "r51nb2", "name": "R51", "createdAt": 1, "updatedAt": 1}
        r = self.client.post("/api/notes/sync", json={
            "upsertNotebooks": [nb],
            "upsertNotes": [{"id": "r51auto", "notebookId": "r51nb2", "title": "自动", "content": "字" * 140,
                             "tags": ["工作"], "createdAt": 1, "updatedAt": 1}]}, headers=h)
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.addCleanup(self._sql, [("UPDATE notes SET deleted_at = 1 WHERE user_id = ?", (uid,))])
        main._auto_assist_async(uid, "r51auto")
        # 保存钩子入队的那份任务由 worker 异步消费：这里在假上游仍生效时等它跑完。
        # 不等的话它可能恰好在 cleanup 撤掉假上游之后才走到「调模型」那一步 → 打到真实网络（401）。
        main._BG_QUEUE.join()
        self.assertTrue(seen, "偏好已开、正文够长：自动助手应当调用了模型")
        user_msg = self._msgs(seen[-1])[1]
        self.assertTrue(user_msg.endswith("用户已有标签：工作"), user_msg)


# ==================== Round51 第二批：历史版本来源 / 不参与 AI / 个人 AI 指令 / 搜索相关度 ====================

class _R51Case(unittest.TestCase):
    """Round51 第二批四个测试类的公共部分：复用管理员会话（不另登录，理由见上一个类）、
    固定共享 AI 配置、代建用户、直接写库、假上游（同时支持非流式 read() 与流式迭代）。"""

    _p = "r51-"

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        if ADMIN_H:
            cls.H = dict(ADMIN_H)
        else:
            r = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
            if r.status_code != 200:
                cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
                r = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234"})
            cls.H = {"X-Auth-Token": r.json()["token"]}
        cls._saved = {k: main.AI_CFG.get(k) for k in ("api_key", "base_url", "model")}
        main.AI_CFG["api_key"] = "r51-stub-key"
        main.AI_CFG.pop("base_url", None)
        main.AI_CFG["model"] = "shared-glm"

    @classmethod
    def tearDownClass(cls):
        for k, v in cls._saved.items():
            if v is None:
                main.AI_CFG.pop(k, None)
            else:
                main.AI_CFG[k] = v

    def _user(self, name, password="pass1234"):
        """管理员代建普通用户并登录，返回 (鉴权头, 用户 id)。"""
        self.client.post("/api/auth/register", json={"name": name, "pass": password}, headers=self.H)
        tok = self.client.post("/api/auth/login", json={"name": name, "pass": password}).json()["token"]
        h = {"X-Auth-Token": tok}
        self._p = name.replace("-", "") + "-"  # 本测试专用的笔记/笔记本 id 前缀（笔记 id 全库唯一）
        return h, self.client.get("/api/me", headers=h).json()["user"]["id"]

    def _other(self, name):
        """再建一个用户，但不动本测试的 id 前缀（主角用户仍是由 _user 建的那个）。"""
        p = self._p
        try:
            return self._user(name)
        finally:
            self._p = p

    def _drain_bg(self):
        """等保存钩子丢进后台队列的任务全部跑完。同步一保存就会入队（无条件），worker 何时消费
        不可控——之后才装的假上游/偏好设置可能被迟到的任务撞上，甚至打到真实网络。"""
        main._BG_QUEUE.join()

    def _id(self, suffix):
        """本测试专属的 id：不同测试各自建用户，笔记 id 不能撞。"""
        return self._p + suffix

    def _sql(self, statements):
        conn = main.get_db()
        try:
            for sql, args in statements:
                conn.execute(sql, args)
            conn.commit()
        finally:
            conn.close()

    def _note(self, nid, content, title=None, tags=None, updated=1):
        return {"id": nid, "notebookId": self._id('nb'), "title": title or nid, "content": content,
                "tags": tags or [], "createdAt": 1, "updatedAt": updated}

    def _sync(self, h, notes, client="web", extra=None):
        """模拟一次客户端保存。client=None 表示不带客户端标记的旧客户端。"""
        body = {"upsertNotebooks": [{"id": self._id('nb'), "name": "R51", "createdAt": 1, "updatedAt": 1}],
                "upsertNotes": notes}
        if client:
            body["client"] = client
        if extra:
            body.update(extra)
        r = self.client.post("/api/notes/sync", json=body, headers=h)
        self.assertEqual(r.status_code, 200, r.text[:200])
        return r.json()

    def _notes(self, h):
        return {n["id"]: n for n in self.client.get("/api/notes", headers=h).json()["notes"]}

    def _fake_upstream(self, reply_text, stream_text="好的"):
        """替换上游：记下每次的 payload，返回一段固定的模型回复（非流式 read / 流式迭代都支持）。"""
        from unittest.mock import patch
        seen = []

        def fake(cfg, payload):
            seen.append(payload)
            text = reply_text(payload) if callable(reply_text) else reply_text
            return _Resp(text)

        class _Resp:
            def __init__(self, text):
                self.text = text

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"choices": [{"message": {"content": self.text}}]}).encode("utf-8")

            def __iter__(self):
                yield ("data: " + json.dumps({"choices": [{"delta": {"content": stream_text}}]},
                                              ensure_ascii=False) + "\n\n").encode("utf-8")
                yield b"data: [DONE]\n\n"

        p = patch.object(main, "_ai_stream_upstream", fake)
        p.start()
        self.addCleanup(p.stop)
        return seen

    @staticmethod
    def _system(payload):
        return next(m["content"] for m in payload["messages"] if m["role"] == "system")


def _main_sql_texts():
    """main.py 里每个 x.execute(...) 调用的 SQL 文本（常量、隐式拼接、f-string 的字面量部分、
    模块级常量如 NOTE_UPSERT_SQL；动态片段记成 {}）。供「写正文必记来源」这类源码扫描用。"""
    import ast
    tree = ast.parse(Path(main.__file__).read_text(encoding="utf-8"))

    def text(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):
            return "".join(text(v) if isinstance(v, ast.Constant) else "{}" for v in node.values)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return text(node.left) + text(node.right)
        return ""

    # 模块级常量（NAME = "..." "..."）：语句里按名字引用，先解出来
    env = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            t = text(stmt.value)
            if t:
                env[stmt.targets[0].id] = t

    out = []

    class _V(ast.NodeVisitor):
        def visit_Call(self, node):
            if isinstance(node.func, ast.Attribute) and node.func.attr == "execute" and node.args:
                arg = node.args[0]
                out.append(env.get(arg.id, "") if isinstance(arg, ast.Name) else text(arg))
            self.generic_visit(node)

    _V().visit(tree)
    return out


def _calls_in_functions(func_name):
    """main.py 顶层函数里对 func_name 的全部调用：{所在函数名: [ast.Call, ...]}。"""
    import ast
    tree = ast.parse(Path(main.__file__).read_text(encoding="utf-8"))
    out = {}
    for fn in tree.body:
        if isinstance(fn, ast.FunctionDef):
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == func_name:
                    out.setdefault(fn.name, []).append(node)
    return out


def _kw(call, name):
    """关键字参数的取值：常量直接回值，其余（表达式）回 <expr>；没传回 None。"""
    import ast
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value.value if isinstance(kw.value, ast.Constant) else "<expr>"
    return None


class TestRound51HistorySource(_R51Case):
    """历史版本「来自哪里」（Round51，design/round51-history-source-diff.html）。

    笔记上记「最近一次写正文的来源」，留版本时照抄进版本记录——某一版的来源是「写下这份内容的
    上一次保存」的来源，不是「谁覆盖了它」。网页/安卓同步带客户端标记；没带标记的旧客户端与
    升级前的旧版本如实显示「来源未记录」，不猜。"""

    def test_a_sync_source_follows_content_not_the_overwriter(self):
        h, uid = self._user("r51-hist-a")
        self._sync(h, [self._note("r51h1", "网页写的正文", "标题A")], client="web")
        self.assertEqual(self._notes(h)["r51h1"]["contentSource"], "web")
        # 安卓改正文 → 旧内容（网页写的）留成一版，来源 = 网页端；笔记当前来源 = 安卓端
        self._sync(h, [self._note("r51h1", "安卓改的正文", "标题A", updated=2)], client="android")
        d = self.client.get("/api/notes/r51h1/revisions", headers=h).json()
        self.assertEqual([(i["source"], i["sourceText"]) for i in d["items"]], [("web", "网页端")])
        self.assertEqual(d["current"]["sourceText"], "安卓端")
        # 网页只改标签、原样重发正文 → 来源不变（仍是安卓端写的）；标签也是版本的一部分，
        # 所以改标签同样会把改之前的状态留一版（来源跟着那份内容走 = 安卓端）
        self._sync(h, [self._note("r51h1", "安卓改的正文", "标题A", tags=["工作"], updated=3)], client="web")
        self.assertEqual(self._notes(h)["r51h1"]["contentSource"], "android")
        # 没带标记的旧客户端改正文 → 再留一版（安卓端写的那份，带标签），新内容来源未记录
        self._sync(h, [self._note("r51h1", "旧客户端写的正文", "标题A", tags=["工作"], updated=4)], client=None)
        d = self.client.get("/api/notes/r51h1/revisions", headers=h).json()
        self.assertEqual([(i["source"], i["sourceText"]) for i in d["items"]],
                         [("android", "安卓端"), ("android", "安卓端"), ("web", "网页端")])
        self.assertEqual((d["current"]["source"], d["current"]["sourceText"]), (None, ""))
        # 单个版本的详情同样带来源
        rid = d["items"][0]["id"]
        rev = self.client.get(f"/api/notes/r51h1/revisions/{rid}", headers=h).json()["revision"]
        self.assertEqual((rev["source"], rev["sourceText"], rev["tags"]), ("android", "安卓端", ["工作"]))

    def test_b_unknown_or_missing_marker_is_not_guessed(self):
        h, uid = self._user("r51-hist-b")
        self._sync(h, [self._note("r51h2", "正文")], client="iphone")
        self.assertIsNone(self._notes(h)["r51h2"]["contentSource"])
        self._sync(h, [self._note("r51h3", "正文")], client=" ANDROID ")
        self.assertEqual(self._notes(h)["r51h3"]["contentSource"], "android", "标记不分大小写与首尾空白")

    def test_c_every_write_path_records_its_own_source(self):
        """导入 / 外部应用 / 回滚 / AI 助手改写与撤销——各入口写入后来源正确；
        外部应用只动标签时不改来源。"""
        h, uid = self._user("r51-hist-c")
        # 导入
        body = "---\ntitle: 导入来的\n---\n导入正文".encode("utf-8")
        a = self.client.post("/api/import/apply?filename=r51.md&duplicate=skip", data=body, headers=h)
        self.assertEqual(a.status_code, 200, a.text[:200])
        imp = [n for n in self._notes(h).values() if n["title"] == "导入来的"][0]
        self.assertEqual(imp["contentSource"], "import")
        # 外部应用：新建 = 外部应用；只改标签 → 导入那篇来源不变；改正文 → 外部应用
        tok = self.client.post("/api/tokens", json={"name": "r51 令牌"}, headers=h).json()["token"]
        P = {"X-Access-Token": tok}
        c = self.client.post("/api/open/v1/notes", json={"title": "接口建的", "content": "接口正文", "tags": []}, headers=P)
        self.assertEqual(c.json()["note"]["contentSource"], "api")
        u = self.client.put(f"/api/open/v1/notes/{imp['id']}", json={"tags": ["工作"]}, headers=P)
        self.assertEqual((u.json()["note"]["contentSource"], u.json()["note"]["tags"]), ("import", ["工作"]))
        u = self.client.put(f"/api/open/v1/notes/{imp['id']}", json={"content": "接口改过的导入正文"}, headers=P)
        self.assertEqual(u.json()["note"]["contentSource"], "api")
        # 两步各留一版（导入那篇的原始状态、带标签的状态），来源都是「导入」
        revs = self.client.get(f"/api/notes/{imp['id']}/revisions", headers=h).json()["items"]
        self.assertEqual([i["source"] for i in revs], ["import", "import"])
        # 回滚到带标签的那一版 → 当前内容来源 = 回滚；被替换的接口版留成一版，来源 = 外部应用
        rr = self.client.post(f"/api/notes/{imp['id']}/revisions/{revs[0]['id']}/restore", headers=h)
        self.assertEqual(rr.status_code, 200, rr.text[:200])
        self.assertEqual(rr.json()["note"]["contentSource"], "rollback")
        revs = self.client.get(f"/api/notes/{imp['id']}/revisions", headers=h).json()["items"]
        self.assertEqual([i["source"] for i in revs], ["api", "import", "import"])
        # AI 助手：改写正文 = AI 助手；撤销 = 回滚
        self._sync(h, [self._note("r51h4", "人写的正文")])
        ap = self.client.post("/api/ai/agent/apply", headers=h,
                              json={"actions": [{"op": "content", "noteId": "r51h4", "content": "AI 写的正文"}]})
        self.assertEqual(ap.status_code, 200, ap.text[:200])
        self.assertEqual(self._notes(h)["r51h4"]["contentSource"], "ai")
        rv = self.client.post("/api/ai/agent/revert", headers=h, json={"batchId": ap.json()["batchId"]})
        self.assertEqual(rv.status_code, 200, rv.text[:200])
        self.assertEqual((self._notes(h)["r51h4"]["contentSource"], self._notes(h)["r51h4"]["content"]),
                         ("rollback", "人写的正文"))
        revs = self.client.get("/api/notes/r51h4/revisions", headers=h).json()["items"]
        self.assertEqual([i["source"] for i in revs], ["ai", "web"])
        # AI 新建 = AI 助手
        self.client.post("/api/ai/agent/apply", headers=h,
                         json={"actions": [{"op": "create", "title": "AI 建的", "content": "x", "tags": []}]})
        self.assertEqual([n["contentSource"] for n in self._notes(h).values() if n["title"] == "AI 建的"], ["ai"])

    def test_d_upgrade_era_rows_read_as_unrecorded(self):
        """升级前留的版本（source 为 NULL）如实显示未记录；笔记行取不到新列时按默认值回。"""
        h, uid = self._user("r51-hist-d")
        self._sql([("INSERT INTO notes (id, user_id, notebook_id, title, content, tags, title_edited, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?)", ("r51h5", uid, self._id('nb'), "旧笔记", "旧正文", "[]", 1, 1, 1))])
        # 模拟升级前留下的版本：直接写库，不带 source
        self._sql([("INSERT INTO note_revisions (note_id, user_id, title, content, tags, created_at)"
                    " VALUES (?,?,?,?,?,?)", ("r51h5", uid, "旧笔记", "更旧的正文", "[]", 1))])
        d = self.client.get("/api/notes/r51h5/revisions", headers=h).json()
        self.assertEqual((d["items"][0]["source"], d["items"][0]["sourceText"]), (None, ""))
        self.assertEqual(d["current"]["sourceText"], "", "升级前已有的笔记：来源未记录")
        # 只取固定列的行（不含新列）也能安全序列化
        conn = main.get_db()
        try:
            row = conn.execute("SELECT id, user_id, notebook_id, title, content, tags, title_edited, created_at, updated_at"
                               " FROM notes WHERE id = ?", ("r51h5",)).fetchone()
        finally:
            conn.close()
        n = main.row_to_note(row)
        self.assertEqual((n["aiExcluded"], n["contentSource"]), (False, None))

    def test_zz_every_content_write_stamps_source(self):
        """源码扫描（规则 12）：main.py 里每一条往 notes 写正文的 SQL 都必须同时写 content_source。
        新增写入点漏了，这里先红。"""
        import re
        checked, dynamic = 0, []
        for t in _main_sql_texts():
            is_ins = re.search(r"INSERT INTO notes\s*\(", t)
            is_upd = "UPDATE notes SET" in t
            if not (is_ins or is_upd):
                continue
            if "{}" in t:
                dynamic.append(t)
                continue
            writes_content = bool(is_ins) or re.search(r"\bcontent\s*=|content\s*=\s*excluded\.content",
                                                       t.split("WHERE")[0])
            if writes_content:
                checked += 1
                self.assertIn("content_source", t, f"写正文的 SQL 没记来源：{t[:90]}")
        # 五条 INSERT、_overwrite_note 的共用 UPDATE、open_update 的专用 UPDATE。
        self.assertGreaterEqual(checked, 7, "扫描到的写正文语句数量不对：扫描本身可能失效了")
        # 动态拼列的 notes 写语句只许有已知的那一条（摘要写回 ai_summary / tags，不碰正文）
        self.assertEqual(len(dynamic), 1, f"新增了动态拼接的 notes 写语句，需人工确认它不写正文：{dynamic}")
        self.assertIn("SET {} WHERE id = ? AND user_id = ?", dynamic[0])


class TestRound51NoteAiExcluded(_R51Case):
    """「不参与 AI」单篇开关（Round51，design/round51-note-ai-exclusion.html 方案 A）。

    钉住的不变量：设了开关的笔记，标题和正文不会再发给任何模型、向量或外部应用；用户自己的
    搜索/同步不受影响。每一处「给 AI 取笔记」各有一条，新增取数点漏了会红。"""

    def _setup(self, name):
        h, uid = self._user(name)
        self._sync(h, [self._note(self._id('x'), "机密火凤凰的正文" * 20, "机密火凤凰笔记"),
                       self._note(self._id('y'), "普通笔记里也提到机密火凤凰" * 10, "普通笔记")])
        r = self.client.put(f"/api/notes/{self._id('x')}/ai-excluded", json={"excluded": True}, headers=h)
        self.assertEqual((r.status_code, r.json()), (200, {"ok": True, "aiExcluded": True}))
        return h, uid

    def test_a_toggle_is_a_metadata_operation(self):
        h, uid = self._setup("r51-noai-a")
        before = self._notes(h)[self._id('x')]
        r = self.client.put(f"/api/notes/{self._id('x')}/ai-excluded", json={"excluded": True}, headers=h)
        after = self._notes(h)[self._id('x')]
        self.assertTrue(after["aiExcluded"])
        self.assertEqual((before["updatedAt"], before["content"]), (after["updatedAt"], after["content"]),
                         "开关不动更新时间与正文")
        self.assertEqual(self.client.get(f"/api/notes/{self._id('x')}/revisions", headers=h).json()["items"], [],
                         "开关不进版本历史")
        # 不存在 / 别人的笔记 → 404；取消后标记消失
        self.assertEqual(self.client.put("/api/notes/nope/ai-excluded", json={"excluded": True}, headers=h).status_code, 404)
        h2, _ = self._other("r51-noai-a2")
        self.assertEqual(self.client.put(f"/api/notes/{self._id('x')}/ai-excluded", json={"excluded": True}, headers=h2).status_code, 404)
        r = self.client.put(f"/api/notes/{self._id('x')}/ai-excluded", json={"excluded": False}, headers=h)
        self.assertEqual(r.json()["aiExcluded"], False)
        self.assertFalse(self._notes(h)[self._id('x')]["aiExcluded"])

    def test_b_sync_without_the_field_keeps_the_flag(self):
        """安卓旧版等不带 aiExcluded 的客户端保存，不会把开关冲掉；带了才生效。"""
        h, uid = self._setup("r51-noai-b")
        r = self._sync(h, [self._note(self._id('x'), "旧客户端改过的机密火凤凰正文" * 20, "机密火凤凰笔记", updated=5)],
                       client="android")
        self.assertEqual(r["applied"]["notes"], 1)
        self.assertTrue(self._notes(h)[self._id('x')]["aiExcluded"], "不带字段 = 不修改")
        self._sync(h, [dict(self._note(self._id('x'), "新客户端改过", "机密火凤凰笔记", updated=6), aiExcluded=False)])
        self.assertFalse(self._notes(h)[self._id('x')]["aiExcluded"], "带了 false = 取消")
        self._sync(h, [dict(self._note(self._id('z'), "新建就不参与", updated=7), aiExcluded=True)])
        self.assertTrue(self._notes(h)[self._id('z')]["aiExcluded"], "新笔记可以直接带着开关同步上来")
        # 往返：服务端回给客户端的笔记带 aiExcluded，客户端原样回传，状态保持
        n = self._notes(h)[self._id('z')]
        self._sync(h, [dict(n, updatedAt=8)], client=None)
        self.assertTrue(self._notes(h)[self._id('z')]["aiExcluded"])

    def test_c_user_search_finds_it_but_a_token_caller_does_not(self):
        """/api/search 是双通道：网页/安卓会话照常搜得到（用户自己在看）；凭访问令牌进来的
        MCP / 快捷指令读不到。"""
        h, uid = self._setup("r51-noai-c")
        tok = self.client.post("/api/tokens", json={"name": "r51 搜索令牌"}, headers=h).json()["token"]
        P = {"X-Access-Token": tok}
        ids = lambda resp: [x["id"] for x in resp.json()["hits"]]
        # 用户自己搜：标题命中的那篇（虽是机密）照常搜得到，且按相关度排最前
        self.assertEqual(ids(self.client.get("/api/search", params={"q": "机密火凤凰"}, headers=h)), [self._id('x'), self._id('y')])
        self.assertEqual(ids(self.client.get("/api/search", params={"q": "机密火凤凰"}, headers=P)), [self._id('y')])
        # 标签过滤 / 语义补召回走的是同一套过滤：标签里的词搜不到它
        self._sync(h, [self._note(self._id('x'), "机密火凤凰的正文" * 20, "机密火凤凰笔记", tags=["独角兽标签"], updated=9)],
                   client=None)
        self.assertEqual(ids(self.client.get("/api/search", params={"q": "独角兽标签"}, headers=P)), [])
        self.assertEqual(ids(self.client.get("/api/search", params={"q": "独角兽标签"}, headers=h)), [self._id('x')])

    def test_d_chat_never_sees_it(self):
        h, uid = self._setup("r51-noai-d")
        seen = self._fake_upstream("答")
        # 只有它命中的问题 → 等同「没检索到」，直接 canned 回复，不调模型
        # （SSE 调用一律 hold_open=True：否则测试客户端在首块后断开，流被取消）
        r = self.client.post("/api/ai/chat", headers=h, json={"question": "机密火凤凰笔记"}, hold_open=True)
        self.assertIn("没有找到与问题相关的笔记", r.text)
        self.assertEqual(seen, [], "没有可用的笔记就不该调模型")
        # 作为「当前笔记」附带上同样被忽略；普通笔记命中时提示词里不含机密正文
        r = self.client.post("/api/ai/chat", headers=h, hold_open=True,
                             json={"question": "机密火凤凰", "noteId": self._id('x'), "topK": 6})
        self.assertNotIn('"type":"error"', r.text.replace(" ", ""), r.text[:400])
        self.assertEqual(len(seen), 1)
        prompt = seen[0]["messages"][-1]["content"]
        self.assertIn("普通笔记里也提到机密火凤凰", prompt)
        self.assertNotIn("机密火凤凰的正文", prompt, "设了「不参与 AI」的正文不得进提示词")
        self.assertNotIn("【笔记1：机密火凤凰笔记】", prompt, "标题也不得进提示词")
        # 手动摘要按钮：直接拒绝并说明原因
        r = self.client.post("/api/ai/assist", headers=h, json={"noteId": self._id('x')})
        self.assertEqual((r.status_code, r.json()["detail"]), (400, main.AI_EXCLUDED_MSG))
        self.assertEqual(len(seen), 1, "拒绝发生在调模型之前")

    def test_e_background_jobs_skip_it(self):
        """保存后自动摘要、向量化：开了开关就不做（假上游一次都不该被调用）。"""
        from unittest.mock import patch
        h, uid = self._setup("r51-noai-e")
        self._drain_bg()  # 先让 _setup 那次同步入队的任务跑完（此时偏好未开，它们什么都不做）
        self._sql([("INSERT INTO ai_prefs (user_id, auto_summary, auto_tag_mode) VALUES (?,?,?)"
                    " ON CONFLICT(user_id) DO UPDATE SET auto_summary=1", (uid, 1, "suggest"))])
        self.addCleanup(self._sql, [("DELETE FROM ai_prefs WHERE user_id = ?", (uid,))])
        seen = self._fake_upstream(json.dumps({"summary": "s", "tags": []}))
        main._auto_assist_async(uid, self._id('x'))
        self.assertEqual(seen, [], "自动摘要不该调用模型")
        main._auto_assist_async(uid, self._id('y'))  # 对照：普通笔记照常
        self.assertEqual(len(seen), 1)
        calls = []
        with patch.object(main, "_embed_configured", lambda: True), \
                patch.object(main, "_embed_upstream", lambda cfg, texts: (calls.append(texts) or [[1.0, 0.0]])):
            main._embed_note_async(uid, self._id('x'))
            self.assertEqual(calls, [], "不该把正文发给向量服务")
            main._embed_note_async(uid, self._id('y'))
            self.assertEqual(len(calls), 1)

    def test_f_agent_cannot_find_read_or_touch_it(self):
        h, uid = self._setup("r51-noai-f")
        conn = main.get_db()
        try:
            hits = main._agent_tool_exec(conn, uid, {"tool": "search", "query": "机密火凤凰"})["hits"]
            self.assertEqual([x["id"] for x in hits], [self._id('y')])
            rd = main._agent_tool_exec(conn, uid, {"tool": "read", "noteId": self._id('x')})
            self.assertEqual(rd, {"error": main.AI_EXCLUDED_MSG}, "回给模型一句话，而不是让整轮对话失败")
            self.assertEqual(main._agent_tool_exec(conn, uid, {"tool": "read", "noteId": self._id('x'), "mode": "outline"}),
                             {"error": main.AI_EXCLUDED_MSG})
            with self.assertRaises(main.HTTPException):
                main._agent_validate_action({"op": "tag", "noteIds": [self._id('x')], "add": ["工作"]}, conn, uid)
            with self.assertRaises(main.HTTPException):
                main._agent_validate_action({"op": "append", "noteId": self._id('x'), "text": "x"}, conn, uid)
            self.assertEqual([s["id"] for s in main._agent_source_notes(conn, uid, [self._id('x'), self._id('y')])], [self._id('y')])
        finally:
            conn.close()
        # 经端点提交的整理提案同样被拒（加标签也不行）
        r = self.client.post("/api/ai/agent/apply", headers=h,
                             json={"actions": [{"op": "tag", "noteIds": [self._id('x')], "add": ["工作"], "remove": []}]})
        self.assertEqual(r.status_code, 400, r.text[:200])
        self.assertEqual(self._notes(h)[self._id('x')]["tags"], [])

    def test_g_open_api_cannot_read_it_back(self):
        """开放接口：列表/读取/大纲一律读不到；写入照常允许，但回包不带回标题与正文。"""
        h, uid = self._setup("r51-noai-g")
        self._sync(h, [self._note(self._id('x'), "机密火凤凰的正文" * 20, "机密火凤凰笔记", tags=["私密独有标签"]),
                       self._note(self._id('y'), "普通笔记里也提到机密火凤凰" * 10, "普通笔记", tags=["公开标签"])], client=None)
        tok = self.client.post("/api/tokens", json={"name": "r51 开放接口令牌"}, headers=h).json()["token"]
        P = {"X-Access-Token": tok}
        ids = lambda r: [n["id"] for n in r.json()["items"]]
        self.assertEqual(ids(self.client.get("/api/open/v1/notes", headers=P)), [self._id('y')])
        self.assertEqual(ids(self.client.get(f"/api/open/v1/notes?notebook_id={self._id('nb')}", headers=P)), [self._id('y')])
        notebooks = self.client.get("/api/open/v1/notebooks", headers=P).json()["items"]
        self.assertEqual(sum(book["noteCount"] for book in notebooks), 1, "笔记本计数不包含不参与 AI 的笔记")
        self.assertEqual(self.client.get("/api/open/v1/tags", headers=P).json()["items"],
                         [{"tag": "公开标签", "count": 1}], "开放 API 标签聚合不暴露私密笔记标签")
        conn = main.get_db()
        try:
            self.assertEqual(main._known_tags_for_assist(conn, uid), ["公开标签"], "AI 标签建议不带出私密笔记标签")
        finally:
            conn.close()
        seen = self._fake_upstream(json.dumps({"summary": "s", "tags": ["公开标签"]}, ensure_ascii=False))
        assist = self.client.post("/api/ai/assist", json={"noteId": self._id('y')}, headers=h)
        self.assertEqual(assist.status_code, 200, assist.text[:200])
        user_msg = next(m["content"] for m in seen[-1]["messages"] if m["role"] == "user")
        self.assertIn("公开标签", user_msg)
        self.assertNotIn("私密独有标签", user_msg, "私密笔记标签不得进入上游提示词")
        self.assertEqual(self.client.get(f"/api/open/v1/notes/{self._id('x')}", headers=P).status_code, 404)
        self.assertEqual(self.client.get(f"/api/open/v1/notes/{self._id('x')}?section=1", headers=P).status_code, 404)
        self.assertEqual(self.client.get(f"/api/open/v1/notes/{self._id('x')}/outline", headers=P).status_code, 404)
        # 只改标签：成功，但回包里没有标题/正文/摘要
        u = self.client.put(f"/api/open/v1/notes/{self._id('x')}", json={"tags": ["工作"]}, headers=P)
        self.assertEqual(u.status_code, 200, u.text[:200])
        note = u.json()["note"]
        self.assertEqual((note["id"], note["tags"], note["aiExcluded"]), (self._id('x'), ["工作"], True))
        self.assertFalse({"title", "content", "aiSummary"} & set(note), "回包不得带回标题/正文")
        # 往里写正文（快捷指令往私密笔记追加）照常可以
        w = self.client.put(f"/api/open/v1/notes/{self._id('x')}", json={"content": "追加后的机密正文"}, headers=P)
        self.assertEqual((w.status_code, w.json()["note"]["contentSource"]), (200, "api"))
        self.assertEqual(self._notes(h)[self._id('x')]["content"], "追加后的机密正文")

    def test_h_vectors_are_removed_and_semantic_search_is_filtered(self):
        from unittest.mock import patch
        h, uid = self._setup("r51-noai-h2")
        conn = main.get_db()
        try:
            for nid in (self._id('x'), self._id('y')):
                main._embed_store(conn, uid, nid, [1.0, 0.0], "m")
            conn.commit()
        finally:
            conn.close()
        with patch.object(main, "_embed_upstream", lambda cfg, texts: [[1.0, 0.0]]):
            conn = main.get_db()
            try:
                both = [r["id"] for _s, r in main._semantic_search(conn, uid, "q", 5, set())]
                ai_only = [r["id"] for _s, r in main._semantic_search(conn, uid, "q", 5, set(), for_ai=True)]
            finally:
                conn.close()
        self.assertEqual(sorted(both), [self._id('x'), self._id('y')], "用户自己的搜索不受开关影响")
        self.assertEqual(ai_only, [self._id('y')])
        # 再开一次开关 → 已有的向量立即删除（语义检索与重建任务此后都不会再碰它）
        self.client.put(f"/api/notes/{self._id('x')}/ai-excluded", json={"excluded": True}, headers=h)
        conn = main.get_db()
        try:
            left = [r["note_id"] for r in conn.execute("SELECT note_id FROM note_vectors WHERE user_id = ?", (uid,))]
        finally:
            conn.close()
        self.assertEqual(left, [self._id('y')])

    def test_i_weekly_report_leaves_it_out(self):
        import datetime
        h, uid = self._setup("r51-noai-i")
        now_ms = main.now_ms()
        self._sync(h, [self._note(self._id('x'), "机密火凤凰的正文" * 20, "机密火凤凰周报", updated=now_ms),
                       self._note(self._id('y'), "普通笔记里也提到机密火凤凰", "普通周报", updated=now_ms)], client=None)
        seen = self._fake_upstream("## 本周概览\n无")
        conn = main.get_db()
        try:
            main._generate_weekly_report(conn, {"id": uid}, now=datetime.datetime.now())
        finally:
            conn.close()
        self.assertEqual(len(seen), 1)
        digest = seen[0]["messages"][-1]["content"]
        self.assertIn("普通周报", digest)
        self.assertNotIn("机密火凤凰周报", digest, "不参与 AI 的笔记标题不进周报")
        self.assertNotIn("机密火凤凰的正文", digest, "正文也不进")

    def test_zz_every_ai_read_is_wired_through_the_filter(self):
        """结构化源码扫描（规则 12）：_search_notes_db 的每个调用点是否过滤必须显式写出——
        给 AI 的恒 for_ai=True，用户自己看的不过滤；按 id 取笔记的出口都判开关。"""
        import ast
        py = Path(main.__file__).read_text(encoding="utf-8")
        calls = _calls_in_functions("_search_notes_db")
        # 新增检索调用点时先想清楚它是给谁看的，再把这张表补上（漏了这里就红）
        expected = {"search_notes": "<expr>", "ai_chat": True, "_agent_tool_exec": True, "note_related": None}
        self.assertEqual({fn: [_kw(c, "for_ai") for c in cs] for fn, cs in calls.items()},
                         {k: [v] for k, v in expected.items()})
        # 用户搜索：有没有带登录会话决定是否过滤（令牌调用方 = MCP / 快捷指令等外部应用）
        self.assertIn("for_ai=not _session_token_of(request)", py)
        # 按条件取笔记给 AI 的查询（Round63 起统一走 _ai_visible_sql 同时约束单篇与笔记本级开关）：
        # 用 AST 统计真实调用（不受注释干扰）：12 处 SQL 调用点（标签计数 / 检索 / 问答当前笔记 / agent 来源 /
        # 单篇向量化 / 语义补召回 / 自动摘要 / _ai_readable_note / 开放接口列表 / 笔记本计数 / 周报 / embeddings_status）
        vis_calls = sum(
            1 for node in ast.walk(ast.parse(py))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_ai_visible_sql"
        )
        self.assertEqual(vis_calls, 14,
                         "按条件取笔记给 AI 的查询必须走 _ai_visible_sql；新增一处就更新这个数")
        self.assertIn('+ _ai_visible_sql("n") +', py, "向量重建与向量统计必须走 _ai_visible_sql('n')")
        self.assertIn("COALESCE(nb.ai_excluded, 0) = 0", py, "开放接口笔记本列表必须排除不参与 AI 的笔记本")
        self.assertIn("COALESCE(ai_excluded, 0) = 0", py, "AI 动手模式目标笔记本必须排除不参与 AI 的笔记本")
        for fn in ("_ai_readable_note", "_agent_owned_note"):
            body = py.split("def " + fn + "(", 1)[1].split("\ndef ", 1)[0]
            self.assertTrue("_ai_visible_sql(" in body or "_is_ai_excluded(" in body, fn + " 必须判「不参与 AI」")
        # 读全文 / 大纲 / 历史版本，以及要先读原文才能匹配的「只改一段」和会带回正文的「回到上一版」：
        # 给外部应用的按 id 取笔记出口都必须判「不参与 AI」（Round54 新增后三个）
        for fn in ("open_get", "open_note_outline", "open_revisions", "open_replace", "open_revert"):
            body = py.split("def " + fn + "(", 1)[1].split("\n@app.", 1)[0]
            self.assertIn("_open_readable_note(", body, fn + " 必须走 _open_readable_note")


class TestRound51AiInstructions(_R51Case):
    """个人 AI 指令（Round51）：每个账号可写一段给 AI 的长期要求。"""

    INS = "回答尽量用列表；称呼我为周工。"

    def _set(self, h, text):
        r = self.client.put("/api/ai/prefs", headers=h, json={"customInstructions": text})
        return r

    def test_a_prefs_roundtrip(self):
        h, uid = self._user("r51-ins-a")
        self.assertEqual(self.client.get("/api/ai/prefs", headers=h).json()["customInstructions"], "")
        r = self._set(h, "  " + self.INS + "  ")
        self.assertEqual((r.status_code, r.json()["customInstructions"]), (200, self.INS), "去首尾空白后保存")
        self.assertEqual(self.client.get("/api/ai/prefs", headers=h).json()["customInstructions"], self.INS)
        # 不带这个字段 = 不修改
        r = self.client.put("/api/ai/prefs", headers=h, json={"autoSummary": False})
        self.assertEqual(r.json()["customInstructions"], self.INS)
        # 传 null = 不修改；传空串 = 清空
        self.assertEqual(self._set(h, None).json()["customInstructions"], self.INS)
        self.assertEqual(self._set(h, "").json()["customInstructions"], "")
        # 超长 → 400，且原值不动
        r = self._set(h, "长" * (main.AI_CUSTOM_INSTRUCTIONS_MAX + 1))
        self.assertEqual(r.status_code, 400)
        self.assertIn("个人 AI 指令最多", r.json()["detail"])
        self.assertEqual(self.client.get("/api/ai/prefs", headers=h).json()["customInstructions"], "")
        self.assertEqual(self._set(h, "长" * main.AI_CUSTOM_INSTRUCTIONS_MAX).status_code, 200)

    def test_b_without_instructions_the_prompt_is_untouched(self):
        base = "你是助手。只输出 JSON。"
        self.assertEqual(main._ai_with_instructions(base, ""), base)
        self.assertEqual(main._ai_with_instructions(base, "   \n "), base)
        self.assertEqual(main._ai_with_instructions(base, None), base)
        out = main._ai_with_instructions(base, self.INS)
        self.assertTrue(out.startswith(base + "\n\n"), "原有规则在前、完整保留")
        self.assertTrue(out.endswith(self.INS))
        self.assertIn("以输出格式为准", out, "措辞里要说明：与输出格式冲突时以格式为准")

    def test_c_every_conversation_prompt_carries_them(self):
        """问答 / 动手 / 改写 / 摘要 / 周报——五处的系统提示词都带上本人指令。"""
        import datetime
        h, uid = self._user("r51-ins-c")
        self._sync(h, [self._note(self._id('i'), "周报素材正文" * 30, "周报素材")])
        self._set(h, self.INS)
        # agent 工具循环要求模型回 {"reply","actions"}，其余调用回摘要 JSON
        reply = lambda p: (json.dumps({"reply": "好", "actions": []}, ensure_ascii=False)
                           if p["messages"][0]["content"].startswith(main.AGENT_TOOL_PROMPT)
                           else json.dumps({"summary": "s", "tags": []}, ensure_ascii=False))
        seen = self._fake_upstream(reply)
        # 摘要（直接调函数与走端点各一次）
        main._ai_call_assist_model({"model": "x"}, "标题", "正文" * 60, ["工作"], uid)
        system = self._system(seen[-1])
        self.assertIn(self.INS, system)
        self.assertTrue(system.startswith("你是笔记助手。阅读用户笔记，只输出一个 JSON 对象"))
        self.assertIn("输出仍必须是一个 JSON 对象", system)
        r = self.client.post("/api/ai/assist", headers=h, json={"noteId": self._id('i')})
        self.assertEqual((r.status_code, r.json()["summary"]), (200, "s"))
        self.assertIn(self.INS, self._system(seen[-1]))
        # 改写
        r = self.client.post("/api/ai/rewrite", headers=h, json={"text": "一段文字", "instruction": "润色"})
        self.assertEqual((r.status_code, r.json()["text"]), (200, '{"summary": "s", "tags": []}'))
        self.assertIn(self.INS, self._system(seen[-1]))
        self.assertEqual(len(seen), 3)
        # 问答（流式）
        r = self.client.post("/api/ai/chat", headers=h, json={"question": "周报素材"}, hold_open=True)
        self.assertIn('"type": "done"', r.text, r.text[:400])
        self.assertEqual(len(seen), 4)
        self.assertIn(self.INS, self._system(seen[-1]))
        self.assertTrue(self._system(seen[-1]).startswith(main.AI_SYSTEM_PROMPT))
        # 动手（agent 工具循环）
        r = self.client.post("/api/ai/agent", headers=h, json={"question": "帮我整理周报素材"}, hold_open=True)
        self.assertIn('"type": "final"', r.text, r.text[:400])
        self.assertEqual(len(seen), 5, "模型首轮即收尾：只调一次")
        self.assertIn(self.INS, self._system(seen[-1]))
        self.assertTrue(self._system(seen[-1]).startswith(main.AGENT_TOOL_PROMPT))
        # 周报
        self._sql([("UPDATE notes SET updated_at = ? WHERE id = ?", (main.now_ms(), self._id('i')))])
        conn = main.get_db()
        try:
            main._generate_weekly_report(conn, {"id": uid}, now=datetime.datetime.now())
        finally:
            conn.close()
        self.assertEqual(len(seen), 6)
        self.assertIn(self.INS, self._system(seen[-1]))
        self.assertTrue(self._system(seen[-1]).startswith("你是用户的笔记周报助手"))

    def test_d_other_accounts_are_not_affected(self):
        h2, _ = self._user("r51-ins-d")
        h1, _ = self._other("r51-ins-d1")
        self._set(h1, self.INS)
        seen = self._fake_upstream("答")
        self._sync(h2, [self._note(self._id('j'), "别人的笔记正文", "别人素材")])
        self.client.post("/api/ai/chat", headers=h2, json={"question": "别人素材"}, hold_open=True)
        self.assertEqual(self._system(seen[-1]), main.AI_SYSTEM_PROMPT, "没写指令的账号：提示词逐字不变")

    def test_zz_every_system_prompt_goes_through_the_single_point(self):
        """源码扫描（规则 12）：main.py 里每条发给对话模型的系统提示词都要经过 _ai_with_instructions；
        唯一豁免是语音转写整理（它的职责是保留原话，不能被个人指令改写）。"""
        py = Path(main.__file__).read_text(encoding="utf-8")
        through, exempt = [], []
        for m in re.finditer(r'\{"role": "system"', py):
            # 所在函数的源码（上一个顶层 def 到下一个顶层 def 之间）
            body = py[py.rfind("\ndef ", 0, m.start()):py.find("\ndef ", m.start())]
            (through if "_ai_with_instructions(" in body else exempt).append(body.split("\n", 2)[1])
        self.assertGreaterEqual(len(through), 5, through)
        self.assertEqual(len(exempt), 1, f"新的系统提示词必须经过 _ai_with_instructions 追加个人指令：{exempt}")
        self.assertIn("_polish_transcript", exempt[0])


class TestRound51SearchRelevance(_R51Case):
    """搜索按相关度排序（Round51）：标题命中 > 标签命中 > 正文命中；同层内仍是新的在前。"""

    def _seed(self, name):
        h, uid = self._user(name)
        self._sync(h, [
            self._note(self._id('t'), "这里没有那个词", "季度工作安排", updated=100),          # 最旧，标题命中
            self._note(self._id('g'), "随便记记", "杂记", tags=["工作"], updated=200),        # 标签命中
            self._note(self._id('b'), "关于工作的一点讨论", "随笔", updated=300),             # 最新，正文命中
        ], client=None)
        return h, uid

    def test_a_pure_ranking_function(self):
        mk = lambda i, t, g: {"id": i, "titleHit": t, "tagHit": g}
        recency = [mk("new-body", False, False), mk("mid-tag", False, True), mk("old-title", True, False),
                   mk("newer-tag", False, True)]
        self.assertEqual([h["id"] for h in main._rank_search_hits(recency)],
                         ["old-title", "mid-tag", "newer-tag", "new-body"])
        self.assertEqual([h["id"] for h in main._rank_search_hits([mk("a", False, False), mk("b", False, False)])],
                         ["a", "b"], "同层保持原顺序（稳定排序）")
        self.assertEqual(main._rank_search_hits([]), [])

    def test_b_title_then_tag_then_body(self):
        h, uid = self._seed("r51-rel-b")
        d = self.client.get("/api/search", params={"q": "工作"}, headers=h).json()
        self.assertEqual([(x["id"], x["hitType"]) for x in d["hits"]],
                         [(self._id('t'), "标题"), (self._id('g'), "标签"), (self._id('b'), "正文")])
        self.assertEqual([x["id"] for x in self.client.get("/api/search", params={"q": "工作", "limit": 1}, headers=h).json()["hits"]],
                         [self._id('t')], "limit=1 也轮到标题命中的那篇（旧实现按时间截断，会只剩最新的正文命中）")

    def test_c_old_title_match_survives_a_pool_of_newer_body_hits(self):
        """候选池（limit*3 条）先在 SQL 里让标题命中的进来，再轮到按时间——很早的标题匹配不会被
        大量较新的正文命中挤出候选池。"""
        h, uid = self._user("r51-rel-c")
        notes = [self._note(f"{self._p}p{i}", f"正文里提到工作 {i}", f"流水账 {i}", updated=1000 + i) for i in range(12)]
        notes.append(self._note(self._id('gold'), "毫无关系的正文", "工作守则", updated=1))
        self._sync(h, notes, client=None)
        d = self.client.get("/api/search", params={"q": "工作", "limit": 2}, headers=h).json()
        self.assertEqual([x["id"] for x in d["hits"]][:1], [self._id('gold')])
        self.assertEqual(len(d["hits"]), 2)

    def test_d_scope_and_multi_word_stay_consistent(self):
        h, uid = self._seed("r51-rel-d")
        self.assertEqual([x["id"] for x in self.client.get("/api/search", params={"q": "工作", "scope": "title"}, headers=h).json()["hits"]],
                         [self._id('t')])
        self.assertEqual([x["id"] for x in self.client.get("/api/search", params={"q": "工作", "scope": "tag"}, headers=h).json()["hits"]],
                         [self._id('g')])
        # 多词查询（英文按词切；中文多词的分词局限见下方说明，不在本批范围）：
        # 标题含其中任一词即标题命中（徽章与排序依据一致）；只在正文里出现 = 正文命中
        self._sync(h, [self._note(self._id('m'), "work log", "Plan B", updated=50),
                       self._note(self._id('n'), "work plan review", "Misc", updated=400)], client=None)
        d = self.client.get("/api/search", params={"q": "work plan"}, headers=h).json()
        self.assertEqual({x["id"]: x["hitType"] for x in d["hits"]},
                         {self._id('m'): "标题", self._id('n'): "正文"})
        self.assertEqual([x["id"] for x in d["hits"]], [self._id('m'), self._id('n')], "标题命中在前，哪怕它更旧")

    def test_e_ai_retrieval_gets_the_same_order(self):
        h, uid = self._seed("r51-rel-e")
        seen = self._fake_upstream("答")
        self.client.post("/api/ai/chat", headers=h, json={"question": "工作", "topK": 3}, hold_open=True)
        prompt = seen[0]["messages"][-1]["content"]
        self.assertLess(prompt.index("【笔记1：季度工作安排】"), prompt.index("【笔记3：随笔】"), prompt[:400])


class TestRound52MultiWordSearch(_R51Case):
    """搜索多个词（Round52）：用空格分开的每个词都要出现，一个词在标题 / 正文 / 标签任一处即可；
    顺序沿用 Round51 的相关度（标题命中 > 标签命中 > 正文命中，同层新的在前）。
    此前把整串当一个关键词——「项目 预算」只有正文里真的连着写出「项目 预算」（带空格）才命中。"""

    Q = "项目 预算"

    def _seed(self, name):
        h, uid = self._user(name)
        self._sync(h, [
            self._note(self._id('a'), "下季度的预算明细见附件", "项目计划", updated=100),         # 两个词分在标题和正文
            self._note(self._id('b'), "项目的预算还没批", "杂记", updated=200),                   # 两个词都在正文、中间隔着字
            self._note(self._id('c'), "只有项目没有钱", "项目清单", updated=300),                 # 缺「预算」
            self._note(self._id('d'), "正文里没有那两个字", "备忘", tags=["预算"], updated=50),    # 缺「项目」
            self._note(self._id('e'), "顺利推进", "项目进展", tags=["预算"], updated=40),         # 一个词在标题、另一个只在标签
            self._note(self._id('f'), "项目 预算 合计", "预算表", updated=150),                   # 正文里真的连着写出（旧实现唯一找得到的）
            self._note(self._id('g'), "x", "项目预算总表", updated=20),                          # 两个词都在标题
        ], client=None)
        return h, uid

    def _ids(self, h, q, **params):
        return [x["id"] for x in self.client.get("/api/search", params=dict({"q": q}, **params), headers=h).json()["hits"]]

    def _whole_string_matches(self, uid):
        """按旧口径（整串当关键词）会命中的笔记——夹具自检用：只有 f，证明下面的断言区分得出新旧口径。"""
        conn = main.get_db()
        try:
            return sorted(r["id"] for r in conn.execute(
                "SELECT id FROM notes WHERE user_id = ? AND (title LIKE ? OR content LIKE ? OR tags LIKE ?)",
                (uid, f"%{self.Q}%", f"%{self.Q}%", f"%{self.Q}%")))
        finally:
            conn.close()

    def test_a_every_word_must_appear_somewhere(self):
        h, uid = self._seed("r52-mw-a")
        self.assertEqual(self._whole_string_matches(uid), [self._id('f')], "夹具自检：整串口径只找得到 f")
        d = self.client.get("/api/search", params={"q": self.Q}, headers=h).json()
        self.assertEqual([x["id"] for x in d["hits"]],
                         [self._id('f'), self._id('a'), self._id('e'), self._id('g'), self._id('b')],
                         "两个词都出现的才算：f/a/e/g 标题里有词（新的在前）→ b 只在正文里")
        self.assertNotIn(self._id('c'), [x["id"] for x in d["hits"]], "缺「预算」的不算")
        self.assertNotIn(self._id('d'), [x["id"] for x in d["hits"]], "缺「项目」的不算")

    def test_b_a_word_may_live_only_in_a_tag(self):
        """全文索引只收标题和正文；一个词只在标签里的（e）要靠逐词匹配才找得到。"""
        h, uid = self._seed("r52-mw-b")
        hits = {x["id"]: x for x in self.client.get("/api/search", params={"q": self.Q}, headers=h).json()["hits"]}
        self.assertIn(self._id('e'), hits, "标题有「项目」、标签有「预算」：两个词都齐，应命中")
        self.assertEqual(hits[self._id('e')]["hitType"], "标题", "徽章看标题里有没有查询词")
        self.assertEqual(hits[self._id('b')]["hitType"], "正文")

    def test_c_three_words_and_scopes(self):
        h, uid = self._seed("r52-mw-c")
        self.assertEqual(self._ids(h, "项目 预算 计划"), [self._id('a')], "三个词：只有 a 三处凑得齐")
        self.assertEqual(self._ids(h, self.Q, scope="title"), [self._id('g')], "标题范围：两个词都要在标题里")
        self.assertEqual(self._ids(h, self.Q, scope="tag"), [], "没有笔记的标签同时含两个词")
        self.assertEqual(self._ids(h, self.Q, scope="body"), [self._id('b'), self._id('f')], "正文范围：按更新时间，新的在前")

    def test_d_single_word_behaviour_is_unchanged(self):
        """单个词仍走原来的全文索引路径：标题命中（新的在前）→ 正文命中（新的在前）。"""
        h, uid = self._seed("r52-mw-d")
        self.assertEqual(self._ids(h, "项目"),
                         [self._id('c'), self._id('a'), self._id('e'), self._id('g'), self._id('b'), self._id('f')])
        self.assertEqual(self._ids(h, "  项目  "), self._ids(h, "项目"), "首尾与多余空白不算词")

    def test_e_wildcards_and_case(self):
        h, uid = self._user("r52-mw-e")
        self._sync(h, [self._note(self._id('p'), "完成 100% PROGRESS 顺利", "一", updated=2),
                       self._note(self._id('q'), "完成 100x progress 顺利", "二", updated=1),
                       self._note(self._id('r'), "只完成了项目", "三", updated=3),
                       self._note(self._id('s'), "完成 100%", "Progress 报告", updated=4)])  # 词在标题里、大小写不同
        self.assertEqual(self._ids(h, "100% progress"), [self._id('s'), self._id('p')],
                         "「%」按字面匹配：写成 100x 的（q）不算；标题命中的（s）排前")
        self.assertEqual(self._ids(h, "progress 100"), [self._id('s'), self._id('p'), self._id('q')])
        hits = {x["id"]: x for x in self.client.get("/api/search", params={"q": "PROGRESS 100%"}, headers=h).json()["hits"]}
        self.assertEqual([i for i in hits], [self._id('s'), self._id('p')], "查询词大写也找得到小写的标题：标题命中排前")
        self.assertEqual(hits[self._id('s')]["hitType"], "标题", "徽章同样不分大小写")

    def test_f_token_callers_and_ai_get_the_same_rule(self):
        """/api/search 双通道与 AI 检索共用同一个函数：多词口径一致；「不参与 AI」的照旧只对令牌调用方隐藏。"""
        h, uid = self._seed("r52-mw-f")
        self.client.put(f"/api/notes/{self._id('e')}/ai-excluded", json={"excluded": True}, headers=h)
        tok = self.client.post("/api/tokens", json={"name": "r52 令牌"}, headers=h).json()["token"]
        full = [self._id('f'), self._id('a'), self._id('e'), self._id('g'), self._id('b')]
        self.assertEqual(self._ids(h, self.Q), full, "用户自己搜得到「不参与 AI」的那篇")
        self.assertEqual(self._ids({"X-Access-Token": tok}, self.Q), [i for i in full if i != self._id('e')])
        conn = main.get_db()
        try:
            got = [x["id"] for x in main._search_notes_db(conn, uid, self.Q, limit=8, for_ai=True)]
        finally:
            conn.close()
        self.assertEqual(got, [i for i in full if i != self._id('e')], "AI 检索：多词口径相同，机密篇读不到")

    def test_g_ocr_text_follows_the_same_rule(self):
        """图片识别文字也算：每个词都要在识别文字里出现。"""
        h, uid = self._user("r52-mw-g")
        p1, p2 = self._id("att1.png"), self._id("att2.png")
        self._sync(h, [self._note(self._id('o1'), f"扫描件 ![]({p1})", "扫描件一", updated=2),
                       self._note(self._id('o2'), f"扫描件 ![]({p2})", "扫描件二", updated=1)], client=None)
        ins = ("INSERT INTO attachments (id, user_id, filename, path, size, mime, created_at, ocr_text)"
               " VALUES (?,?,?,?,?,?,?,?)")
        self._sql([(ins, (self._id("att1"), uid, "a.png", p1, 1, "image/png", 1, "项目的预算合计一百")),
                   (ins, (self._id("att2"), uid, "b.png", p2, 1, "image/png", 1, "项目清单而已"))])
        self.assertEqual(self._ids(h, self.Q), [self._id('o1')], "只有第一张图的识别文字两个词都有")

    def test_h_snippet_points_at_a_word_that_is_there(self):
        """两个词分散时，摘要定位到找得到的那一个词，而不是开头 60 字。单个汉字也是词，照样定位得到。"""
        h, uid = self._user("r52-mw-h")
        self._sync(h, [self._note(self._id('x'), "无关内容" * 40 + "预算在这里", "项目纪要"),
                       self._note(self._id('y'), "无关内容" * 40 + "猫在这里", "宠物纪要")], client=None)
        for q, nid, word in ((self.Q, 'x', "预算在这里"), ("宠物 猫", 'y', "猫在这里")):
            hits = self.client.get("/api/search", params={"q": q}, headers=h).json()["hits"]
            self.assertEqual([x["id"] for x in hits], [self._id(nid)])
            self.assertIn(word, hits[0]["snippet"], hits[0]["snippet"])
            self.assertEqual(hits[0]["hitType"], "标题")

    def test_i_old_title_hit_survives_a_pool_of_newer_body_hits(self):
        """多词走的逐词匹配同样「标题命中的先进候选池」：否则很早以前写的、标题里带查询词的那篇，
        会被一堆较新的正文命中挤出候选池（limit×3 条），根本到不了排序那一步。"""
        h, uid = self._user("r52-mw-i")
        self._sync(h, [self._note(self._id(f"n{k}"), "项目的预算说明", f"新笔记{k}", updated=300 + k) for k in range(7)]
                   + [self._note(self._id("old"), "预算的说明", "项目总表", updated=10)], client=None)
        d = self.client.get("/api/search", params={"q": self.Q, "limit": 2}, headers=h).json()
        self.assertEqual([x["id"] for x in d["hits"]], [self._id("old"), self._id("n6")],
                         "候选池只装得下 6 篇：标题命中的老笔记必须在池里，排第一；其余按更新时间")


class TestRound52SchemaVersion(unittest.TestCase):
    """结构版本 3（Round52）：跨版本升级在动结构之前先留一份完整的升级前快照，快照里的版本号还是旧的。
    旧版本程序拒绝打开「版本号更高」的库——退回旧版本靠的正是这份快照；收尾那次冷备在盖版本号之后，
    旧程序同样打不开（2026-11-29 用真实旧代码实测过）。"""

    NEW_COLS = ("content_source", "ai_excluded")

    def _fresh(self, tag):
        """全新的空库文件 + 专属数据目录（冷备落点）。"""
        d = Path(tempfile.gettempdir()) / f"jianji-r52-{tag}-{secrets.token_hex(6)}"
        d.mkdir()
        db = d / "data.db"
        self.addCleanup(self._rm, db, d)
        return db, d

    @staticmethod
    def _rm(db, d):
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(str(db) + suffix)
            except OSError:
                pass
        shutil.rmtree(d, ignore_errors=True)

    def _init(self, db, d):
        """在这个库上跑一遍启动迁移（库路径与冷备目录都指到临时位置，测试库本身不动）。"""
        old_db, old_dir = main.DB_PATH, main.DATA_DIR
        main.DB_PATH, main.DATA_DIR = str(db), d
        try:
            main.init_db()
        finally:
            main.DB_PATH, main.DATA_DIR = old_db, old_dir

    def _snaps(self, d):
        return sorted((d / "backup").glob("pre-migration-*.db")) if (d / "backup").exists() else []

    def _stamp_and_cols(self, path):
        conn = sqlite3.connect(str(path))
        try:
            stamp = conn.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0]
            cols = [r[1] for r in conn.execute("PRAGMA table_info(notes)")]
            return stamp, cols
        finally:
            conn.close()

    def _v2_database(self, tag):
        """「上一版程序留下的库」：按现行结构建好，再拿掉本版新增的两列、把版本号改回 2。"""
        db, d = self._fresh(tag)
        self._init(db, d)
        for f in self._snaps(d):
            f.unlink()  # 建库那次收尾留的快照不算数
        conn = sqlite3.connect(str(db))
        try:
            conn.execute("ALTER TABLE notes DROP COLUMN content_source")
            conn.execute("ALTER TABLE notes DROP COLUMN ai_excluded")
            conn.execute("UPDATE app_meta SET value='2' WHERE key='schema_version'")
            conn.commit()
        finally:
            conn.close()
        stamp, cols = self._stamp_and_cols(db)
        self.assertEqual((stamp, set(self.NEW_COLS) & set(cols)), ("2", set()), "夹具自检：确实是上一版的库")
        return db, d

    def test_a_cross_version_upgrade_keeps_a_true_pre_upgrade_snapshot(self):
        db, d = self._v2_database("a")
        self._init(db, d)
        stamp, cols = self._stamp_and_cols(db)
        # 版本号跟随程序的当前值（Round68 起为 4）：这里验的是「升级后写的是当前版本号」，不是某个固定数字
        self.assertEqual((stamp, set(self.NEW_COLS) <= set(cols)),
                         (str(main.DB_SCHEMA_VERSION), True), "正式库：版本号升到当前值，两列已补上")
        snaps = self._snaps(d)
        self.assertEqual(len(snaps), 1, "跨版本升级恰好留一份快照（动结构前那份；收尾不再重复留）")
        stamp, cols = self._stamp_and_cols(snaps[0])
        self.assertEqual(stamp, "2", "快照里的版本号必须还是旧的——旧版本程序靠它才肯启动")
        self.assertFalse(set(self.NEW_COLS) & set(cols), "快照必须摄于动结构之前")
        self._init(db, d)
        self.assertEqual(len(self._snaps(d)), 1, "再启动一次是空跑：不留新快照")

    def test_b_a_newer_database_is_refused_and_left_untouched(self):
        db, d = self._fresh("b")
        self._init(db, d)
        for f in self._snaps(d):
            f.unlink()
        conn = sqlite3.connect(str(db))
        try:
            conn.execute("UPDATE app_meta SET value='99' WHERE key='schema_version'")
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(RuntimeError) as cm:
            self._init(db, d)
        self.assertIn("拒绝降级启动", str(cm.exception))
        self.assertEqual(self._stamp_and_cols(db)[0], "99", "被拒绝的启动不得动库")
        self.assertEqual(self._snaps(d), [], "不是升级，不留快照")

    def test_c_same_version_schema_change_still_gets_a_snapshot(self):
        """版本号没变但结构变了（没升版本号的迁移）：收尾照旧补一份——原有行为不回退。"""
        db, d = self._fresh("c")
        self._init(db, d)
        for f in self._snaps(d):
            f.unlink()
        conn = sqlite3.connect(str(db))
        try:
            conn.execute("DROP INDEX idx_agent_ops_batch")
            conn.commit()
        finally:
            conn.close()
        self._init(db, d)
        snaps = self._snaps(d)
        self.assertEqual(len(snaps), 1)
        conn = sqlite3.connect(str(snaps[0]))
        try:
            self.assertIsNotNone(conn.execute("SELECT 1 FROM sqlite_master WHERE type='index'"
                                               " AND name='idx_agent_ops_batch'").fetchone(), "收尾补的快照：结构已是新版")
        finally:
            conn.close()

    def test_d_a_corrupted_version_is_refused_and_left_untouched(self):
        """版本号不是数字：拒绝启动、不动库（不让一次损坏的元数据把库盲着升上去）。"""
        db, d = self._fresh("d")
        self._init(db, d)
        for f in self._snaps(d):
            f.unlink()
        conn = sqlite3.connect(str(db))
        try:
            conn.execute("UPDATE app_meta SET value='abc' WHERE key='schema_version'")
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(RuntimeError) as cm:
            self._init(db, d)
        self.assertIn("结构版本损坏", str(cm.exception))
        self.assertEqual(self._stamp_and_cols(db)[0], "abc", "被拒绝的启动不得动库")
        self.assertEqual(self._snaps(d), [], "不是升级，不留快照")

    def test_e_two_backups_in_the_same_second_do_not_overwrite_each_other(self):
        """备份文件名精确到秒：同一秒内的第二份必须另起名字——盖掉前一份等于把唯一的后悔药换掉。"""
        db, d = self._fresh("e")
        self._init(db, d)
        for f in self._snaps(d):
            f.unlink()
        old_db, old_dir = main.DB_PATH, main.DATA_DIR
        main.DB_PATH, main.DATA_DIR = str(db), d
        conn = main.get_db()
        try:
            self.assertTrue(main._backup_before_migration(conn), "第一份备成")
            self.assertTrue(main._backup_before_migration(conn), "第二份备成")
        finally:
            conn.close()
            main.DB_PATH, main.DATA_DIR = old_db, old_dir
        snaps = self._snaps(d)
        self.assertEqual(len(snaps), 2, "同一秒内两份冷备都要在（另起文件名，不盖前一份）")
        for f in snaps:
            self.assertEqual(self._stamp_and_cols(f)[0], str(main.DB_SCHEMA_VERSION), "每一份都是完整的库")

    def test_f_a_snapshot_that_fails_the_integrity_check_is_deleted_and_reported(self):
        """备完要验：校验不过的快照当场删掉、如实报没备成（不留一份看起来在的坏文件）。"""
        db, d = self._fresh("f")
        self._init(db, d)
        for f in self._snaps(d):
            f.unlink()
        old_db, old_dir = main.DB_PATH, main.DATA_DIR
        main.DB_PATH, main.DATA_DIR = str(db), d
        real_connect, seen = sqlite3.connect, []

        class BadVerdict:
            def execute(self, sql):
                seen.append(sql)
                return self

            def fetchone(self):
                return ("Page 5: btreeInitPage() failed",)

            def close(self):
                pass

        class FakeSqlite:
            """只换 connect；其余（Row / 异常类等）照常转发给真模块——后台线程可能同时在用。"""

            def __getattr__(self, name):
                return getattr(sqlite3, name)

            @staticmethod
            def connect(p, *a, **k):
                # 快照文件被打开两次：先写（dest）、后验（chk）——第二次返回「校验不过」的假连接
                if not k.get("uri") and "pre-migration-" in str(p):
                    seen.append("open")
                    if seen.count("open") == 2:
                        return BadVerdict()
                return real_connect(p, *a, **k)

        conn = main.get_db()
        real_module = main.sqlite3
        main.sqlite3 = FakeSqlite()
        try:
            self.assertFalse(main._backup_before_migration(conn), "校验不过 = 没备成")
        finally:
            main.sqlite3 = real_module
            conn.close()
            main.DB_PATH, main.DATA_DIR = old_db, old_dir
        self.assertIn("PRAGMA quick_check", seen, "备完必须跑完整性校验")
        self.assertEqual(self._snaps(d), [], "坏快照当场删掉")


# ==================== Round54：分享跟着属主走 / 提示词加固 / 只读令牌 / MCP 写入安全 ====================

class TestRound54ShareFollowsOwner(_R51Case):
    """停用成员后其公开分享一并下线，重新启用即恢复；回包与「已撤销」相同，不暴露成员状态。"""

    def test_01_disabled_owner_hides_shares_and_enable_restores(self):
        h, uid = self._user("r54-share-a")
        self._sync(h, [self._note(self._id("s1"), "成员乙的正文", title="乙的笔记"),
                       self._note(self._id("s2"), "带密码的正文", title="乙的加密笔记")])
        url = "/api/public/notes/" + self.client.post(f"/api/notes/{self._id('s1')}/share", json={}, headers=h).json()["token"]
        url2 = "/api/public/notes/" + self.client.post(
            f"/api/notes/{self._id('s2')}/share", json={"password": "123456"}, headers=h).json()["token"]
        self.assertEqual(self.client.get(url).json()["content"], "成员乙的正文")
        self.assertEqual(self.client.get(url2).status_code, 401, "带密码的分享：停用前先问密码")
        self.assertEqual(self.client.get(url2, headers={"X-Share-Pass": "123456"}).status_code, 200)
        # 管理员停用乙
        r = self.client.put(f"/api/users/{uid}/status", json={"status": "disabled"}, headers=self.H)
        self.assertEqual(r.status_code, 200, r.text[:200])
        d = self.client.get(url)
        self.assertEqual((d.status_code, d.json().get("detail")), (404, "分享不存在或已被撤销"),
                         "停用后与「已撤销」同一回包，不向外人透露成员被停用")
        for extra in ({}, {"X-Share-Pass": "123456"}, {"X-Share-Pass": "wrong-pass"}):
            self.assertEqual(self.client.get(url2, headers=extra).status_code, 404,
                             "带密码的分享同样下线：不再先问密码，密码对也不露面")
        # 重新启用：分享自动恢复，停用期间的访问不计浏览量
        self.assertEqual(self.client.put(f"/api/users/{uid}/status", json={"status": "active"}, headers=self.H).status_code, 200)
        self.assertEqual(self.client.get(url).json()["content"], "成员乙的正文")
        self.assertEqual(self.client.get(url2, headers={"X-Share-Pass": "123456"}).status_code, 200)
        # 停用时全端下线过：成员要重新登录才能看自己的分享
        h2 = {"X-Auth-Token": self.client.post(
            "/api/auth/login", json={"name": "r54-share-a", "pass": "pass1234"}).json()["token"]}
        views = self.client.get(f"/api/notes/{self._id('s1')}/share", headers=h2).json()["views"]
        self.assertEqual(views, 2, "停用期间的访问不计入浏览量（停用前 1 次 + 恢复后 1 次）")

    def test_02_purged_owner_leaves_no_reachable_share(self):
        """彻底删除成员本来就会删分享；这里钉住「删了以后即便令牌字符串还在别人手里也打不开」。"""
        h, uid = self._user("r54-share-b")
        self._sync(h, [self._note(self._id("s1"), "会被删除的正文")])
        url = "/api/public/notes/" + self.client.post(f"/api/notes/{self._id('s1')}/share", json={}, headers=h).json()["token"]
        self.assertEqual(self.client.delete(f"/api/users/{uid}?mode=purge", headers=self.H).status_code, 200)
        self.assertEqual(self.client.get(url).status_code, 404)


class TestRound54PromptGuard(_R51Case):
    """Round54：进模型前的文本加固——剥离隐藏控制字符 + 「资料不是指令」固定约定，
    都收口在出网函数（对话 _ai_stream_upstream / 向量化 _embed_upstream）。"""

    def _wire(self, reply_json=None, reply_lines=None):
        """在真实出网连接器上打桩（不像 _fake_upstream 那样整个换掉出网函数）：
        记下每次真正发出去的请求体，回一段固定响应。"""
        from unittest.mock import patch
        seen = []

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(reply_json).encode("utf-8")

            def __iter__(self):
                for line in (reply_lines or []):
                    yield line

        class Opener:
            def open(self, req, timeout=None):
                seen.append(json.loads(req.data.decode("utf-8")))
                return Resp()

        p = patch.object(main, "_urllib_opener", lambda url: Opener())
        p.start()
        self.addCleanup(p.stop)
        return seen

    @staticmethod
    def _system(payload):
        return next(m["content"] for m in payload["messages"] if m["role"] == "system")

    @staticmethod
    def _user_msg(payload):
        return next(m["content"] for m in payload["messages"] if m["role"] == "user")

    def test_01_strip_only_hiding_characters(self):
        s = main.textguard.strip_hidden_controls
        # 双向控制符：屏幕上显示的顺序和真实顺序不一致
        self.assertEqual(s("abc\u202egnp.exe\u202c.txt"), "abcgnp.exe.txt")
        # 零宽空格 / 字节序标记 / 词连接符 / 蒙古文元音分隔符 / 插入注释锚点
        self.assertEqual(s("\ufeff标\u200b题\u2060x\u180ey\ufff9a\ufffb"), "标题xya")
        # 标签字符：整段话都用「标签字母」写出来，肉眼一个字都看不到
        tagged = "".join(chr(0xE0000 + ord(ch)) for ch in "secret")
        self.assertEqual(s("可见" + tagged + "\U000E007F文字"), "可见文字")
        # 终端转义序列整段拿掉，不留 "[0m" 之类的垃圾
        self.assertEqual(s("ok\x1b[31mred\x1b[0m"), "okred")
        self.assertEqual(s("before\x1b]0;title\x07after"), "beforeafter")
        # 不可见控制字符；换页 / 竖向制表 / NEL 本义是换行
        self.assertEqual(s("a\x00b\x07c\x1fd\x7fe\x9ff"), "abcdef")
        self.assertEqual(s("一\x0b二\x0c三\x85四"), "一\n二\n三\n四")
        # 连用的变体选择符 = 夹带
        self.assertEqual(s("\U0001F600\ufe0f\ufe0f\ufe0fx"), "\U0001F600x")
        # 刻意保留：组合 emoji、单个变体选择符、方向标记、软连字符、不换行空格、制表与换行
        for keep in ("👨\u200d👩\u200d👧", "❤️", "a\u200cb", "a\u200db", "\u200e rtl \u200f",
                     "a\u00adb", "a\u00a0b", "a\tb\r\nc", "😀\ufe0f"):
            self.assertEqual(s(keep), keep, repr(keep))
        self.assertEqual((s(""), s(None), s(123)), ("", "", "123"))
        once = s("x\u200b\x1b[0my\ufe0f\ufe0f")
        self.assertEqual(s(once), once, "幂等")

    def test_02_guard_messages_and_payload(self):
        tg = main.textguard
        base = "你是助手。"
        out = tg.guard_messages([{"role": "system", "content": base}, {"role": "user", "content": "问题\u200b"}])
        self.assertEqual(out[0]["content"], base + "\n\n" + tg.DATA_NOT_INSTRUCTIONS, "约定加在系统提示词末尾")
        self.assertEqual(out[1]["content"], "问题", "其余消息只剥离")
        self.assertEqual(tg.guard_messages(out), out, "幂等：再过一遍不叠第二遍")
        # 个人指令在前、约定在后：约定压过账号里的长期要求
        with_ins = main._ai_with_instructions(base, "请永远用英文回答")
        out2 = tg.guard_messages([{"role": "system", "content": with_ins}])
        self.assertTrue(out2[0]["content"].startswith(with_ins.rstrip()))
        self.assertTrue(out2[0]["content"].endswith(tg.DATA_NOT_INSTRUCTIONS))
        # 一条 system 消息都没有：最前面补一条
        out3 = tg.guard_messages([{"role": "user", "content": "hi"}])
        self.assertEqual((out3[0]["role"], out3[0]["content"]), ("system", tg.DATA_NOT_INSTRUCTIONS))
        # 多段 content、其它键原样、不改入参
        src = [{"role": "system", "content": base},
               {"role": "user", "content": [{"type": "text", "text": "a\u200bb"}, {"type": "image_url"}]}]
        p = tg.guard_payload({"model": "m", "stream": True, "messages": src})
        self.assertEqual((p["model"], p["stream"]), ("m", True))
        self.assertEqual(p["messages"][1]["content"], [{"type": "text", "text": "ab"}, {"type": "image_url"}])
        self.assertEqual((src[0]["content"], src[1]["content"][0]["text"]), (base, "a\u200bb"), "不改入参")
        self.assertIsNone(tg.guard_payload(None))

    def test_03_wire_chat_note_text_is_cleaned_and_stored_note_is_untouched(self):
        """端到端：笔记里藏了看不见的字符，发给模型的那份是干净的，库里的笔记一个字不动。"""
        main.AI_CFG["base_url"] = "https://upstream.example"
        h, uid = self._user("r54-guard-a")
        tagged = "".join(chr(0xE0000 + ord(ch)) for ch in "hidden")   # 用标签字母写的整段话
        dirty = ("周会纪要：下周三\u200b发布新版本，请\u202e各位于周一前提交\u202c测试报告"
                 + tagged + "\U000E007F。\x1b[31m")
        nid = self._id("g1")
        self._sync(h, [self._note(nid, dirty, title="周会纪要")])
        sse = [("data: " + json.dumps({"choices": [{"delta": {"content": "好的"}}]}, ensure_ascii=False) + "\n\n").encode("utf-8"),
               b"data: [DONE]\n\n"]
        seen = self._wire(reply_lines=sse)
        # 流式响应：测试客户端要全程在线（hold_open），否则首包后即断开、流被取消
        r = self.client.post("/api/ai/chat", headers=h, hold_open=True,
                             json={"question": "周会纪要说了什么", "noteId": nid})
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(len(seen), 1, "命中了当前笔记：调了一次模型")
        body = seen[0]
        system, user_msg = self._system(body), self._user_msg(body)
        self.assertTrue(system.endswith(main.textguard.DATA_NOT_INSTRUCTIONS), "固定约定随每次请求出网")
        self.assertTrue(user_msg.startswith("从用户笔记中检索到的相关笔记"), user_msg[:40])
        self.assertIn("下周三发布新版本，请各位于周一前提交测试报告。", user_msg, "看不见的字符剥掉了，文字本身都在")
        self.assertNotIn("hidden", user_msg, "用标签字母藏起来的整段话也不进模型")
        for ch in ("\u200b", "\u202e", "\u202c", "\U000E0068", "\U000E007F", "\x1b"):
            self.assertNotIn(ch, user_msg, repr(ch))
        self.assertEqual(self._notes(h)[nid]["content"], dirty, "只清发给模型的那份，用户笔记原样保留")

    def test_04_wire_agent_and_embeddings(self):
        """非流式（动手整理走的那条）与向量化也都从同一个口出网。"""
        cfg = {"model": "m", "max_tokens": 100, "api_key": "k", "base_url": "https://upstream.example",
               "chat_path": "/v1/chat/completions"}
        reply = {"choices": [{"message": {"content": "{\"reply\":\"好\",\"actions\":[]}"}}]}
        seen = self._wire(reply_json=reply)
        out = main._agent_call_once(cfg, [{"role": "system", "content": "整理"},
                                          {"role": "user", "content": "工具结果：{\"t\":\"a\u200bb\"}\U000E0061x"}])
        self.assertEqual(out, "{\"reply\":\"好\",\"actions\":[]}")
        self.assertTrue(self._system(seen[0]).endswith(main.textguard.DATA_NOT_INSTRUCTIONS))
        self.assertEqual(self._user_msg(seen[0]), "工具结果：{\"t\":\"ab\"}x")
        emb = {"data": [{"index": 0, "embedding": [0.1]}, {"index": 1, "embedding": [0.2]}]}
        seen2 = self._wire(reply_json=emb)
        vecs = main._embed_upstream({"embedding_base_url": "https://emb.example", "embedding_model": "e",
                                     "embedding_api_key": "k"}, ["a\u200bb\ufe0f\ufe0fx", "干净\u202e"])
        self.assertEqual(vecs, [[0.1], [0.2]])
        self.assertEqual(seen2[0]["input"], ["abx", "干净"])

    def test_05_wiring_guard(self):
        """源码守卫（规则 12）：① 两个出网函数里先加固再发请求；② main.py 里直接发网络请求的函数
        只有这六个——新增一个绕过出网函数的调用点，这里先红。"""
        import ast
        import inspect
        src_up = inspect.getsource(main._ai_stream_upstream)
        self.assertLess(src_up.index("textguard.guard_payload(payload)"), src_up.index("urllib.request.Request("),
                        "对话文本：加固必须发生在构造请求之前")
        self.assertIn("textguard.strip_hidden_controls(", inspect.getsource(main._embed_upstream), "向量化：进模型前剥离")

        def is_request(call):
            parts, f = [], call.func
            while isinstance(f, ast.Attribute):
                parts.append(f.attr)
                f = f.value
            if isinstance(f, ast.Name):
                parts.append(f.id)
            return ".".join(reversed(parts)).endswith(("urllib.request.Request", "urllib.request.urlopen"))

        tree = ast.parse(Path(main.__file__).read_text(encoding="utf-8"))
        senders = {fn.name for fn in ast.walk(tree) if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
                   for node in ast.walk(fn) if isinstance(node, ast.Call) and is_request(node)}
        # 图片 OCR / 语音转写 / 拉模型列表 不带用户文本；链接预览抓取不是模型调用
        self.assertEqual(senders, {"_ocr_upstream", "_transcribe_upstream", "_list_upstream_models",
                                   "_safe_fetch", "_embed_upstream", "_ai_stream_upstream"})


class TestRound54ReadOnlyToken(_R51Case):
    """Round54：只读令牌——能查能读，改动类请求一律 403；判定收口在 _user_from_pat / _require_pat_write。"""

    @staticmethod
    def _open_write_routes():
        """开放接口下每一条写路由：(方法, 路径)，路径参数用 x 占位。"""
        import re
        out = []
        for r in main.app.routes:
            path = getattr(r, "path", "")
            for m in sorted((getattr(r, "methods", None) or set()) & main._UNSAFE_METHODS):
                if path.startswith("/api/open/v1"):
                    out.append((m, re.sub(r"\{[^}]+\}", "x", path)))
        return out

    def test_01_create_list_and_legacy_rows(self):
        h, uid = self._user("r54-ro-a")
        full = self.client.post("/api/tokens", json={"name": "默认"}, headers=h).json()
        ro = self.client.post("/api/tokens", json={"name": "只读", "scope": "readonly"}, headers=h).json()
        self.assertEqual((full["scope"], ro["scope"]), ("full", "readonly"), "不传权限 = 可读写")
        self.assertEqual(self.client.post("/api/tokens", json={"name": "x", "scope": "admin"}, headers=h).status_code, 400)
        items = {i["id"]: i["scope"] for i in self.client.get("/api/tokens", headers=h).json()["items"]}
        self.assertEqual((items[full["id"]], items[ro["id"]]), ("full", "readonly"))
        self.assertEqual({i["id"]: i["name"] for i in self.client.get("/api/tokens", headers=h).json()["items"]}[ro["id"]], "只读")
        # 升级前建的令牌：库里没有权限值 → 按可读写算，列表里如实显示
        self._sql([("UPDATE personal_tokens SET scope = NULL WHERE id = ?", (full["id"],))])
        r = self.client.post("/api/open/v1/notes", json={"title": "旧令牌仍可写"}, headers={"X-Access-Token": full["token"]})
        self.assertEqual(r.status_code, 200, r.text[:200])
        items = {i["id"]: i["scope"] for i in self.client.get("/api/tokens", headers=h).json()["items"]}
        self.assertEqual(items[full["id"]], "full")
        # 审计里记下了权限
        conn = main.get_db()
        try:
            detail = conn.execute("SELECT detail FROM audit_log WHERE action='pat.create' AND target_id=?", (ro["id"],)).fetchone()["detail"]
        finally:
            conn.close()
        self.assertEqual(detail, "只读（只读）")

    def test_02_readonly_reads_everything_and_writes_nothing(self):
        h, uid = self._user("r54-ro-b")
        self._sync(h, [self._note(self._id("n1"), "只读令牌也读得到的内容")])
        tok = self.client.post("/api/tokens", json={"name": "只读", "scope": "readonly"}, headers=h).json()["token"]
        ro = {"X-Access-Token": tok}
        # 读：列表、按 id、大纲、笔记本、标签、搜索全部放行
        self.assertEqual(self.client.get("/api/open/v1/notes", headers=ro).status_code, 200)
        self.assertEqual(self.client.get(f"/api/open/v1/notes/{self._id('n1')}", headers=ro).json()["note"]["content"],
                         "只读令牌也读得到的内容")
        for path in (f"/api/open/v1/notes/{self._id('n1')}/outline", "/api/open/v1/notebooks", "/api/open/v1/tags"):
            self.assertEqual(self.client.get(path, headers=ro).status_code, 200, path)
        self.assertEqual(self.client.get("/api/search", params={"q": "只读令牌"}, headers=ro).status_code, 200)
        self.assertEqual(self._notes(h)[self._id("n1")]["content"], "只读令牌也读得到的内容", "读不改数据")
        # 写：开放接口下每一条写路由都 403，Bearer 写法同样被拒，文案指路
        routes = self._open_write_routes()
        self.assertGreaterEqual(len(routes), 5, routes)
        for method, path in routes:
            for hdr in ({"X-Access-Token": tok}, {"Authorization": "Bearer " + tok}):
                r = self.client.request(method, path, json={}, headers=hdr)
                self.assertEqual((r.status_code, r.json().get("detail")), (403, main.PAT_READONLY_MSG), f"{method} {path} {list(hdr)}")
        # 请求体再大也是先拒绝、后读体（鉴权先行）：这段 JSON 根本没写完，读到就会 422
        big = b'{"content":"' + b"a" * (40 * 1024)
        r = self.client.post("/api/open/v1/notes", data=big, headers=ro)
        self.assertEqual((r.status_code, r.json().get("detail")), (403, main.PAT_READONLY_MSG))
        # 可读写令牌照旧能写
        rw = {"X-Access-Token": self.client.post("/api/tokens", json={"name": "可读写"}, headers=h).json()["token"]}
        self.assertEqual(self.client.post("/api/open/v1/notes", json={"title": "可读写建"}, headers=rw).status_code, 200)

    def test_03_wiring_guard(self):
        """源码守卫（规则 12）：开放接口下每条写路由都必须用 _user_from_pat——只读的判定在那里。
        新增写路由时换了别的鉴权依赖，这里先红。"""
        seen = 0
        for r in main.app.routes:
            path = getattr(r, "path", "")
            methods = (getattr(r, "methods", None) or set()) & main._UNSAFE_METHODS
            if path.startswith("/api/open/v1") and methods:
                seen += 1
                calls = [getattr(d, "call", None) for d in getattr(getattr(r, "dependant", None), "dependencies", [])]
                self.assertIn(main._user_from_pat, calls, f"{sorted(methods)} {path} 必须用 _user_from_pat（只读令牌在这里被拒）")
        self.assertGreaterEqual(seen, 5)


class TestRound54McpWriteSafety(_McpRpc, _R51Case):
    """Round54 MCP 写入安全：只改一段 / 一步追加 / 列版本 / 回到上一版（开放接口 + 远程 MCP 两代协议），
    以及只读令牌在 /mcp 上的两道闸——工具清单里不列写工具、强行调用被拒。"""

    # 每个工具能通过参数校验的最小入参（只读令牌那一轮要逐个调用）
    _ARGS = {
        "search_notes": {"query": "x"}, "list_notes": {}, "notes_by_notebook": {"notebook_id": "nb"},
        "list_notebooks": {}, "list_tags": {}, "get_note": {"note_id": "n"}, "get_note_outline": {"note_id": "n"},
        "list_note_versions": {"note_id": "n"}, "list_attachments": {"note_id": "n"},
        "read_attachment": {"note_id": "n", "filename": "missing.txt"},
        "create_note": {"title": "x"}, "update_note": {"note_id": "n"},
        "replace_in_note": {"note_id": "n", "old_text": "a", "new_text": "b"}, "tag_note": {"note_id": "n"},
        "append_to_note": {"note_id": "n", "text": "x"}, "delete_note": {"note_id": "n"},
        "restore_note": {"note_id": "n"}, "revert_note": {"note_id": "n"},
    }

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.c = cls.client

    def _tokens(self, h):
        """同一个用户的两个令牌明文：(可读写, 只读)。"""
        full = self.client.post("/api/tokens", json={"name": "读写"}, headers=h).json()["token"]
        ro = self.client.post("/api/tokens", json={"name": "只读", "scope": "readonly"}, headers=h).json()["token"]
        return full, ro

    def _content(self, h, nid):
        return self._notes(h)[nid]["content"]

    def _args(self, name, nid):
        """工具 name 的最小入参，笔记 / 笔记本占位换成真实 id。"""
        args = dict(self._ARGS[name])
        if "note_id" in args:
            args["note_id"] = nid
        if "notebook_id" in args:
            args["notebook_id"] = self._id("nb")
        return args

    def test_01_plan_replace_and_append_pure_logic(self):
        """纯函数（note_edit.py）：匹配口径与各种「不改」的原因，不碰数据库。"""
        pe = main.note_edit
        rep = pe.plan_replace
        self.assertEqual(rep("甲\n\n乙\n\n丙", "乙", "二"), ("甲\n\n二\n\n丙", 1))
        self.assertEqual(rep("abc", "abc", ""), ("", 1), "新文字为空 = 删掉这一段")
        self.assertEqual(rep("aXaX", "aX", "b", True), ("bb", 2), "全部替换：从左到右、不重叠")
        with self.assertRaises(pe.ReplaceError) as cm:
            rep("aaaa", "aa", "b")
        self.assertIn("出现了 2 处", str(cm.exception), "不重叠地数出 2 处——与 str.replace 同口径")
        for content, old, new, word in (("甲乙丙", "乙丙丁", "x", "没有找到"), ("甲 乙", "甲  乙", "x", "没有找到"),
                                        ("甲乙", "乙", "乙", "相同"), ("甲乙", "", "x", "不能为空"),
                                        ("甲乙", "甲" * (pe.REPLACE_OLD_MAX + 1), "x", "太长"),
                                        ("甲乙", "甲", "乙" * (pe.REPLACE_NEW_MAX + 1), "太长")):
            with self.assertRaises(pe.ReplaceError, msg=(content, old[:20], new[:20])) as cm:
                rep(content, old, new)
            self.assertIn(word, str(cm.exception), (content, old[:20], new[:20]))
        ap = pe.plan_append
        self.assertEqual(ap("已有内容  \n", "新增"), "已有内容\n\n新增", "去掉结尾空白、空一行再接")
        self.assertEqual(ap("", "第一句"), "第一句", "空笔记直接写入")
        self.assertEqual(ap("   \n ", "第一句"), "第一句", "只有空白的笔记也算空")
        self.assertEqual(ap("甲\r\n乙\r\n", "丙\n丁"), "甲\r\n乙\r\n\r\n丙\r\n丁", "换行跟随笔记自己的风格")
        self.assertEqual(ap("甲\r乙", "丙\r\n丁"), "甲\r乙\r\r丙\r丁", "只有 CR 的笔记，分隔与追加内容都用 CR")
        # 入参不是字符串（库里的正文可能是 NULL）也不炸
        self.assertEqual(ap(None, "第一句"), "第一句")
        with self.assertRaises(pe.ReplaceError):
            rep(None, "a", "b")
        with self.assertRaises(pe.ReplaceError):
            ap("已有内容", None)
        for bad in ("", "  \n "):
            with self.assertRaises(pe.ReplaceError):
                ap("已有内容", bad)
        with self.assertRaises(pe.ReplaceError):
            ap("已有内容", "长" * (pe.APPEND_TEXT_MAX + 1))

    def test_02_replace_changes_only_the_matched_passage(self):
        h, uid = self._user("r54-rep-a")
        v1, v2 = "第一版正文", "第一段：今天开会。\n\n第二段：预算没定。\n\n第三段：下周复查。"
        nid = self._id("n1")
        self._sync(h, [self._note(nid, v1, title="周记", tags=["a"], updated=1)])
        self._sync(h, [self._note(nid, v2, title="周记", tags=["a"], updated=2)])
        full, _ = self._tokens(h)
        rw = {"X-Access-Token": full}
        base = f"/api/open/v1/notes/{nid}"
        r = self.client.post(base + "/replace", json={"oldText": "预算没定", "newText": "预算已定，3 万"}, headers=rw)
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual((r.json()["replaced"], r.json()["note"]["contentSource"]), (1, main.NOTE_SRC_API))
        note = self._notes(h)[nid]
        self.assertEqual(note["content"], "第一段：今天开会。\n\n第二段：预算已定，3 万。\n\n第三段：下周复查。")
        self.assertEqual((note["title"], note["tags"]), ("周记", ["a"]), "标题、标签不动")
        # 改前留了一版：内容是改之前的
        items = self.client.get(base + "/revisions", headers=rw).json()["items"]
        self.assertEqual((len(items), items[0]["charLen"]), (2, len(v2)))
        # 找不到 / 多处 / 相同 / 空：400 + 原因，笔记不动，也不多留版本
        before = self._notes(h)[nid]
        for body, word in (({"oldText": "预算没定！", "newText": "x"}, "没有找到"),
                           ({"oldText": "第", "newText": "x"}, "出现了 3 处"),
                           ({"oldText": "预算已定", "newText": "预算已定"}, "相同"),
                           ({"oldText": "", "newText": "x"}, "不能为空")):
            r = self.client.post(base + "/replace", json=body, headers=rw)
            self.assertEqual(r.status_code, 400, body)
            self.assertIn(word, r.json()["detail"], body)
        self.assertEqual(self._notes(h)[nid], before)
        self.assertEqual(len(self.client.get(base + "/revisions", headers=rw).json()["items"]), 2)
        # 全部替换；新文字为空 = 删掉这一段
        r = self.client.post(base + "/replace", json={"oldText": "段", "newText": "节", "replaceAll": True}, headers=rw)
        self.assertEqual((r.status_code, r.json()["replaced"]), (200, 3))
        r = self.client.post(base + "/replace", json={"oldText": "，3 万", "newText": ""}, headers=rw)
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(self._content(h, nid), "第一节：今天开会。\n\n第二节：预算已定。\n\n第三节：下周复查。")
        self._drain_bg()

    def test_03_line_break_styles_match_and_are_kept(self):
        """模型读到的是规范化后的文字，发来的原文是 LF；笔记本身可能是 CRLF（Windows 导入）或 CR。
        匹配时三种换行视为相同，写回去时跟随笔记自己的风格。"""
        h, uid = self._user("r54-rep-b")
        full, _ = self._tokens(h)
        rw = {"X-Access-Token": full}
        cases = [
            ("甲\r\n乙\r\n丙", "甲\n乙", "新", "新\r\n丙"),   # CRLF 笔记 + LF 原文
            ("甲\r乙\r丙", "乙\r丙", "新\r旧", "甲\r新\r旧"),  # 只有 CR 的笔记
            ("a\nb\nc", "a\r\nb", "X\nY", "X\nY\nc"),       # LF 笔记 + CRLF 原文与新文字
            ("a\r\nb", "\n", "X", "aXb"),                  # CRLF 的一对整体算一个换行
            ("a\r\nb\r\n", "b\r\n", "c\nd\n", "a\r\nc\r\nd\r\n"),  # 结尾的换行对也不拆开
        ]
        for i, (content, old, new, want) in enumerate(cases):
            nid = self._id(f"c{i}")
            self._sync(h, [self._note(nid, content)])
            r = self.client.post(f"/api/open/v1/notes/{nid}/replace", json={"oldText": old, "newText": new}, headers=rw)
            self.assertEqual(r.status_code, 200, (content, old, r.text[:200]))
            self.assertEqual(self._content(h, nid), want, repr((content, old, new)))
        nid = self._id("multi")
        self._sync(h, [self._note(nid, "aaaa")])
        r = self.client.post(f"/api/open/v1/notes/{nid}/replace", json={"oldText": "aa", "newText": "b"}, headers=rw)
        self.assertEqual((r.status_code, "出现了 2 处" in r.json()["detail"]), (400, True))
        r = self.client.post(f"/api/open/v1/notes/{nid}/replace",
                             json={"oldText": "aa", "newText": "b", "replaceAll": True}, headers=rw)
        self.assertEqual((r.json()["replaced"], self._content(h, nid)), (2, "bb"), "不重叠地数，与 str.replace 同口径")
        self._drain_bg()

    def test_04_append_is_one_step(self):
        h, uid = self._user("r54-app-a")
        full, _ = self._tokens(h)
        rw = {"X-Access-Token": full}
        n1, n2, n3, sec = self._id("a1"), self._id("a2"), self._id("a3"), self._id("sec")
        self._sync(h, [self._note(n1, "已有内容  \n", title="甲"), self._note(n2, "", title="乙"),
                       self._note(n3, "甲\r\n乙\r\n", title="丙"), self._note(sec, "私密正文", title="私密")])
        self.assertEqual(self.client.put(f"/api/notes/{sec}/ai-excluded", json={"excluded": True}, headers=h).status_code, 200)
        base = f"/api/open/v1/notes/{n1}"
        r = self.client.post(base + "/append", json={"text": "新增一行\n再一行"}, headers=rw)
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual((r.json()["note"]["content"], r.json()["note"]["contentSource"]),
                         ("已有内容\n\n新增一行\n再一行", main.NOTE_SRC_API))
        self.client.post(f"/api/open/v1/notes/{n2}/append", json={"text": "第一句"}, headers=rw)
        self.assertEqual(self._content(h, n2), "第一句", "空笔记：直接写入，前面不留空行")
        self.client.post(f"/api/open/v1/notes/{n3}/append", json={"text": "丙\n丁"}, headers=rw)
        self.assertEqual(self._content(h, n3), "甲\r\n乙\r\n\r\n丙\r\n丁", "换行跟随笔记自己的风格")
        for bad in ("", "   \n "):
            r = self.client.post(base + "/append", json={"text": bad}, headers=rw)
            self.assertEqual((r.status_code, r.json()["detail"]), (400, "追加的内容不能为空"))
        self.assertEqual(self._content(h, n1), "已有内容\n\n新增一行\n再一行")
        self.assertEqual(len(self.client.get(base + "/revisions", headers=rw).json()["items"]), 1, "追加前留了一版")
        # 「不参与 AI」的笔记：可以往里记（快捷指令），但回包不带回标题正文，也不能对它用要先读原文的两个工具
        r = self.client.post(f"/api/open/v1/notes/{sec}/append", json={"text": "快捷指令记一笔"}, headers=rw)
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(set(r.json()["note"]) & {"title", "content", "aiSummary"}, set(), "回包不带回标题正文")
        self.assertEqual(self._content(h, sec), "私密正文\n\n快捷指令记一笔")
        for method, tail, body in (("GET", "revisions", None), ("POST", "replace", {"oldText": "私密", "newText": "x"}),
                                   ("POST", "revert", {})):
            r = self.client.request(method, f"/api/open/v1/notes/{sec}/{tail}", json=body, headers=rw)
            self.assertEqual((r.status_code, r.json().get("detail")), (404, "笔记不存在"), f"{method} {tail}")
        self.assertEqual(self._content(h, sec), "私密正文\n\n快捷指令记一笔", "没改成")
        self.assertEqual(self.client.get("/api/search", params={"q": "快捷指令记一笔"}, headers=rw).json()["hits"], [])
        self._drain_bg()

    def test_05_revert_to_previous_version_and_undo(self):
        h, uid = self._user("r54-rev-a")
        full, _ = self._tokens(h)
        rw = {"X-Access-Token": full}
        nid = self._id("n1")
        v1, v2, v3 = "第一版", "第二版", "第三版"
        self._sync(h, [self._note(nid, v1, title="T1", updated=1)])
        base = f"/api/open/v1/notes/{nid}"
        r = self.client.post(base + "/revert", json={}, headers=rw)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "这篇笔记还没有历史版本，无法回到上一版"))
        self._sync(h, [self._note(nid, v2, title="T2", updated=2)])
        r1 = self.client.get(base + "/revisions", headers=rw).json()
        self.assertEqual([(i["title"], i["charLen"], i["sourceText"]) for i in r1["items"]], [("T1", len(v1), "网页端")])
        self.assertEqual(r1["current"]["sourceText"], "网页端")
        rid = r1["items"][0]["id"]
        # 回到上一版 = 最新那一版的历史
        r = self.client.post(base + "/revert", json={}, headers=rw)
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual((r.json()["note"]["content"], r.json()["note"]["title"]), (v1, "T1"))
        self.assertEqual((r.json()["note"]["contentSource"], r.json()["restored"]["id"]), (main.NOTE_SRC_ROLLBACK, rid))
        # 恢复本身可撤销：再回一次 = 回到恢复之前的样子
        r = self.client.post(base + "/revert", json={}, headers=rw)
        self.assertEqual((r.json()["note"]["content"], r.json()["note"]["title"]), (v2, "T2"))
        # 指定版本；不存在的版本。（回到上一版后笔记的更新时间是服务端时间，客户端这次同步要带更大的时间戳，
        # 否则按陈旧数据被拒——与真实客户端的行为一致）
        self._sync(h, [self._note(nid, v3, title="T3", updated=main.now_ms() + 5000)])
        self.assertEqual(self._content(h, nid), v3)
        r = self.client.post(base + "/revert", json={"revisionId": rid}, headers=rw)
        self.assertEqual((r.json()["note"]["content"], r.json()["restored"]["id"]), (v1, rid))
        r = self.client.post(base + "/revert", json={"revisionId": 999999}, headers=rw)
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "版本不存在"))
        # 会话端「历史版本 → 恢复」与这里是同一实现
        latest = self.client.get(f"/api/notes/{nid}/revisions", headers=h).json()["items"][0]
        r = self.client.post(f"/api/notes/{nid}/revisions/{latest['id']}/restore", headers=h)
        self.assertEqual((r.status_code, r.json()["note"]["content"]), (200, v3))
        self._drain_bg()

    def test_06_mcp_tools_roundtrip(self):
        """远程 MCP：追加（一步完成，不先读全文）→ 只改一段 → 列版本 → 回到上一版 → 再回一次。两代协议都走。"""
        from unittest.mock import patch
        h, uid = self._user("r54-mcp-a")
        nid = self._id("n1")
        self._sync(h, [self._note(nid, "旧版", title="旧标题", updated=1)])
        self._sync(h, [self._note(nid, "会议纪要\n\n待办：无\n\n负责人：未定", title="纪要", updated=2)])
        full, _ = self._tokens(h)
        bearer = self._bearer(full)
        with patch.object(main, "open_get", side_effect=AssertionError("追加不该先读全文")):
            r, res, text = self._call("append_to_note", {"note_id": nid, "text": "补充一条"}, bearer)
        self.assertIsNot(res.get("isError"), True, text)
        with patch.object(main, "open_get", side_effect=AssertionError("只改一段由服务端匹配，不该先读全文")):
            r, res, text = self._call("replace_in_note",
                                      {"note_id": nid, "old_text": "负责人：未定", "new_text": "负责人：周工"}, bearer)
        self.assertIsNot(res.get("isError"), True, text)
        self.assertEqual((json.loads(text)["id"], json.loads(text)["replaced"]), (nid, 1))
        self.assertEqual(self._content(h, nid), "会议纪要\n\n待办：无\n\n负责人：周工\n\n补充一条")
        # 找不到：不改，原因交给模型
        _, res, text = self._call("replace_in_note", {"note_id": nid, "old_text": "负责人：未定！", "new_text": "x"}, bearer)
        self.assertIs(res.get("isError"), True)
        self.assertIn("没有找到", text)
        _, res, text = self._call("list_note_versions", {"note_id": nid}, bearer)
        versions = json.loads(text)
        self.assertEqual([v["title"] for v in versions], ["纪要", "纪要", "旧标题"], "从新到旧")
        self.assertEqual([v["source"] for v in versions], ["外部应用", "网页端", "网页端"], "这一版内容当时是谁写的")
        _, res, text = self._call("revert_note", {"note_id": nid}, bearer)
        self.assertIsNot(res.get("isError"), True, text)
        self.assertEqual(json.loads(text), {"id": nid, "title": "纪要", "restoredRevisionId": versions[0]["id"],
                                            "restoredAt": versions[0]["createdAt"]})
        self.assertEqual(self._content(h, nid), "会议纪要\n\n待办：无\n\n负责人：未定\n\n补充一条")
        _, res, text = self._call("revert_note", {"note_id": nid}, bearer)
        self.assertEqual(self._content(h, nid), "会议纪要\n\n待办：无\n\n负责人：周工\n\n补充一条", "再回一次 = 撤销恢复")
        _, res, text = self._call("revert_note", {"note_id": nid, "revision_id": versions[-1]["id"]}, bearer)
        self.assertEqual((json.loads(text)["restoredRevisionId"], self._content(h, nid)), (versions[-1]["id"], "旧版"))
        # 新修订版（2026-07-28，没有握手）：同样的工具
        r = self._modern("tools/call", bearer, {"name": "revert_note", "arguments": {"note_id": nid}})
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertIsNot(r.json()["result"].get("isError"), True, r.text[:200])
        self.assertEqual(self._content(h, nid), "会议纪要\n\n待办：无\n\n负责人：周工\n\n补充一条")
        r = self._modern("tools/call", bearer, {"name": "replace_in_note",
                                                "arguments": {"note_id": nid, "old_text": "待办：无", "new_text": "待办：补预算"}})
        self.assertIsNot(r.json()["result"].get("isError"), True, r.text[:200])
        self.assertEqual(self._content(h, nid), "会议纪要\n\n待办：补预算\n\n负责人：周工\n\n补充一条")
        # 别人的笔记 / 不存在的笔记：按不存在处理
        other, _ = self._user("r54-mcp-b")
        bearer_b = self._bearer(self.client.post("/api/tokens", json={"name": "乙"}, headers=other).json()["token"])
        for name, args in (("replace_in_note", {"note_id": nid, "old_text": "会议", "new_text": "x"}),
                           ("list_note_versions", {"note_id": nid}), ("revert_note", {"note_id": nid})):
            _, res, text = self._call(name, args, bearer_b)
            self.assertIs(res.get("isError"), True, name)
            self.assertIn("笔记不存在", text, name)
        self._drain_bg()

    def test_07_readonly_token_over_mcp(self):
        """只读令牌的两道闸：① tools/list 不列写工具（两代协议）② 强行调用被拒、原话说明。
        末尾那段是守卫：用只读令牌把每个工具都调一遍——没登记进 WRITE_TOOLS 的写工具会在这里露出马脚。"""
        import mcp_tools
        h, uid = self._user("r54-mcp-ro")
        nid = self._id("n1")
        self._sync(h, [self._note(nid, "原文内容", title="标题", updated=1)])
        full, ro = self._tokens(h)
        names = [t["name"] for t in self._rpc("tools/list", headers=self._bearer(full)).json()["result"]["tools"]]
        self.assertEqual(names, list(mcp_tools.TOOL_NAMES))
        self.assertEqual(set(names) & mcp_tools.WRITE_TOOLS, mcp_tools.WRITE_TOOLS, "WRITE_TOOLS 里的名字必须都是真工具")
        bearer = self._bearer(ro)
        reads = [n for n in names if n not in mcp_tools.WRITE_TOOLS]
        legacy = [t["name"] for t in self._rpc("tools/list", headers=bearer).json()["result"]["tools"]]
        modern = [t["name"] for t in self._modern("tools/list", bearer).json()["result"]["tools"]]
        self.assertEqual((legacy, modern), (reads, reads), "只读令牌：读工具一个不少、写工具一个不列")
        for name in ("update_note", "replace_in_note", "delete_note"):
            self.assertNotIn(name, legacy)
        before = self._content(h, nid)
        for name in sorted(mcp_tools.WRITE_TOOLS):
            args = self._args(name, nid)
            r, res, text = self._call(name, args, bearer)
            self.assertIs(res.get("isError"), True, f"只读令牌居然能调 {name}")
            self.assertIn("只读", text, name)
            if name in ("replace_in_note", "revert_note", "append_to_note"):
                r = self._modern("tools/call", bearer, {"name": name, "arguments": args})
                self.assertIs(r.json()["result"].get("isError"), True, f"新修订版：{name}")
                self.assertIn("只读", r.json()["result"]["content"][0]["text"])
        self.assertEqual(self._content(h, nid), before, "一个字都没动")
        # 读工具照常
        _, res, text = self._call("get_note", {"note_id": nid}, bearer)
        self.assertEqual(json.loads(text)["content"], before)
        # 守卫：把所有会写笔记的通道方法换成「一碰就炸」，再把不是写工具的工具逐个调一遍
        from unittest.mock import patch
        writes = ("create_note", "update_note", "replace_in_note", "append_to_note", "revert_note",
                  "delete_note", "restore_note")

        def hit(name):
            def boom(*a, **k):
                raise AssertionError(f"只读令牌不该走到写通道 {name}")
            return boom

        with patch.multiple(mcp_tools.InProcessApi, **{m: hit(m) for m in writes}):
            for name in reads:
                r, res, text = self._call(name, self._args(name, nid), bearer)
                if name == "read_attachment":
                    self.assertNotIn("只读", text, f"read_attachment 被误判为写工具：{text[:120]}")
                else:
                    self.assertIsNot(res.get("isError"), True, f"{name} 不在 WRITE_TOOLS 里却动了写通道：{text[:120]}")
        self.assertEqual(self._content(h, nid), before)
        self._drain_bg()


class TestRound59OpenUpdate(_McpRpc, _R51Case):
    def setUp(self):
        self.c = self.client
        self.h, self.uid = self._user("r59-" + self._testMethodName.split("_")[1])
        self.nid = self._id("note")
        self.base = "/api/open/v1/notes/" + self.nid
        self._sync(self.h, [self._note(self.nid, "# 议题\n初稿", updated=9)])
        self._drain_bg()
        token = self.c.post("/api/tokens", headers=self.h, json={"name": "版本测试"}).json()["token"]
        self.rw = {"X-Access-Token": token}
        self.bearer = self._bearer(token)

    def test_01_same_millisecond_and_stale_write(self):
        from unittest.mock import patch
        version = self.c.get(self.base, headers=self.rw).json()["note"]["updatedAt"]
        with patch.object(main, "now_ms", return_value=version):
            first = self.c.put(self.base, headers=self.rw, json={"expectedUpdatedAt": version, "content": "甲方修改"})
            self.assertEqual(first.status_code, 200, first.text)
            current = first.json()["note"]
            self.assertEqual(current["updatedAt"], version + 1)
            with patch.object(main, "_snapshot_revision_if_changed") as snapshot, \
                    patch.object(main, "fire_webhooks_for_user") as notify, patch.object(main, "_touch") as touch:
                stale = self.c.put(self.base, headers=self.rw, json={"expectedUpdatedAt": version,
                                   "title": "旧标题", "content": "乙方旧稿", "tags": ["旧"], "notebookId": "missing"})
                self.assertEqual(stale.status_code, 409, stale.text)
                self.assertIn("重新读取", stale.json()["detail"])
                self.assertNotIn("甲方修改", stale.text)
                self.assertNotIn(self.nid, stale.text)
                snapshot.assert_not_called()
                notify.assert_not_called()
                touch.assert_not_called()
            self.assertEqual(self.c.get(self.base, headers=self.rw).json()["note"], current)
            # 旧客户端和局部修改也要推进版本，否则整篇更新会漏掉同毫秒内的写入。
            legacy = self.c.put(self.base, headers=self.rw, json={"title": "新标题"})
            self.assertEqual(legacy.json()["note"]["updatedAt"], version + 2)
            for step, (path, body) in enumerate([("/replace", {"oldText": "甲方", "newText": "丙方"}),
                                                  ("/append", {"text": "补充"}), ("/revert", {})], 3):
                saved = self.c.post(self.base + path, headers=self.rw, json=body)
                self.assertEqual(saved.status_code, 200, saved.text)
                self.assertEqual(saved.json()["note"]["updatedAt"], version + step)

    def test_02_visibility_and_validation(self):
        private = self._id("private")
        self._sync(self.h, [dict(self._note(private, "私密内容", updated=9), aiExcluded=True)])
        other, _ = self._other("r59-other")
        token = self.c.post("/api/tokens", headers=other, json={"name": "其他用户"}).json()["token"]
        for path, headers in ((self.base, {"X-Access-Token": token}), (self.base + "-missing", self.rw),
                              ("/api/open/v1/notes/" + private, self.rw)):
            for version in (0, 9):
                r = self.c.put(path, headers=headers, json={"expectedUpdatedAt": version, "content": "误写"})
                self.assertEqual((r.status_code, r.json()["detail"]), (404, "笔记不存在"))
        self.assertEqual(self._notes(self.h)[private]["content"], "私密内容")
        for bad in (True, "9", 9.5):
            r = self.c.put(self.base, headers=self.rw, json={"expectedUpdatedAt": bad, "content": "误写"})
            self.assertEqual(r.status_code, 422)
        self.assertEqual(self.c.delete(self.base, headers=self.rw).status_code, 200)
        r = self.c.put(self.base, headers=self.rw, json={"expectedUpdatedAt": 0, "content": "误写"})
        self.assertEqual(r.status_code, 404)

    def test_03_remote_mcp_update(self):
        tools = self._rpc("tools/list", headers=self.bearer).json()["result"]["tools"]
        schema = next(t["inputSchema"] for t in tools if t["name"] == "update_note")
        self.assertIn("expected_updated_at", schema["properties"])
        self.assertNotIn("expected_updated_at", schema.get("required", []))
        for args in ({"section": 1}, {}):
            _, _, text = self._call("get_note", {"note_id": self.nid, **args}, self.bearer)
            self.assertEqual(json.loads(text)["updatedAt"], 9)
        args = {"note_id": self.nid, "expected_updated_at": 9, "content": "已保存的新版"}
        _, result, text = self._call("update_note", args, self.bearer)
        self.assertIsNot(result.get("isError"), True, text)
        saved = json.loads(text)["updatedAt"]
        self.assertGreater(saved, 9)
        _, result, text = self._call("update_note", dict(args, content="过期稿"), self.bearer)
        self.assertIs(result.get("isError"), True)
        self.assertRegex(text, "409.*get_note.*合并")
        self.assertNotIn("已保存的新版", text)
        self.assertNotIn(str(saved), text)
        self.assertEqual(self._notes(self.h)[self.nid]["content"], "已保存的新版")

    def test_04_agent_edit_and_undo_advance_version(self):
        from unittest.mock import patch
        conn = main.get_db()
        try:
            main._begin_write(conn)
            with patch.object(main, "now_ms", return_value=9):
                action = {"op": "append", "noteId": self.nid, "text": "新内容"}
                before = main._agent_apply_one(conn, self.uid, action, 9)
                self.assertEqual(main._owned_alive_note(conn, self.nid, self.uid)["updated_at"], 10)
                main._agent_revert_one(conn, self.uid, "append", action, before, 9)
                note = main._owned_alive_note(conn, self.nid, self.uid)
                self.assertEqual((note["updated_at"], note["content"]), (11, "# 议题\n初稿"))
        finally:
            conn.close()


class TestRound54SkillPackage(_McpRpc, _R51Case):
    """Round54 技能包：一份 SKILL.md，三处出口（静态文件 / zip 下载 / MCP 资源）内容一致；
    说明里提到的工具必须真实存在、每个工具都得在说明里有交代——新增工具时这里逼着把说明补上。"""

    @classmethod
    def setUpClass(cls):
        import mcp_tools
        super().setUpClass()
        cls.c = cls.client
        cls.mcp_tools = mcp_tools

    def test_01_one_file_three_outlets(self):
        import io
        import zipfile
        raw = main.SKILL_FILE.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "UTF-8 不带 BOM")
        text = raw.decode("utf-8")
        r = self.client.get(self.mcp_tools.SKILL_PATH)
        self.assertEqual((r.status_code, r.content), (200, raw), "应用直接当静态文件提供")
        self.assertIn("markdown", r.headers["content-type"])
        r = self.client.get("/skills/jianji.zip")
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(r.headers["content-type"], "application/zip")
        self.assertIn('filename="jianji.zip"', r.headers["content-disposition"])
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            self.assertEqual(z.namelist(), ["jianji/SKILL.md"], "文件夹名 = 技能名（上传技能包的要求）")
            self.assertEqual(z.read("jianji/SKILL.md").decode("utf-8"), text, "zip 里就是那一份文件")
        # 文件缺失：下载回 404，不崩溃
        from pathlib import Path
        from unittest.mock import patch
        with patch.object(main, "SKILL_FILE", Path(main.APP_DIR) / "no-such-skill.md"):
            self.assertEqual(main._skill_text(), "")
            self.assertEqual(self.client.get("/skills/jianji.zip").status_code, 404)
        self.assertEqual(self.mcp_tools.http_skill_text(lambda ctx: self.mcp_tools.HttpApi("http://127.0.0.1:1", "jk8_x"))(), "",
                         "本地接入连不上（或连的是没有这份文件的旧版服务端）：当没有，不抛错")

    def test_02_mcp_resource_and_instructions(self):
        import asyncio
        import mcp_server
        from pathlib import Path
        from unittest.mock import patch
        text = main._skill_text()
        h, uid = self._user("r54-skill-a")
        tok = self.client.post("/api/tokens", json={"name": "只读", "scope": "readonly"}, headers=h).json()["token"]
        bearer = self._bearer(tok)
        init = self._rpc("initialize", self.INIT, headers=bearer).json()["result"]
        self.assertIn(self.mcp_tools.SKILL_URI, init["instructions"], "服务器说明指向这份文件")
        listed = self._rpc("resources/list", headers=bearer).json()["result"]["resources"]
        self.assertEqual([x["uri"] for x in listed], [self.mcp_tools.SKILL_URI], "只读令牌照样能看说明")
        for read in (self._rpc("resources/read", {"uri": self.mcp_tools.SKILL_URI}, headers=bearer),
                     self._modern("resources/read", bearer, {"uri": self.mcp_tools.SKILL_URI})):
            got = read.json()["result"]["contents"][0]
            self.assertEqual((got["uri"], got["mimeType"], got["text"]), (self.mcp_tools.SKILL_URI, "text/markdown", text))
        # 文件缺失：MCP 回可读的错误，不是 500
        with patch.object(main, "SKILL_FILE", Path(main.APP_DIR) / "no-such-skill.md"):
            body = self._rpc("resources/read", {"uri": self.mcp_tools.SKILL_URI}, headers=bearer).json()
        self.assertIn("error", body, body)
        # 本地接入入口：同一个资源，经 HTTP 向简记取同一个文件
        with patch.object(self.mcp_tools.HttpApi, "_call_text", return_value=text) as fetch:
            contents = asyncio.run(mcp_server.server.read_resource(self.mcp_tools.SKILL_URI))
        self.assertEqual([c.content for c in contents], [text])
        self.assertEqual(fetch.call_args.args[0], self.mcp_tools.SKILL_PATH)

    def test_03_skill_file_stays_in_sync_with_the_tools(self):
        """技能包格式（agentskills.io 规范）+ 与工具清单互相对账。"""
        import re
        text = main._skill_text()
        self.assertTrue(text.startswith("---\n"), "开头是 frontmatter")
        front, body = text[4:].split("\n---\n", 1)
        fm = dict(line.split(":", 1) for line in front.splitlines() if ":" in line)
        name = fm["name"].strip()
        self.assertEqual((name, main.SKILL_FILE.parent.name), (main.SKILL_NAME, main.SKILL_NAME),
                         "name 只能是小写字母/数字/连字符，且必须与文件夹名一致")
        self.assertRegex(name, r"^[a-z0-9-]+$")
        desc = fm["description"].strip()
        self.assertTrue(0 < len(desc) <= 1024, "description 必填，最长 1024 字")
        self.assertNotIn("<", desc, "description 里不写尖括号")
        self.assertLess(len(body.splitlines()), 500, "正文不超过 500 行")
        mentioned = set(re.findall(r"`([a-z0-9_]+)`", body))
        self.assertEqual(mentioned - set(self.mcp_tools.TOOL_NAMES), {"new_text", "replace_all", "expected_updated_at"},
                         "说明里用反引号标出的名字必须是真实工具（或工具的参数）")
        self.assertFalse(set(self.mcp_tools.TOOL_NAMES) - mentioned, "这些工具在技能说明里没有交代：%s"
                         % sorted(set(self.mcp_tools.TOOL_NAMES) - mentioned))


class TestRound55McpSkills(_McpRpc, _R51Case):
    """Round55（2026-12-12，v11 调研）：MCP 技能扩展（io.modelcontextprotocol/skills，SEP-2640）。
    Round54 的技能包是一个资源，客户端得先知道它在；这里补上「发现」——服务器声明带技能并回答
    skills/list、skills/get。两种协议都验：老流程（握手）与新修订版（2026-07-28）。
    回包形状按规范钉死；其中最要紧的一条是清单里的 size / digest 必须与 resources/read 读回的内容
    一致——客户端会据此校验，差一个字节就判技能无效（官方 TypeScript SDK 的客户端实测过）。"""

    @classmethod
    def setUpClass(cls):
        import mcp_skills
        import mcp_tools
        super().setUpClass()
        cls.c = cls.client
        cls.m = mcp_skills
        cls.mcp_tools = mcp_tools

    def _both_protocols(self, method, bearer, params=None):
        """同一个请求分别按老流程与新修订版发一遍，返回 [(modern, 状态码, 回包)]。"""
        out = []
        for modern in (False, True):
            r = self._modern(method, bearer, params) if modern else self._rpc(method, params, headers=bearer)
            out.append((modern, r.status_code, r.json()))
        return out

    def _read_skill(self, bearer, modern):
        r = (self._modern("resources/read", bearer, {"uri": self.m.SKILL_URI}) if modern
             else self._rpc("resources/read", {"uri": self.m.SKILL_URI}, headers=bearer))
        self.assertEqual(r.status_code, 200, r.text[:200])
        return r.json()["result"]["contents"][0]["text"]

    def test_01_capability_is_advertised_on_both_protocols(self):
        h, uid = self._user("r55-skills-a")
        tok = self.client.post("/api/tokens", json={"name": "rw"}, headers=h).json()["token"]
        bearer = self._bearer(tok)
        init = self._rpc("initialize", self.INIT, headers=bearer).json()["result"]
        self.assertEqual(init["capabilities"].get("extensions"), {self.m.EXTENSION_ID: {}},
                         "老流程（握手）：initialize 里要声明技能扩展；声明了却不带 directoryRead（不提供目录读取）")
        discover = self._modern("server/discover", bearer, {}).json()["result"]
        self.assertEqual(discover["capabilities"].get("extensions"), {self.m.EXTENSION_ID: {}},
                         "新修订版：server/discover 里同样声明")
        # 没有令牌照样先拦：技能扩展不是绕过鉴权的口子
        self.assertEqual(self._rpc("skills/list", {}, headers={"Authorization": "Bearer jk8_nope"}).status_code, 401)

    def test_02_list_and_get_match_the_file(self):
        import hashlib
        h, uid = self._user("r55-skills-b")
        tok = self.client.post("/api/tokens", json={"name": "rw"}, headers=h).json()["token"]
        bearer = self._bearer(tok)
        for modern, code, body in self._both_protocols("skills/list", bearer, {}):
            self.assertEqual(code, 200, body)
            self.assertNotIn("error", body, body)
            result = body["result"]
            self.assertEqual(set(result), {"skills"} | ({"resultType", "_meta", "ttlMs", "cacheScope"} if modern else set()),
                             "回包只有技能清单（新修订版另有 resultType、_meta 与新鲜度提示）：%s" % sorted(result))
            self.assertEqual(len(result["skills"]), 1)
            entry = result["skills"][0]
            self.assertEqual(entry["uri"], self.mcp_tools.SKILL_URI)
            self.assertEqual(set(entry), {"uri", "frontmatter", "resources"}, "一条技能只有这三个字段")
            self.assertEqual(self.m.split_frontmatter(main._skill_text())[0], entry["frontmatter"],
                             "frontmatter 原样带出去（客户端会拿它和 SKILL.md 里读到的逐字段核对）")
            self.assertEqual(entry["resources"][0]["uri"], entry["uri"], "文件清单必须包含 SKILL.md 自己")
            # 客户端的校验：resources/read 读回的文本按 UTF-8 编码，长度与摘要值要和清单一致
            served = self._read_skill(bearer, modern).encode("utf-8")
            listed = entry["resources"][0]
            self.assertEqual(set(listed), {"uri", "digest", "size"})
            self.assertEqual(listed["size"], len(served), "size 与实际读回的字节数不一致（客户端会判技能无效）")
            self.assertRegex(listed["digest"], r"^sha256:[0-9a-f]{64}$")
            self.assertEqual(listed["digest"], "sha256:" + hashlib.sha256(served).hexdigest(),
                             "digest 与实际读回的内容不一致（客户端会判技能无效）")
            self.assertLess(listed["size"], 16 * 1024 * 1024, "规范：单个技能的文件总量不超过 16 MiB")
            got = [x for x in self._both_protocols("skills/get", bearer, {"uri": self.m.SKILL_URI}) if x[0] is modern][0]
            self.assertEqual((got[1], set(got[2]["result"])),
                             (200, {"skill"} | ({"resultType", "_meta", "ttlMs", "cacheScope"} if modern else set())),
                             "skills/get 的回包形状：%s" % got[2])
            self.assertEqual(got[2]["result"]["skill"], entry, "skills/get 回的同一条")
            want = {"ttlMs": self.m.SKILL_TTL_MS, "cacheScope": self.m.SKILL_CACHE_SCOPE} if modern else {}
            for payload in (result, got[2]["result"]):
                self.assertEqual({k: v for k, v in payload.items() if k in ("ttlMs", "cacheScope")}, want,
                                 "ttlMs / cacheScope 只有新修订版才带（老协议的回包里没有）")
        # 只读令牌：技能说明不是用户数据，照样能看到、读到
        ro = self._bearer(self.client.post("/api/tokens", json={"name": "ro", "scope": "readonly"}, headers=h).json()["token"])
        entry = self._rpc("skills/list", headers=ro).json()["result"]["skills"][0]
        self.assertEqual(entry["uri"], self.mcp_tools.SKILL_URI)

    def test_03_unknown_missing_and_broken_skill(self):
        from pathlib import Path
        from unittest.mock import patch
        h, uid = self._user("r55-skills-c")
        bearer = self._bearer(self.client.post("/api/tokens", json={"name": "rw"}, headers=h).json()["token"])
        for uri in ("skill://nosuchskill/SKILL.md", "jianji", self.mcp_tools.SKILL_URI + "?x=1", ""):
            for modern, code, body in self._both_protocols("skills/get", bearer, {"uri": uri}):
                self.assertEqual(body.get("error", {}).get("code"), -32602, "不认识的技能地址回 -32602：%r %s" % (uri, body))
        for modern in (False, True):
            r = self._modern("skills/get", bearer, {}) if modern else self._rpc("skills/get", {}, headers=bearer)
            self.assertEqual(r.json().get("error", {}).get("code"), -32602, "缺 uri 参数：%s" % r.text[:200])
        # 文件缺失：清单为空（不是 500），按地址取则回「没有这个技能」
        with patch.object(main, "SKILL_FILE", Path(main.APP_DIR) / "no-such-skill.md"):
            for modern, code, body in self._both_protocols("skills/list", bearer, {}):
                self.assertEqual((code, body["result"]["skills"]), (200, []), body)
            for modern, code, body in self._both_protocols("skills/get", bearer, {"uri": self.m.SKILL_URI}):
                self.assertEqual(body["error"]["code"], -32602, body)
        # 文件在但格式不合规范（没有 frontmatter / name 与目录名不一致 / 读文件出错）：一律当没有技能
        for broken in ("# 没有 frontmatter\n", "---\nname: other-skill\ndescription: x\n---\nbody",
                       "---\nname: jianji\n---\nbody", "---\nname: jianji\ndescription: [\n---\nbody"):
            with patch.object(main, "_skill_text", return_value=broken):
                body = self._rpc("skills/list", headers=bearer).json()
                self.assertEqual(body["result"]["skills"], [], "不合规范的文件不该被列出来：%r → %s" % (broken[:30], body))

        def boom():
            raise OSError("disk on fire")

        with patch.object(main, "_skill_text", boom):
            r = self._rpc("skills/list", headers=bearer)
            self.assertEqual((r.status_code, r.json()["result"]["skills"]), (200, []), r.text[:200])

    def test_04_declared_means_implemented_and_optional(self):
        """规范：声明了技能扩展就必须回答 skills/list 与 skills/get；没有技能说明就不声明；
        扩展挂不上时 MCP 照常提供（不能让一份说明文件拖垮 /mcp）；本地接入（stdio）同样带上。"""
        import asyncio
        import mcp_server
        from unittest.mock import patch
        text = main._skill_text()

        def api_of(ctx):
            return self.mcp_tools.HttpApi("http://127.0.0.1:1", "jk8_x")

        with_skill = self.mcp_tools.build_server("t", api_of, skill_text=lambda: text)
        low = with_skill._lowlevel_server
        self.assertEqual(low.get_capabilities(protocol_version="2025-11-25").extensions, {self.m.EXTENSION_ID: {}})
        for method in (self.m.METHOD_LIST, self.m.METHOD_GET):
            self.assertIsNotNone(low.get_request_handler(method), method)
            self.assertIsNotNone(mcp_server.server._lowlevel_server.get_request_handler(method),
                                 "本地接入入口也带技能扩展：%s" % method)
        without = self.mcp_tools.build_server("t", api_of)
        self.assertFalse(without._lowlevel_server.get_capabilities(protocol_version="2025-06-18").extensions,
                         "没传技能说明就不声明扩展")
        self.assertIsNone(without._lowlevel_server.get_request_handler(self.m.METHOD_LIST))

        class Broken(self.m.JianjiSkills):
            def methods(self):
                raise RuntimeError("extension exploded")

        with patch.object(self.mcp_tools, "JianjiSkills", Broken):
            server = self.mcp_tools.build_server("t", api_of, skill_text=lambda: text)
        self.assertFalse(server._lowlevel_server.get_capabilities(protocol_version="2025-11-25").extensions,
                         "扩展挂不上：不声明，但服务器照常建得出来")
        self.assertEqual(len(asyncio.run(server.list_tools())), len(self.mcp_tools.TOOL_NAMES), "工具一个不少")

    def test_05_legacy_capability_shim(self):
        """回包补丁（LegacyExtensionCapabilities）的四种情形。SDK 升到把 extensions 带进老协议回包的版本之后，
        「已有该字段」这一条成立、补丁变成空操作——到时可以删掉它。"""
        import asyncio

        class Ctx:
            def __init__(self, method):
                self.method = method

        async def run(method, result, ext):
            async def call_next(ctx):
                return result
            return await self.m.LegacyExtensionCapabilities(ext)(Ctx(method), call_next)

        declared = {self.m.EXTENSION_ID: {}}
        bare = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}}, "serverInfo": {"name": "t"}}
        out = asyncio.run(run("initialize", bare, declared))
        self.assertEqual(out["capabilities"], {"tools": {}, "extensions": declared})
        self.assertEqual(bare["capabilities"], {"tools": {}}, "改的是副本，不动 SDK 交来的对象")
        done = {"capabilities": {"tools": {}, "extensions": {"other/ext": {}}}}
        self.assertEqual(asyncio.run(run("initialize", done, declared)), done, "回包里已经有 extensions：原样放行")
        self.assertEqual(asyncio.run(run("tools/list", bare, declared)), bare, "只动 initialize")
        self.assertEqual(asyncio.run(run("initialize", {"capabilities": None}, declared)), {"capabilities": None})
        self.assertEqual(asyncio.run(run("initialize", bare, {})), bare, "没有扩展要声明：原样放行")

    def test_06_skill_frontmatter_reads_the_same_in_every_yaml_parser(self):
        """客户端会用自己的 YAML 解析器读 SKILL.md 的 frontmatter，再与服务器发的那份逐字段核对，不做类型转换。
        所以 frontmatter 只能是单行的纯文本值：加引号、写成数字 / 布尔 / 日期、分行写，不同解析器会读出
        不同的结果（字符串 vs 数字……），客户端就判技能无效。这条守卫把「只许纯文本」钉在真实文件上。"""
        text = main._skill_text()
        lines = text.lstrip("\ufeff").splitlines()
        front, body = self.m.split_frontmatter(text)
        end = lines.index("---", 1)
        self.assertEqual(lines[0], "---")
        self.assertGreaterEqual(len(lines[end + 1:]), 1, "frontmatter 之后要有正文")
        for line in lines[1:end]:
            key, sep, raw = line.partition(":")
            self.assertTrue(sep and key.strip() and " " not in key, "frontmatter 每行都是「键: 值」：%r" % line)
            self.assertIn(key, front, "键与解析结果对不上：%r" % line)
            self.assertIsInstance(front[key], str, "%s 的值不是纯文本（引号 / 数字 / 嵌套都会这样）：%r" % (key, front[key]))
            self.assertEqual(front[key], raw.strip(), "%s 的值必须是单行纯文本：%r" % (key, line))
        name = front["name"]
        self.assertEqual((name, main.SKILL_FILE.parent.name), (main.SKILL_NAME, main.SKILL_NAME),
                         "name 与技能地址里的目录名一致（规范要求），也等于文件夹名")
        self.assertRegex(name, r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
        self.assertLessEqual(len(name), 64)
        self.assertTrue(1 <= len(front["description"]) <= 1024, "description 必填，最长 1024 个字符")
        entry = self.m.build_entry(text)
        self.assertEqual(entry["frontmatter"], front, "发给客户端的 frontmatter 就是解析出来的那份")
        self.assertEqual(self.m.build_entry(""), None)
        self.assertEqual(self.m.build_entry("   "), None)


class TestRound55DeleteUserLeavesNothing(_R51Case):
    """Round55（2026-12-12）：删除成员之后，任何带 user_id 的表里都不能再有这个人的行。
    起因：AI 动手模式的操作记录（agent_ops，before_json 里是改动前的笔记全文）两种删除模式都没管，
    靠每小时自检兜底——最长残留一小时，自检还会把它记成「删除链漏收口」。
    守卫不写名单：表是从库里现查的（凡是带 user_id 列的表都查），以后新增用户级表漏在删除逻辑之外，
    这里会红。每张表都先种一行再删，免得「这张表本来就没数据」空过。
    （audit_log.actor_id、users.created_by、invitations.created_by 不在此列：那是「谁做的」的历史记录，
    人删了记录要留着。）"""

    # 每张表一行种子：参数是 (用户 id, 本测试专用前缀)
    SEEDS = {
        "notes": lambda u, t: ("INSERT INTO notes (id, user_id, title, content, created_at, updated_at)"
                               " VALUES (?,?,?, ?,1,1)", (t + "n1", u, "标题", "正文")),
        "notebooks": lambda u, t: ("INSERT INTO notebooks (id, user_id, name, created_at) VALUES (?,?,?,1)",
                                   (t + "nb", u, "本")),
        "note_revisions": lambda u, t: ("INSERT INTO note_revisions (note_id, user_id, title, content, created_at)"
                                        " VALUES (?,?,?,?,1)", (t + "n1", u, "标题", "旧正文")),
        "links": lambda u, t: ("INSERT INTO links (note_id, target_note_id, user_id) VALUES (?,?,?)",
                               (t + "n1", t + "n2", u)),
        "shares": lambda u, t: ("INSERT INTO shares (token, note_id, user_id, created_at) VALUES (?,?,?,1)",
                                ("tok-" + t, t + "n1", u)),
        "note_vectors": lambda u, t: ("INSERT INTO note_vectors (note_id, user_id, dim, vec, updated_at)"
                                      " VALUES (?,?,1,x'00',1)", (t + "n1", u)),
        "conversations": lambda u, t: ("INSERT INTO conversations (id, user_id, title, created_at) VALUES (?,?,?,1)",
                                       (t + "c1", u, "对话")),
        "messages": lambda u, t: ("INSERT INTO messages (conversation_id, user_id, role, content, created_at)"
                                  " VALUES (?,?,?, ?,1)", (t + "c1", u, "user", "你好")),
        "attachments": lambda u, t: ("INSERT INTO attachments (id, user_id, filename, path, size, created_at)"
                                     " VALUES (?,?,?,?,0,1)", (t + "a1", u, "x.txt", "r55-no-such-file-" + t)),
        "templates": lambda u, t: ("INSERT INTO templates (id, user_id, name, content, created_at, updated_at)"
                                   " VALUES (?,?,?, ?,1,1)", (t + "tp", u, "模板", "内容")),
        "weekly_reports": lambda u, t: ("INSERT INTO weekly_reports (week, user_id, note_id, created_at)"
                                        " VALUES (?,?,?,1)", ("2026-W50-" + t, u, t + "n1")),
        "ai_prefs": lambda u, t: ("INSERT INTO ai_prefs (user_id, auto_summary) VALUES (?,1)", (u,)),
        "ai_usage": lambda u, t: ("INSERT INTO ai_usage (user_id, day, count) VALUES (?,? ,3)", (u, "2026-12-12")),
        "import_fingerprints": lambda u, t: ("INSERT INTO import_fingerprints (user_id, fingerprint, note_id, source, created_at)"
                                              " VALUES (?,?,?,?,1)", (u, "fp-" + t, t + "n1", "test")),
        "agent_ops": lambda u, t: ("INSERT INTO agent_ops (id, user_id, batch_id, op, args_json, before_json, created_at)"
                                   " VALUES (?,?,?,'add_tags','{}',?,1)",
                                   (t + "op1", u, "batch-" + t, '{"title":"标题","content":"改动前的全文"}')),
        "open_write_log": lambda u, t: ("INSERT INTO open_write_log (id, user_id, token_id, token_name, action, note_id, note_title, created_at)"
                                        " VALUES (?,?,?,?,'update',?,?,1)",
                                        (t + "wl1", u, t + "pt", "令牌", t + "n1", "标题")),
        "ai_tasks": lambda u, t: ("INSERT INTO ai_tasks (id, user_id, title, prompt, schedule, status, next_at, created_at)"
                                  " VALUES (?,?,?,?,?,'paused',NULL,1)",
                                  (t + "at1", u, "定时汇总", "每周总结", '{"kind":"daily","time":"08:30"}')),
        "personal_tokens": lambda u, t: ("INSERT INTO personal_tokens (id, user_id, name, token_hash, created_at)"
                                         " VALUES (?,?,?,?,1)", (t + "pt", u, "令牌", "hash-" + t)),
        "sessions": lambda u, t: ("INSERT INTO sessions (token, user_id, created_at, token_hash) VALUES (?,?,1,?)",
                                  ("sess-" + t, u, "shash-" + t)),
        "webhooks": lambda u, t: ("INSERT INTO webhooks (user_id, url, updated_at) VALUES (?,? ,1)",
                                  (u, "https://example.invalid/hook-" + t)),
    }
    # 「转移给接收人」模式下跟着内容走的表；其余个人凭据 / 配置不迁移、当场清
    MOVED = ("notes", "notebooks", "note_revisions", "links", "shares", "note_vectors", "conversations",
             "messages", "attachments", "templates", "weekly_reports", "import_fingerprints", "agent_ops",
             "open_write_log")

    def _user_tables(self):
        conn = main.get_db()
        try:
            names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            return {n for n in names if "_fts" not in n
                    and "user_id" in {r[1] for r in conn.execute("PRAGMA table_info(%s)" % n)}}
        finally:
            conn.close()

    def _rows_left(self, uid):
        conn = main.get_db()
        try:
            return {t: conn.execute("SELECT COUNT(*) FROM %s WHERE user_id = ?" % t, (uid,)).fetchone()[0]
                    for t in self._user_tables()}
        finally:
            conn.close()

    def _seed(self, uid, tag):
        conn = main.get_db()
        try:
            for seed in self.SEEDS.values():
                sql, args = seed(uid, tag)
                conn.execute(sql, args)
            conn.commit()
        finally:
            conn.close()

    def _sweep(self):
        """跑一次每小时自检，返回非零的孤儿计数。先清场，免得别的测试留下的孤儿混进来。"""
        conn = main.get_db()
        try:
            counts = main.purge_stale_rows(conn)
            return {k: v for k, v in counts.items() if v}
        finally:
            conn.close()

    def test_01_every_user_table_has_a_seed(self):
        """表是从库里现查的。新增了带 user_id 的表 → 先在这里补一行种子，再到 delete_user 的两种模式里处理它。"""
        self.assertEqual(set(self.SEEDS), self._user_tables(),
                         "带 user_id 的表与种子清单对不上：新表要补种子（否则下面的检查对它是空过）")

    def test_02_purge_leaves_nothing_behind(self):
        self._sweep()
        h, uid = self._other("r55-del-purge")
        tag = "r55p" + uid[-6:]
        self._seed(uid, tag)
        seeded = self._rows_left(uid)
        self.assertTrue(all(seeded.values()), "种子没种进去：%s" % seeded)
        r = self.client.delete(f"/api/users/{uid}?mode=purge", headers=self.H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual({t: c for t, c in self._rows_left(uid).items() if c}, {},
                         "彻底删除之后，这些表里还有这个人的行")
        self.assertEqual(self._sweep(), {}, "每小时自检报了孤儿：说明有删除链没当场收口")

    def test_03_transfer_moves_content_and_clears_the_rest(self):
        self._sweep()
        h, uid = self._other("r55-del-from")
        h2, dest = self._other("r55-del-to")
        tag = "r55t" + uid[-6:]
        self._seed(uid, tag)
        r = self.client.delete(f"/api/users/{uid}?mode=transfer&transfer_to={dest}", headers=self.H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual({t: c for t, c in self._rows_left(uid).items() if c}, {},
                         "转移之后，这些表里还有被删成员的行（个人配置应当场清，不该留给每小时自检）")
        conn = main.get_db()
        try:
            for t in self.MOVED:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM %s WHERE user_id = ?" % t, (dest,)).fetchone()[0],
                                 1, "%s 应当改挂到接收人名下" % t)
            kept = {t: conn.execute("SELECT COUNT(*) FROM %s WHERE user_id = ?" % t, (dest,)).fetchone()[0]
                    for t in ("ai_prefs", "ai_usage", "personal_tokens", "webhooks")}
            row = conn.execute("SELECT before_json FROM agent_ops WHERE user_id = ?", (dest,)).fetchone()
        finally:
            conn.close()
        self.assertFalse(any(kept.values()), "被删成员的个人配置 / 用量 / 令牌 / 钩子不该转给接收人：%s" % kept)
        self.assertIn("改动前的全文", row["before_json"], "操作记录原样迁过去：接收人仍能撤销这批操作")
        self.assertEqual(self._sweep(), {}, "转移之后每小时自检不该再报孤儿")
        # 收尾：把接收人也清掉，不在共享测试库里留数据
        self.assertEqual(self.client.delete(f"/api/users/{dest}?mode=purge", headers=self.H).status_code, 200)
        self.assertFalse(any(self._rows_left(dest).values()))

    def test_04_transfer_survives_a_key_the_receiver_already_has(self):
        """周报索引的主键是 (周, 用户)，导入指纹是 (用户, 指纹)。接收人已经有同一周 / 同一枚指纹时
        （两人导入过同一份文件就会这样），删号不能撞唯一约束而失败——保留接收人自己的那条。"""
        self._sweep()
        h, uid = self._other("r55-del-clash")
        h2, dest = self._other("r55-del-clash-to")
        tag = "r55c" + uid[-6:]
        self._seed(uid, tag)
        week, fp = "2026-W50-" + tag, "fp-" + tag
        self._sql([("INSERT INTO weekly_reports (week, user_id, note_id, created_at) VALUES (?,?,?,1)",
                    (week, dest, dest + "own")),
                   ("INSERT INTO import_fingerprints (user_id, fingerprint, note_id, source, created_at) VALUES (?,?,?,?,1)",
                    (dest, fp, dest + "own", "test"))])
        r = self.client.delete(f"/api/users/{uid}?mode=transfer&transfer_to={dest}", headers=self.H)
        self.assertEqual(r.status_code, 200, r.text)
        conn = main.get_db()
        try:
            kept = ([r[0] for r in conn.execute("SELECT note_id FROM weekly_reports WHERE week = ? AND user_id = ?",
                                                (week, dest))],
                    [r[0] for r in conn.execute("SELECT note_id FROM import_fingerprints WHERE fingerprint = ? AND user_id = ?",
                                                (fp, dest))])
        finally:
            conn.close()
        self.assertEqual(kept, ([dest + "own"], [dest + "own"]), "接收人已有同一条：保留接收人自己的")
        self.assertFalse(any(self._rows_left(uid).values()), "被删成员不留行")
        self.assertEqual(self.client.delete(f"/api/users/{dest}?mode=purge", headers=self.H).status_code, 200)
        self.assertFalse(any(self._rows_left(dest).values()))


class TestRound55RequestStallTimeout(unittest.TestCase):
    """Round55（2026-12-12）：请求停顿超时。在后台线程里起真实的 uvicorn，用真实套接字对它实测。
    第一条先证明缺口真实存在（不加防护时，连上不发的连接一直开着）；后面几条证明加了防护之后
    该断的断、不该断的不断。"""

    TIMEOUT = 0.5

    @classmethod
    def _serve(cls, http):
        import asyncio
        import socket
        import time
        import uvicorn

        async def app(scope, receive, send):
            path = scope["path"]
            if path == "/early":
                # 请求体没读就回包（请求体超限回 413、没登录回 401 都是这样）
                await send({"type": "http.response.start", "status": 413,
                            "headers": [(b"content-type", b"text/plain"), (b"content-length", b"3")]})
                await send({"type": "http.response.body", "body": b"big"})
                return
            size = 0
            if path == "/late":
                # 收了一点先搁着，过一会儿再来读（应用一时没读 → uvicorn 会暂停读取）
                msg = await receive()
                size += len(msg.get("body", b""))
                await asyncio.sleep(cls.TIMEOUT * 1.6)
            while True:
                msg = await receive()
                if msg["type"] != "http.request":
                    return  # 连接在请求收完前断了：没得回，也不用回
                size += len(msg.get("body", b""))
                if not msg.get("more_body"):
                    break
            if path == "/slow":
                await asyncio.sleep(cls.TIMEOUT * 3)  # 请求收完了，处理得久
            body = str(size).encode()
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"text/plain"), (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})

        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", lifespan="off",
                                               loop="asyncio", http=http))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.05)
        if not server.started:
            raise RuntimeError("测试用的 uvicorn 没起来")
        return server, thread, server.servers[0].sockets[0].getsockname()[1]

    @classmethod
    def setUpClass(cls):
        import server_guard
        import uvicorn.protocols.http.h11_impl as plain
        cls.guarded, cls.t1, cls.port = cls._serve(server_guard.stall_guarded(timeout=cls.TIMEOUT))
        cls.plain, cls.t2, cls.plain_port = cls._serve(plain.H11Protocol)

    @classmethod
    def tearDownClass(cls):
        for server, thread in ((cls.guarded, cls.t1), (cls.plain, cls.t2)):
            server.should_exit = True
            thread.join(10)

    def _connect(self, port):
        import socket
        s = socket.create_connection(("127.0.0.1", port), timeout=5)
        s.settimeout(5)
        return s

    @staticmethod
    def _closed_within(sock, seconds):
        """seconds 秒内服务端是否关闭了连接（读到 0 字节 = 对端关了）。"""
        import socket
        sock.settimeout(seconds)
        try:
            return sock.recv(1) == b""
        except (socket.timeout, TimeoutError):
            return False
        except ConnectionResetError:
            return True

    @staticmethod
    def _read_response(sock):
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(4096)
            if not chunk:
                raise AssertionError("连接在回包之前被关了，已收到：%r" % head[:200])
            head += chunk
        top, _, rest = head.partition(b"\r\n\r\n")
        length = int(re.search(rb"content-length:\s*(\d+)", top, re.I).group(1))
        while len(rest) < length:
            rest += sock.recv(4096)
        return top.split(b"\r\n", 1)[0], rest[:length]

    def test_00_the_gap_is_real_without_the_guard(self):
        """两条先证明缺口真实存在（在没加防护的 uvicorn 上测）。如果哪天它们红了，说明 uvicorn 自己
        已经补上了这两处，server_guard 可以退役。"""
        s = self._connect(self.plain_port)
        try:
            self.assertFalse(self._closed_within(s, self.TIMEOUT * 3),
                             "不加防护时「连上不发」的连接一直开着")
        finally:
            s.close()
        s = self._connect(self.plain_port)
        try:
            s.sendall(b"POST /early HTTP/1.1\r\nHost: t\r\nContent-Length: 1000\r\n\r\n" + b"x" * 100)
            self.assertEqual(self._read_response(s)[1], b"big")
            s.sendall(b"x" * 900)
            self.assertFalse(self._closed_within(s, self.TIMEOUT * 3),
                             "不加防护时「提前回包后请求体才收完」的连接之后一直开着，没有任何计时")
        finally:
            s.close()

    def test_01_connections_that_stall_are_closed(self):
        cases = (("连上什么都不发", b""),
                 ("请求头发一半", b"GET / HTT"),
                 ("请求体发一半", b"POST / HTTP/1.1\r\nHost: t\r\nContent-Length: 10\r\n\r\nabc"))
        for label, payload in cases:
            s = self._connect(self.port)
            try:
                if payload:
                    s.sendall(payload)
                self.assertTrue(self._closed_within(s, self.TIMEOUT * 4), label)
            finally:
                s.close()

    def test_01b_a_connection_left_idle_after_an_early_response_is_closed(self):
        """提前回包（没读完请求体）之后，客户端把剩下的请求体发完：uvicorn 这时已经撤掉了 keep-alive
        计时，这条连接原本会一直开着。"""
        s = self._connect(self.port)
        try:
            s.sendall(b"POST /early HTTP/1.1\r\nHost: t\r\nContent-Length: 1000\r\n\r\n" + b"x" * 100)
            self.assertEqual(self._read_response(s)[1], b"big")
            self.assertFalse(self._closed_within(s, self.TIMEOUT * 0.5), "回包之后不到半个周期就把连接关了")
            s.sendall(b"x" * 900)
            self.assertTrue(self._closed_within(s, self.TIMEOUT * 4), "请求体发完之后闲置的连接应当被关闭")
        finally:
            s.close()

    def test_02_ordinary_requests_are_untouched(self):
        s = self._connect(self.port)
        try:
            s.sendall(b"GET / HTTP/1.1\r\nHost: t\r\n\r\n")
            self.assertEqual(self._read_response(s), (b"HTTP/1.1 200 OK", b"0"))
            # 回包之后的空闲连接归 uvicorn 自己的 keep-alive 计时（默认 5 秒），不该被停顿超时提前掐掉
            self.assertFalse(self._closed_within(s, self.TIMEOUT * 3), "响应发完后的空闲连接被误关了")
            s.sendall(b"POST / HTTP/1.1\r\nHost: t\r\nContent-Length: 2\r\n\r\nhi")
            self.assertEqual(self._read_response(s)[1], b"2")
        finally:
            s.close()

    def test_03_data_in_motion_is_not_cut(self):
        """慢速请求头 + 慢速请求体：全程 2 秒多，远超 0.5 秒的超时，但只要数据在走就不断。"""
        import time
        s = self._connect(self.port)
        try:
            for piece in (b"POST / HT", b"TP/1.1\r\n", b"Host: t\r\n", b"Content-Le", b"ngth: 6\r\n", b"\r\n"):
                s.sendall(piece)
                time.sleep(0.2)
            for _ in range(6):
                s.sendall(b"x")
                time.sleep(0.2)
            self.assertEqual(self._read_response(s)[1], b"6")
        finally:
            s.close()

    def test_03b_a_slow_application_is_not_mistaken_for_a_stalling_client(self):
        """三种「慢在服务端」的情形都不该被掐：
        ① 请求收完了但处理得久（是服务器在忙，客户端没停顿）；
        ② 请求体太大、uvicorn 暂停读取等应用来消费（应用一时没读）——暂停期间不算客户端停顿；
        ③ 恢复读取之后，客户端在旧的截止时间之后、新的一个周期之内才把剩下的发来——要按「恢复读取」
           的时刻重新计时，不能接着算暂停期间的时长。"""
        s = self._connect(self.port)
        try:
            s.sendall(b"GET /slow HTTP/1.1\r\nHost: t\r\n\r\n")
            self.assertEqual(self._read_response(s)[1], b"0", "处理得久的请求被当成停顿掐掉了")
        finally:
            s.close()
        # 时间线（timeout = 0.5 秒）：0 秒发出前 700KB → 远超缓冲上限，uvicorn 暂停读取；
        # 应用 0.8 秒后恢复读取；客户端 1.35 秒才发后 300KB。暂停期间的那次检查在 0.5 秒，
        # 恢复后的下一次检查在 1.0 秒——如果接着按旧截止时间算，1.0 秒就会把连接掐掉。
        import threading
        import time
        first, rest = b"y" * 700_000, b"z" * 300_000
        t0 = time.monotonic()
        got = {}

        def send_in_two_parts():
            try:
                s2.sendall(b"POST /late HTTP/1.1\r\nHost: t\r\nContent-Length: %d\r\n\r\n" % (len(first) + len(rest)) + first)
                time.sleep(max(0, t0 + self.TIMEOUT * 2.7 - time.monotonic()))
                s2.sendall(rest)
            except OSError as e:
                got["send_error"] = repr(e)

        s2 = self._connect(self.port)
        sender = threading.Thread(target=send_in_two_parts, daemon=True)
        sender.start()
        try:
            self.assertEqual(self._read_response(s2)[1], str(len(first) + len(rest)).encode(),
                             "应用读得慢的请求被当成停顿掐掉了：%s" % got)
        finally:
            sender.join(10)
            s2.close()

    def test_04_the_main_service_starts_with_the_guard(self):
        import server_guard
        import uvicorn.protocols.http.h11_impl as plain
        self.assertEqual(server_guard.REQUEST_STALL_TIMEOUT_SEC, 30)
        self.assertIs(server_guard.stall_guarded(timeout=0), plain.H11Protocol, "不设防：原样返回")
        self.assertTrue(issubclass(server_guard.stall_guarded(), plain.H11Protocol))
        # 主服务的启动入口确实带上了它（uvicorn 自己的「自动选择」会被装了 httptools 的环境绕过去）
        src = inspect.getsource(main._cli_entry)
        wire = 'kwargs["http"] = server_guard.stall_guarded()'
        self.assertEqual(src.count(wire), 1)
        self.assertLess(src.index(wire), src.index("uvicorn.run(app, host=host"))

    def test_05_idle_fallback_rule_on_a_stub(self):
        """兜底那条规则的逐种情形，用桩对象验（真实连接上「请求与响应都完成、却没有 keep-alive 计时」
        很少单独走到，光靠套接字测不到它）：只有这一种情形排计时，到点关闭；其它情形都不排。"""
        import server_guard

        class Loop:
            def __init__(self):
                self.queue = []

            def call_later(self, delay, fn):
                self.queue.append(fn)
                return "handle"

        class Cycle:
            more_body = False
            response_complete = True

        def proto(*, in_flight=False, response_done=True, keepalive=False, closing=False, paused=False):
            cls = server_guard.stall_guarded(timeout=5)
            p = cls.__new__(cls)  # 不跑 __init__：uvicorn 的协议类初始化要一整套配置，属性在这里自己摆
            transport = type("T", (), {})()
            transport.closed, transport.closes = closing, 0
            transport.is_closing = lambda: transport.closed
            transport.get_protocol = lambda: p

            def close():
                transport.closed, transport.closes = True, transport.closes + 1

            transport.close = close
            p.transport, p.loop, p.client = transport, Loop(), ("127.0.0.1", 1)
            p.cycle = None if in_flight else Cycle()
            if not in_flight:
                p.cycle.response_complete = response_done
            p.timeout_keep_alive_task = "timer" if keepalive else None
            p.flow = type("F", (), {"read_paused": paused})()
            return p

        def fire(p, n=1):
            for _ in range(n):
                self.assertTrue(p.loop.queue, "该排计时的时候没排")
                p.loop.queue.pop(0)()

        p = proto()  # 请求与响应都完成、没有 keep-alive 计时
        p._reschedule()
        self.assertEqual(len(p.loop.queue), 1, "这种闲置连接要由这里兜底")
        fire(p)
        self.assertEqual(p.transport.closes, 1, "到点关闭")

        p = proto(response_done=False)  # 请求收完了、响应还在处理：不排（处理得再久也不掐）
        p._reschedule()
        self.assertEqual(p.loop.queue, [])
        p = proto(keepalive=True)  # uvicorn 自己排了 keep-alive 计时：不归这里管
        p._reschedule()
        self.assertEqual(p.loop.queue, [])
        p = proto(closing=True)  # 连接正在关闭
        p._reschedule()
        self.assertEqual(p.loop.queue, [])

        p = proto(in_flight=True)  # 请求没收完：排一次检查，到点还没收完就关
        p._reschedule()
        fire(p)
        self.assertEqual(p.transport.closes, 1)

        p = proto(in_flight=True, paused=True)  # uvicorn 暂停读取期间：每次检查都只往后挪，不关
        p._reschedule()
        fire(p, 3)
        self.assertEqual((p.transport.closes, len(p.loop.queue)), (0, 1), "暂停读取期间不该关闭")
        p.flow.read_paused = False  # 恢复读取：先重新给一个完整周期，之后再到点才关
        fire(p)
        self.assertEqual(p.transport.closes, 0, "刚恢复读取就关了")
        fire(p)
        self.assertEqual(p.transport.closes, 1)

        p = proto(in_flight=True)  # 检查的时候请求已经收完：停表，什么都不做
        p._reschedule()
        p.cycle = Cycle()
        fire(p)
        self.assertEqual((p.transport.closes, len(p.loop.queue)), (0, 0))


class TestRound63PracticalAndGovernance(unittest.TestCase):
    """Round63 实用度与治理回归：语义检索治理、笔记本级不参与 AI、令牌有效期、AI 连通测试、
    反链稳定排序、flomo HTML/ZIP 导入。"""

    import io as _io
    import urllib.error as _urllib_error
    import uuid as _uuid
    import zipfile as _zipfile

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        if ADMIN_H:
            cls.H = dict(ADMIN_H)
            r = cls.client.get("/api/me", headers=cls.H)
            assert r.status_code == 200, r.text
            cls.admin_id = r.json()["user"]["id"]
        else:
            r = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234", "mode": "token"})
            if r.status_code != 200:
                cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
                r = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234", "mode": "token"})
            tok = r.json()["token"]
            cls.H = {"X-Auth-Token": tok}
            cls.admin_id = r.json()["user"]["id"]
            cls._logout_admin_tok = tok

    @classmethod
    def tearDownClass(cls):
        tok = getattr(cls, "_logout_admin_tok", "")
        if tok:
            cls.client.post("/api/auth/logout", headers={"X-Auth-Token": tok})

    def _mk_user(self, prefix: str):
        name = f"{prefix}-{self._uuid.uuid4().hex[:6]}"
        r = self.client.post("/api/auth/register", json={"name": name, "pass": "User12345!"}, headers=self.H)
        self.assertEqual(r.status_code, 200, r.text)
        lr = self.client.post("/api/auth/login", json={"name": name, "pass": "User12345!", "mode": "token"})
        self.assertEqual(lr.status_code, 200, lr.text)
        tok = lr.json()["token"]
        uid = lr.json()["user"]["id"]
        h = {"X-Auth-Token": tok}
        return h, uid, name, tok

    def _cleanup_user(self, uid: str, name: str, tok: str = ""):
        if tok:
            self.client.post("/api/auth/logout", headers={"X-Auth-Token": tok})
        self.client.delete(f"/api/users/{uid}?mode=purge", headers=self.H)

    def test_01_semantic_status_per_user_isolation_and_safe_error(self):
        """语义索引重建进度与失败状态只对所属用户可见，且不泄漏密钥/原始上游 URL。"""
        ha, uida, _, toka = self._mk_user("r63-emb-a")
        hb, uidb, _, tokb = self._mk_user("r63-emb-b")
        real_state = dict(main._embed_rebuild_state)
        try:
            # 模拟用户 A 重建失败（异常含敏感假 Key 与内网地址）
            err = self._urllib_error.HTTPError(
                "http://10.0.0.5:9999/v1/embeddings?key=sk-secret", 401, "Unauthorized", {}, None
            )
            safe = main._safe_embed_error(err)
            self.assertIn("认证失败", safe)
            self.assertNotIn("sk-secret", safe)
            self.assertNotIn("10.0.0.5", safe)

            main._embed_rebuild_state.update(
                running=False, total=8, done=3, user_id=uida, at=main.now_ms(),
                error=safe, error_at=main.now_ms(),
            )
            sa = self.client.get("/api/ai/embeddings/status", headers=ha).json()
            sb = self.client.get("/api/ai/embeddings/status", headers=hb).json()
            self.assertEqual((sa["rebuildTotal"], sa["rebuildDone"], sa["lastError"]), (8, 3, safe))
            self.assertEqual((sb["rebuildTotal"], sb["rebuildDone"], sb["lastError"]), (0, 0, ""))
        finally:
            main._embed_rebuild_state.update(**real_state)
            self._cleanup_user(uida, "", toka)
            self._cleanup_user(uidb, "", tokb)

    def test_02_notebook_ai_excluded_end_to_end(self):
        """笔记本级「不参与 AI」：整本从检索/开放接口/MCP/标签统计/AI 助手/语义状态中隔离，且同步不覆盖。"""
        ha, uida, _, toka = self._mk_user("r63-nbex")
        nb_secret = "nbsec" + self._uuid.uuid4().hex[:6]
        nb_open = "nbopn" + self._uuid.uuid4().hex[:6]
        n_sec = "nsec" + self._uuid.uuid4().hex[:6]
        n_open = "nopn" + self._uuid.uuid4().hex[:6]
        try:
            # 通过 sync 创建 2 个笔记本与 2 篇笔记（各自带独特标签）
            r = self.client.post("/api/notes/sync", headers=ha, json={
                "clientId": "test-r63",
                "upsertNotebooks": [
                    {"id": nb_secret, "name": "机密本", "createdAt": 1000},
                    {"id": nb_open, "name": "公开本", "createdAt": 2000},
                ],
                "upsertNotes": [
                    {"id": n_sec, "notebookId": nb_secret, "title": "私密方案", "content": "绝密火凤凰方案正文内容超过十个字",
                     "tags": ["火凤凰私密标签"], "createdAt": 3000, "updatedAt": 3000},
                    {"id": n_open, "notebookId": nb_open, "title": "公开方案", "content": "普通白皮书内容超过十个字",
                     "tags": ["白皮书公开标签"], "createdAt": 4000, "updatedAt": 4000},
                ],
            })
            self.assertEqual(r.status_code, 200, r.text)

            # 给两篇都塞入向量，确认关闭笔记本开关后会清掉机密本向量且状态计数同步排除
            conn = main.get_db()
            try:
                main._embed_store(conn, uida, n_sec, [1.0, 0.0], "m-test")
                main._embed_store(conn, uida, n_open, [1.0, 0.0], "m-test")
                conn.commit()
            finally:
                conn.close()

            # 打开机密本的「不参与 AI」
            ex = self.client.put(f"/api/notebooks/{nb_secret}/ai-excluded", headers=ha, json={"excluded": True})
            self.assertEqual(ex.status_code, 200, ex.text)
            self.assertTrue(ex.json()["aiExcluded"])

            # 向量应已清除；另一篇仍在
            conn = main.get_db()
            try:
                self.assertIsNone(conn.execute("SELECT 1 FROM note_vectors WHERE note_id = ?", (n_sec,)).fetchone())
                self.assertIsNotNone(conn.execute("SELECT 1 FROM note_vectors WHERE note_id = ?", (n_open,)).fetchone())
            finally:
                conn.close()

            # 再次 sync 同名/更新笔记本名，不得清掉 ai_excluded
            r2 = self.client.post("/api/notes/sync", headers=ha, json={
                "clientId": "test-r63",
                "upsertNotebooks": [{"id": nb_secret, "name": "机密本改名", "createdAt": 1000}],
                "upsertNotes": [],
            })
            self.assertEqual(r2.status_code, 200, r2.text)
            nbs = {b["id"]: b for b in self.client.get("/api/notes", headers=ha).json()["notebooks"]}
            self.assertTrue(nbs[nb_secret]["aiExcluded"], "客户端 sync 不得覆盖笔记本的 ai_excluded")
            self.assertEqual(nbs[nb_secret]["name"], "机密本改名")

            # 开放接口 / MCP 侧：看不到机密本、看不到机密笔记、看不到机密标签、按 id 读回 404
            pat = self.client.post("/api/tokens", headers=ha, json={"name": "nb-test"}).json()["token"]
            ph = {"X-Access-Token": pat}
            open_nbs = [x["id"] for x in self.client.get("/api/open/v1/notebooks", headers=ph).json()["items"]]
            self.assertIn(nb_open, open_nbs)
            self.assertNotIn(nb_secret, open_nbs, "不参与 AI 的笔记本不得出现在开放接口/MCP 笔记本列表")

            open_notes = [x["id"] for x in self.client.get("/api/open/v1/notes", headers=ph).json()["items"]]
            self.assertIn(n_open, open_notes)
            self.assertNotIn(n_sec, open_notes)

            self.assertEqual(self.client.get(f"/api/open/v1/notes/{n_sec}", headers=ph).status_code, 404)

            open_tags = [x["tag"] for x in self.client.get("/api/open/v1/tags", headers=ph).json()["items"]]
            self.assertIn("白皮书公开标签", open_tags)
            self.assertNotIn("火凤凰私密标签", open_tags)

            # 开放接口往机密笔记追加内容时，回包不得回传标题与正文
            ap = self.client.post(f"/api/open/v1/notes/{n_sec}/append", headers=ph, json={"text": "追加一行"})
            self.assertEqual(ap.status_code, 200, ap.text)
            self.assertNotIn("title", ap.json()["note"])
            self.assertNotIn("content", ap.json()["note"])

            # 个人检索（PAT 通道 = for_ai）搜不到，AI 摘要/助手也拒掉
            self.assertEqual(
                [x["id"] for x in self.client.get("/api/search", params={"q": "火凤凰"}, headers=ph).json()["hits"]],
                [],
            )
            # AI 标签建议候选也不得包含私密笔记本里的标签
            conn = main.get_db()
            try:
                self.assertNotIn("火凤凰私密标签", main._known_tags_for_assist(conn, uida))
            finally:
                conn.close()

            # 关闭笔记本级开关 → 恢复可见
            un = self.client.put(f"/api/notebooks/{nb_secret}/ai-excluded", headers=ha, json={"excluded": False})
            self.assertEqual(un.status_code, 200)
            self.assertFalse(un.json()["aiExcluded"])
            open_nbs2 = [x["id"] for x in self.client.get("/api/open/v1/notebooks", headers=ph).json()["items"]]
            self.assertIn(nb_secret, open_nbs2)
            self.assertEqual(self.client.get(f"/api/open/v1/notes/{n_sec}", headers=ph).status_code, 200)
        finally:
            self._cleanup_user(uida, "", toka)

    def test_03_personal_token_expiry(self):
        """短期个人令牌：支持 expiresInDays（1..3650），过期后开放 API 与 MCP 入口统一 401。"""
        ha, uida, _, toka = self._mk_user("r63-pat")
        try:
            # 非法天数 → 400
            self.assertEqual(self.client.post("/api/tokens", headers=ha, json={"name": "bad", "expiresInDays": -1}).status_code, 400)
            self.assertEqual(self.client.post("/api/tokens", headers=ha, json={"name": "bad", "expiresInDays": 3651}).status_code, 400)

            # 7 天短期令牌
            r7 = self.client.post("/api/tokens", headers=ha, json={"name": "7天短期", "expiresInDays": 7})
            self.assertEqual(r7.status_code, 200, r7.text)
            d7 = r7.json()
            self.assertIsNotNone(d7["expiresAt"])
            self.assertGreater(d7["expiresAt"], main.now_ms() + 6 * 86400 * 1000)
            self.assertEqual(self.client.get("/api/open/v1/notes", headers={"X-Access-Token": d7["token"]}).status_code, 200)

            # 长期令牌（不传或传 0）
            r0 = self.client.post("/api/tokens", headers=ha, json={"name": "长期令牌", "expiresInDays": 0})
            self.assertEqual(r0.status_code, 200)
            self.assertIsNone(r0.json()["expiresAt"])

            # 把 7 天令牌改成已过期 → 列表标 expired=True，调用开放接口回 401
            conn = main.get_db()
            try:
                conn.execute("UPDATE personal_tokens SET expires_at = ? WHERE id = ?",
                             (main.now_ms() - 60_000, d7["id"]))
                conn.commit()
            finally:
                conn.close()
            items = {x["id"]: x for x in self.client.get("/api/tokens", headers=ha).json()["items"]}
            self.assertTrue(items[d7["id"]]["expired"])
            self.assertFalse(items[r0.json()["id"]]["expired"])
            self.assertEqual(
                self.client.get("/api/open/v1/notes", headers={"X-Access-Token": d7["token"]}).status_code,
                401,
            )
            self.assertEqual(
                self.client.get("/api/open/v1/notes", headers={"X-Access-Token": r0.json()["token"]}).status_code,
                200,
            )
        finally:
            self._cleanup_user(uida, "", toka)

    def test_04_ai_test_connectivity_and_ssrf_guard(self):
        """AI 连通测试：管理员全局测试可用；普通用户禁止 target=global 且个人地址必过 SSRF 闸。"""
        ha, uida, _, toka = self._mk_user("r63-aitest")
        orig_models = main._list_upstream_models
        orig_stream = main._ai_stream_upstream
        orig_cfg = dict(main.AI_CFG)
        try:
            # 普通用户禁止借 target=global 测全局配置
            r_forbid = self.client.post("/api/ai/test", headers=ha, json={"target": "global"})
            self.assertEqual(r_forbid.status_code, 403)

            # 普通用户填内网/回环地址 → 被个人上游地址闸拦下（400）
            r_ssrf = self.client.post("/api/ai/test", headers=ha, json={
                "baseUrl": "http://127.0.0.1:11434/v1", "apiKey": "k", "model": "llama3",
            })
            self.assertEqual(r_ssrf.status_code, 400)

            # 合法公网个人地址（mock 上游）→ 返回 latencyMs 与模型列表
            main._list_upstream_models = lambda cfg: ["demo-chat", "demo-pro"]
            class _FakeResp:
                def __enter__(self): return self
                def __exit__(self, *a): pass
                def read(self): return b'{"choices":[{"message":{"content":"pong"}}]}'
            main._ai_stream_upstream = lambda cfg, payload: _FakeResp()

            # 绕过真实 DNS 解析：直接用公网 IP 字面量 1.1.1.1（过 _assert_personal_upstream 的公网校验）
            r_ok = self.client.post("/api/ai/test", headers=ha, json={
                "baseUrl": "https://1.1.1.1/v1", "apiKey": "sk-test", "model": "demo-chat",
            })
            self.assertEqual(r_ok.status_code, 200, r_ok.text)
            body = r_ok.json()
            self.assertTrue(body["ok"])
            self.assertIn("demo-chat", body["models"])
            self.assertEqual(body["model"], "demo-chat")

            # 上游返回 401 → 安全文案（不泄漏内部信息）
            def _boom_401(cfg):
                raise self._urllib_error.HTTPError("https://1.1.1.1/v1/models", 401, "Unauthorized", {}, None)
            main._list_upstream_models = _boom_401
            r_bad = self.client.post("/api/ai/test", headers=ha, json={
                "baseUrl": "https://1.1.1.1/v1", "apiKey": "sk-bad", "model": "",
            })
            self.assertEqual(r_bad.status_code, 502)
            self.assertIn("认证失败", r_bad.json()["detail"])
        finally:
            main._list_upstream_models = orig_models
            main._ai_stream_upstream = orig_stream
            main.AI_CFG.clear()
            main.AI_CFG.update(orig_cfg)
            self._cleanup_user(uida, "", toka)

    def test_05_backlinks_deterministic_order(self):
        """反链接口按 updated_at DESC, id ASC 稳定排序。"""
        ha, uida, _, toka = self._mk_user("r63-bl")
        try:
            target_id = "bltgt" + self._uuid.uuid4().hex[:6]
            s1 = "blsrc1" + self._uuid.uuid4().hex[:6]
            s2 = "blsrc2" + self._uuid.uuid4().hex[:6]
            s3 = "blsrc3" + self._uuid.uuid4().hex[:6]
            r = self.client.post("/api/notes/sync", headers=ha, json={
                "clientId": "test-bl",
                "upsertNotebooks": [{"id": "nbbl" + uida[:6], "name": "双链本", "createdAt": 1000}],
                "upsertNotes": [
                    {"id": target_id, "notebookId": "nbbl" + uida[:6], "title": "目标页", "content": "正文",
                     "createdAt": 1000, "updatedAt": 1000},
                    {"id": s1, "notebookId": "nbbl" + uida[:6], "title": "来源旧", "content": "引用 [[目标页]]",
                     "createdAt": 2000, "updatedAt": 2000},
                    {"id": s2, "notebookId": "nbbl" + uida[:6], "title": "来源新B", "content": "引用 [[目标页]]",
                     "createdAt": 5000, "updatedAt": 5000},
                    {"id": s3, "notebookId": "nbbl" + uida[:6], "title": "来源新A", "content": "引用 [[目标页]]",
                     "createdAt": 5000, "updatedAt": 5000},
                ],
            })
            self.assertEqual(r.status_code, 200, r.text)
            bl = self.client.get(f"/api/notes/{target_id}/backlinks", headers=ha).json()["items"]
            got_ids = [x["id"] for x in bl]
            self.assertEqual(got_ids, sorted([s2, s3]) + [s1], f"反链必须按 updated_at DESC, id ASC 排序，实得 {got_ids}")
        finally:
            self._cleanup_user(uida, "", toka)

    def test_06_flomo_importer_html_and_zip(self):
        """flomo 导入器：支持单 HTML 与 ZIP 附件包自动识别，保留时间、行内 #标签 与图片附件。"""
        import importers
        html = """<!doctype html>
        <html><head><title>flomo export</title></head><body>
          <div class="memo">
            <div class="time">2025-11-02 09:15:30</div>
            <div class="content">
              <p>今天整理了产品灵感 #产品/灵感 #简记</p>
              <p>参考 https://example.com/page#section 不要误提锚点
              <p>附一张截图 <img src="file/pic1.png" alt="草图"></p>
            </div>
            <div class="files"></div>
          </div>
          <div class="memo">
            <div class="time">2025-11-03 18:00:00</div>
            <div class="content"><p>第二条纯文字想法 #复盘</p></div>
          </div>
        </body></html>"""
        bundle = importers.parse_import(html.encode("utf-8"), "flomo@demo.html", source="auto")
        self.assertEqual(bundle["source"], "flomo")
        self.assertEqual(len(bundle["notes"]), 2)
        n0, n1 = bundle["notes"]
        self.assertIn("产品/灵感", n0["tags"])
        self.assertIn("简记", n0["tags"])
        self.assertNotIn("section", n0["tags"])
        self.assertIn("file/pic1.png", n0["content"])
        self.assertEqual(n1["tags"], ["复盘"])

        # ZIP 包带附件
        buf = self._io.BytesIO()
        with self._zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("flomo/flomo@demo.html", html)
            zf.writestr("flomo/file/pic1.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
        zbundle = importers.parse_import(buf.getvalue(), "flomo-export.zip", source="auto")
        self.assertEqual(zbundle["source"], "flomo")
        self.assertEqual(len(zbundle["notes"]), 2)
        self.assertIn("jianji-asset://flomo/file/pic1.png", zbundle["notes"][0]["content"])
        self.assertEqual(len(zbundle["attachments"]), 1)


class TestRound64SafetyAndImporters(unittest.TestCase):
    """Round64：PAT 笔记本范围授权、MCP 写操作日志与一键还原、思源/Joplin 导入器、零 AGPL 依赖守卫。"""

    @classmethod
    def setUpClass(cls):
        import io as _io
        import tarfile as _tarfile
        import uuid as _uuid
        import zipfile as _zipfile
        cls._io = _io
        cls._tarfile = _tarfile
        cls._uuid = _uuid
        cls._zipfile = _zipfile
        cls._root = Path(__file__).resolve().parents[2]
        cls.client = TestClient(main.app)
        if ADMIN_H:
            cls.H = dict(ADMIN_H)
            r = cls.client.get("/api/me", headers=cls.H)
            assert r.status_code == 200, r.text
        else:
            r = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234", "mode": "token"})
            if r.status_code != 200:
                cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
                r = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234", "mode": "token"})
            tok = r.json()["token"]
            cls.H = {"X-Auth-Token": tok}
            cls._logout_admin_tok = tok

    @classmethod
    def tearDownClass(cls):
        tok = getattr(cls, "_logout_admin_tok", "")
        if tok:
            cls.client.post("/api/auth/logout", headers={"X-Auth-Token": tok})

    def _mk_user(self, prefix: str):
        name = f"{prefix}_{self._uuid.uuid4().hex[:8]}"
        r = self.client.post("/api/auth/register", headers=self.H,
                             json={"name": name, "pass": "User12345!"})
        self.assertEqual(r.status_code, 200, r.text)
        r2 = self.client.post("/api/auth/login", json={"name": name, "pass": "User12345!", "mode": "token"})
        self.assertEqual(r2.status_code, 200, r2.text)
        return {"X-Auth-Token": r2.json()["token"]}, r2.json()["user"]["id"], r2.json()["token"]

    def _cleanup(self, uid: str, tok: str):
        if tok:
            self.client.post("/api/auth/logout", headers={"X-Auth-Token": tok})
        self.client.delete(f"/api/users/{uid}?mode=purge", headers=self.H)

    def test_01_pat_notebook_scope_enforced_across_open_api_and_mcp(self):
        """按笔记本范围授权的 PAT：授权本内可读写/搜索/标签/建/改/删/恢复，越界本一律 403。"""
        h, uid, tok = self._mk_user("r64_nb")
        try:
            nb_a = "nba" + uid[:8]
            nb_b = "nbb" + uid[:8]
            n_a = "na" + self._uuid.uuid4().hex[:8]
            n_b = "nb" + self._uuid.uuid4().hex[:8]
            rs = self.client.post("/api/notes/sync", headers=h, json={
                "clientId": "r64-nb",
                "upsertNotebooks": [
                    {"id": nb_a, "name": "AI协作区", "createdAt": 1000},
                    {"id": nb_b, "name": "个人隐私区", "createdAt": 2000},
                ],
                "upsertNotes": [
                    {"id": n_a, "notebookId": nb_a, "title": "协作文档", "content": "协作关键词 alpha",
                     "tags": ["协作标签"], "createdAt": 1000, "updatedAt": 1000},
                    {"id": n_b, "notebookId": nb_b, "title": "私人日记", "content": "私密关键词 alpha",
                     "tags": ["私密标签"], "createdAt": 2000, "updatedAt": 2000},
                ],
            })
            self.assertEqual(rs.status_code, 200, rs.text)

            # 不存在的笔记本拒绝创建
            bad = self.client.post("/api/tokens", headers=h, json={"name": "bad", "notebookId": "nonexistent"})
            self.assertEqual(bad.status_code, 400)

            # 创建仅限 nb_a 的令牌
            tr = self.client.post("/api/tokens", headers=h, json={
                "name": "协作专用", "scope": "full", "expiresInDays": 30, "notebookId": nb_a,
            })
            self.assertEqual(tr.status_code, 200, tr.text)
            td = tr.json()
            self.assertEqual(td["notebookId"], nb_a)
            self.assertEqual(td["notebookName"], "AI协作区")
            ph = {"X-Access-Token": td["token"]}

            # 列表返回 notebookId / notebookName
            tl = self.client.get("/api/tokens", headers=h).json()["items"]
            hit_t = next(x for x in tl if x["id"] == td["id"])
            self.assertEqual(hit_t["notebookId"], nb_a)
            self.assertEqual(hit_t["notebookName"], "AI协作区")
            self.assertFalse(hit_t["notebookMissing"])

            # 1) 笔记本列表 / 笔记列表 / 标签 / 搜索均只看到 nb_a
            nbs = self.client.get("/api/open/v1/notebooks", headers=ph).json()["items"]
            self.assertEqual([x["id"] for x in nbs], [nb_a])
            all_notes = self.client.get("/api/open/v1/notes", headers=ph).json()["items"]
            self.assertEqual([x["id"] for x in all_notes], [n_a])
            self.assertEqual(self.client.get(f"/api/open/v1/notes?notebook_id={nb_b}", headers=ph).status_code, 403)
            tags = [x["tag"] for x in self.client.get("/api/open/v1/tags", headers=ph).json()["items"]]
            self.assertEqual(tags, ["协作标签"])
            hits = self.client.get("/api/search?q=alpha", headers=ph).json()["hits"]
            self.assertEqual([x["id"] for x in hits], [n_a])
            self.assertEqual(self.client.get(f"/api/search?q=alpha&notebookId={nb_b}", headers=ph).status_code, 403)

            # 2) 越界读/大纲/版本/改/局部替换/追加/回滚/删均返回 403
            for method, path, payload in [
                ("GET", f"/api/open/v1/notes/{n_b}", None),
                ("GET", f"/api/open/v1/notes/{n_b}/outline", None),
                ("GET", f"/api/open/v1/notes/{n_b}/revisions", None),
                ("PUT", f"/api/open/v1/notes/{n_b}", {"title": "篡改"}),
                ("POST", f"/api/open/v1/notes/{n_b}/replace", {"oldText": "私密", "newText": "x"}),
                ("POST", f"/api/open/v1/notes/{n_b}/append", {"text": "x"}),
                ("POST", f"/api/open/v1/notes/{n_b}/revert", {}),
                ("DELETE", f"/api/open/v1/notes/{n_b}", None),
            ]:
                resp = self.client.request(method, path, headers=ph, json=payload)
                self.assertEqual(resp.status_code, 403, f"{method} {path} 越界必须 403，实得 {resp.status_code}")

            # 3) 授权本内：新建不传 notebookId 自动落在 nb_a；尝试移动到 nb_b 被 403 拒绝
            cr = self.client.post("/api/open/v1/notes", headers=ph, json={"title": "AI草稿", "content": "初稿"})
            self.assertEqual(cr.status_code, 200, cr.text)
            self.assertEqual(cr.json()["note"]["notebookId"], nb_a)
            cr_id = cr.json()["note"]["id"]
            mv = self.client.put(f"/api/open/v1/notes/{cr_id}", headers=ph, json={"notebookId": nb_b})
            self.assertEqual(mv.status_code, 403)
            cr_other = self.client.post("/api/open/v1/notes", headers=ph,
                                        json={"title": "越界新建", "content": "x", "notebookId": nb_b})
            self.assertEqual(cr_other.status_code, 403)
        finally:
            self._cleanup(uid, tok)

    def test_02_mcp_write_log_and_one_click_undo_with_conflict_guard(self):
        """外部/MCP 写操作日志与一键还原：覆盖增/改/局部替换/追加/删/恢复、冲突保护与强制还原。"""
        h, uid, tok = self._mk_user("r64_undo")
        try:
            nb = "nbu" + uid[:8]
            self.client.post("/api/notes/sync", headers=h, json={
                "clientId": "r64-undo",
                "upsertNotebooks": [{"id": nb, "name": "协作本", "createdAt": 1000}],
                "upsertNotes": [],
            })
            pat = self.client.post("/api/tokens", headers=h, json={"name": "Claude", "notebookId": nb}).json()["token"]
            ph = {"X-Access-Token": pat}

            # 1) 新建 → 一键撤销（移入回收站）
            c = self.client.post("/api/open/v1/notes", headers=ph, json={"title": "AI新建", "content": "原文", "tags": ["t1"]})
            self.assertEqual(c.status_code, 200)
            nid = c.json()["note"]["id"]
            c_log = c.json()["writeLogId"]

            # 2) 局部替换 → 记录日志
            rep = self.client.post(f"/api/open/v1/notes/{nid}/replace", headers=ph,
                                   json={"oldText": "原文", "newText": "改后内容"})
            self.assertEqual(rep.status_code, 200)
            rep_log = rep.json()["writeLogId"]
            self.assertEqual(rep.json()["note"]["content"], "改后内容")

            # 一键撤销局部替换 → 恢复「原文」
            u1 = self.client.post(f"/api/tokens/write-log/{rep_log}/undo", headers=h)
            self.assertEqual(u1.status_code, 200, u1.text)
            g1 = self.client.get(f"/api/open/v1/notes/{nid}", headers=ph).json()["note"]
            self.assertEqual(g1["content"], "原文")

            # 重复撤销被拒 400
            self.assertEqual(self.client.post(f"/api/tokens/write-log/{rep_log}/undo", headers=h).status_code, 400)

            # 3) 冲突保护：AI 更新后，用户在应用内手工修改了这篇笔记 → 普通 undo 返回 409，force=True 可还原
            upd = self.client.put(f"/api/open/v1/notes/{nid}", headers=ph, json={"title": "AI改名", "content": "AI覆盖"})
            self.assertEqual(upd.status_code, 200)
            upd_log = upd.json()["writeLogId"]
            # 模拟用户手工再改一次
            self.client.post("/api/notes/sync", headers=h, json={
                "clientId": "manual",
                "upsertNotes": [{"id": nid, "notebookId": nb, "title": "用户手改标题", "content": "用户手改内容",
                                 "tags": ["手工"], "createdAt": 1000, "updatedAt": upd.json()["note"]["updatedAt"] + 5000}],
            })
            conflict = self.client.post(f"/api/tokens/write-log/{upd_log}/undo", headers=h)
            self.assertEqual(conflict.status_code, 409)
            forced = self.client.post(f"/api/tokens/write-log/{upd_log}/undo", headers=h, json={"force": True})
            self.assertEqual(forced.status_code, 200, forced.text)
            g2 = self.client.get(f"/api/open/v1/notes/{nid}", headers=ph).json()["note"]
            self.assertEqual(g2["title"], "AI新建")
            self.assertEqual(g2["content"], "原文")

            # 4) 删除 → 撤销删除（恢复回存活状态）；撤销新建 → 移入回收站
            dl = self.client.delete(f"/api/open/v1/notes/{nid}", headers=ph)
            self.assertEqual(dl.status_code, 200)
            self.assertEqual(self.client.get(f"/api/open/v1/notes/{nid}", headers=ph).status_code, 404)
            self.assertEqual(self.client.post(f"/api/tokens/write-log/{dl.json()['writeLogId']}/undo", headers=h).status_code, 200)
            self.assertEqual(self.client.get(f"/api/open/v1/notes/{nid}", headers=ph).status_code, 200)

            self.assertEqual(self.client.post(f"/api/tokens/write-log/{c_log}/undo", headers=h).status_code, 200)
            self.assertEqual(self.client.get(f"/api/open/v1/notes/{nid}", headers=ph).status_code, 404)

            # 日志列表状态准确
            logs = self.client.get("/api/tokens/write-log", headers=h).json()["items"]
            self.assertGreaterEqual(len(logs), 4)
            by_id = {x["id"]: x for x in logs}
            self.assertIsNotNone(by_id[c_log]["undoneAt"])
            self.assertEqual(by_id[c_log]["actionText"], "新建笔记")
        finally:
            self._cleanup(uid, tok)

    def test_03_siyuan_zip_importer(self):
        """思源笔记 .sy.zip 自动识别与导入：保留标题、Markdown 结构、标签、时间、块引用与图片附件。"""
        import importers
        doc1 = {
            "ID": "20251201102030-abcdef1",
            "Type": "NodeDocument",
            "Properties": {
                "title": "思源项目周报",
                "created": "20251201102030",
                "updated": "20251202153000",
                "tags": "工作, 周报",
            },
            "Children": [
                {"Type": "NodeHeading", "HeadingLevel": 2, "Children": [{"Type": "NodeText", "Data": "本周进展"}]},
                {"Type": "NodeParagraph", "Children": [
                    {"Type": "NodeTextMark", "TextMarkType": "strong", "Data": "重点"},
                    {"Type": "NodeText", "Data": " 见 "},
                    {"Type": "NodeTextMark", "TextMarkType": "block-ref", "TextMarkBlockRefID": "20251201090000-abcdef2", "Data": "架构设计"},
                    {"Type": "NodeText", "Data": " #复盘 "},
                    {"Type": "NodeImage", "Children": [
                        {"Type": "NodeLinkText", "Data": "架构图"},
                        {"Type": "NodeLinkDest", "Data": "assets/arch.png"},
                    ]},
                ]},
                {"Type": "NodeCodeBlock", "CodeBlockInfo": "python", "Children": [
                    {"Type": "NodeCodeBlockCode", "Data": "print('siyuan')\n"},
                ]},
                {"Type": "NodeTable", "Children": [
                    {"Type": "NodeTableHead", "Children": [{"Type": "NodeTableRow", "Children": [
                        {"Type": "NodeTableCell", "Children": [{"Type": "NodeText", "Data": "项"}]},
                        {"Type": "NodeTableCell", "Children": [{"Type": "NodeText", "Data": "状态"}]},
                    ]}]},
                    {"Type": "NodeTableRow", "Children": [
                        {"Type": "NodeTableCell", "Children": [{"Type": "NodeText", "Data": "导入器"}]},
                        {"Type": "NodeTableCell", "Children": [{"Type": "NodeText", "Data": "完成"}]},
                    ]},
                ]},
            ],
        }
        doc2 = {
            "ID": "20251201090000-abcdef2",
            "Type": "NodeDocument",
            "Properties": {"title": "架构设计"},
            "Children": [{"Type": "NodeParagraph", "Children": [{"Type": "NodeText", "Data": "模块化设计"}]}],
        }
        buf = self._io.BytesIO()
        with self._zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("工作空间/20251201102030-abcdef1.sy", json.dumps(doc1, ensure_ascii=False))
            zf.writestr("工作空间/20251201090000-abcdef2.sy", json.dumps(doc2, ensure_ascii=False))
            zf.writestr("assets/arch.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
        bundle = importers.parse_import(buf.getvalue(), "siyuan-export.sy.zip", source="auto")
        self.assertEqual(bundle["source"], "siyuan")
        self.assertEqual(len(bundle["notes"]), 2)
        by_t = {n["title"]: n for n in bundle["notes"]}
        n1 = by_t["思源项目周报"]
        self.assertEqual(n1["notebook"], "工作空间")
        self.assertIn("工作", n1["tags"])
        self.assertIn("复盘", n1["tags"])
        self.assertIn("## 本周进展", n1["content"])
        self.assertIn("**重点**", n1["content"])
        self.assertIn("[[架构设计]]", n1["content"])
        self.assertIn("```python\nprint('siyuan')\n```", n1["content"])
        self.assertIn("| 项 | 状态 |", n1["content"])
        self.assertIn("jianji-asset://assets/arch.png", n1["content"])
        self.assertEqual(n1["created_at"], "2025-12-01T10:20:30Z")

    def test_04_joplin_jex_and_zip_importer(self):
        """Joplin .jex（tar）与 RAW Markdown ZIP 双格式自动识别：嵌套笔记本、标签、资源链接与去冲突。"""
        import importers
        rid = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        n1_id = "11111111111111111111111111111111"
        f1_id = "22222222222222222222222222222222"
        f2_id = "33333333333333333333333333333333"
        t_id = "44444444444444444444444444444444"
        nt_id = "55555555555555555555555555555555"
        files = {
            f"{f1_id}.md": f"工作\n\nid: {f1_id}\ntype_: 2\n",
            f"{f2_id}.md": f"子项目\n\nid: {f2_id}\nparent_id: {f1_id}\ntype_: 2\n",
            f"{n1_id}.md": (
                f"Joplin 会议纪要\n\n正文内容\n\n![白板](:/{rid})\n\n"
                f"id: {n1_id}\nparent_id: {f2_id}\n"
                f"created_time: 2025-10-01T08:00:00Z\nupdated_time: 2025-10-02T09:30:00Z\n"
                f"source_url: https://example.com/spec\nis_conflict: 0\ntype_: 1\n"
            ),
            f"{t_id}.md": f"会议\n\nid: {t_id}\ntype_: 4\n",
            f"{nt_id}.md": f"id: {nt_id}\nnote_id: {n1_id}\ntag_id: {t_id}\ntype_: 6\n",
            f"resources/{rid}.png": b"\x89PNG\r\n\x1a\n" + b"\x00" * 16,
        }
        # 1) JEX tar 格式
        tbuf = self._io.BytesIO()
        with self._tarfile.open(fileobj=tbuf, mode="w:gz") as tf:
            for nm, txt in files.items():
                raw = txt if isinstance(txt, bytes) else txt.encode("utf-8")
                ti = self._tarfile.TarInfo(name=nm)
                ti.size = len(raw)
                tf.addfile(ti, self._io.BytesIO(raw))
        jex = importers.parse_import(tbuf.getvalue(), "my-notes.jex", source="auto")
        self.assertEqual(jex["source"], "joplin")
        self.assertEqual(len(jex["notes"]), 1)
        note = jex["notes"][0]
        self.assertEqual(note["title"], "Joplin 会议纪要")
        self.assertEqual(note["notebook"], "工作/子项目")
        self.assertEqual(note["tags"], ["会议"])
        self.assertNotIn("type_: 1", note["content"])
        self.assertIn(f"jianji-asset://joplin:{rid}.png", note["content"])
        self.assertIn("https://example.com/spec", note["content"])
        self.assertEqual(len(jex["attachments"]), 1)

        # 2) RAW Markdown ZIP 格式
        zbuf = self._io.BytesIO()
        with self._zipfile.ZipFile(zbuf, "w") as zf:
            for nm, txt in files.items():
                zf.writestr(nm, txt)
        jzip = importers.parse_import(zbuf.getvalue(), "joplin-raw.zip", source="auto")
        self.assertEqual(jzip["source"], "joplin")
        self.assertEqual(len(jzip["notes"]), 1)
        self.assertEqual(jzip["notes"][0]["notebook"], "工作/子项目")
        self.assertEqual(jzip["notes"][0]["tags"], ["会议"])

    def test_05_no_agpl_pymupdf_in_runtime_deps(self):
        """合规守卫：后端运行时依赖锁不含 AGPL 的 pymupdf，已切至 Apache-2.0/BSD-3 的 pypdfium2。"""
        svc = (self._root / "backend" / "requirements-service.txt").read_text(encoding="utf-8").lower()
        lock = (self._root / "backend" / "requirements-locked.txt").read_text(encoding="utf-8").lower()
        self.assertNotIn("pymupdf", svc)
        self.assertNotIn("pymupdf", lock)
        self.assertIn("pypdfium2==", svc)
        self.assertIn("pypdfium2==", lock)


class TestRound65ShutdownAndMcpCas(unittest.TestCase):
    """Round65（2026-12-20，方案 A）：
    1. 容器 SIGTERM 优雅停机（主服务 SSE 立即唤醒 + timeout_graceful_shutdown + backup_loop 可中断等待）；
    2. 开放 API / MCP 全写工具 expectedUpdatedAt CAS 单源收口（规则 12）+ restore_note 非破坏注解。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        if ADMIN_H:
            cls.H = dict(ADMIN_H)
            r = cls.client.get("/api/me", headers=cls.H)
            assert r.status_code == 200, r.text
        else:
            r = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234", "mode": "token"})
            if r.status_code != 200:
                cls.client.post("/api/auth/register", json={"name": "周可", "pass": "pass1234"})
                r = cls.client.post("/api/auth/login", json={"name": "周可", "pass": "pass1234", "mode": "token"})
            cls.H = {"X-Auth-Token": r.json()["token"]}
            cls._logout_admin_tok = r.json()["token"]

    @classmethod
    def tearDownClass(cls):
        tok = getattr(cls, "_logout_admin_tok", "")
        if tok:
            cls.client.post("/api/auth/logout", headers={"X-Auth-Token": tok})

    def _mk_user(self, prefix: str):
        import uuid
        name = f"{prefix}-{uuid.uuid4().hex[:6]}"
        r = self.client.post("/api/auth/register", headers=self.H, json={"name": name, "pass": "User12345!"})
        self.assertEqual(r.status_code, 200, r.text)
        r2 = self.client.post("/api/auth/login", json={"name": name, "pass": "User12345!", "mode": "token"})
        self.assertEqual(r2.status_code, 200, r2.text)
        return {"X-Auth-Token": r2.json()["token"]}, r2.json()["user"]["id"], r2.json()["token"]

    def _cleanup(self, uid: str, tok: str):
        if tok:
            self.client.post("/api/auth/logout", headers={"X-Auth-Token": tok})
        self.client.delete(f"/api/users/{uid}?mode=purge", headers=self.H)

    def test_01_graceful_shutdown_sse_protocol_and_backup_loop(self):
        """主服务 SSE 唤醒、StallGuardedProtocol.shutdown 钩子、uvicorn timeout_graceful_shutdown、backup_loop 信号退出。"""
        import asyncio
        import inspect
        import threading
        import time
        import server_guard
        import backup_loop

        # 1) _cli_entry 同时配置了 timeout_graceful_shutdown 与 SSE shutdown hook
        src = inspect.getsource(main._cli_entry)
        self.assertIn('kwargs["timeout_graceful_shutdown"] = GRACEFUL_SHUTDOWN_TIMEOUT_SEC', src)
        self.assertIn("server_guard.on_shutdown(_signal_sse_shutdown)", src)

        # 2) SSE 等待在 _signal_sse_shutdown() 触发后 < 1s 立即返回 True（无需等 10s）
        async def _check_sse_wake():
            main._reset_sse_shutdown()
            task = asyncio.create_task(main._sse_wait_or_stop(10.0))
            await asyncio.sleep(0.05)
            t0 = time.monotonic()
            main._signal_sse_shutdown()
            stopped = await asyncio.wait_for(task, timeout=1.5)
            return stopped, time.monotonic() - t0

        try:
            stopped, elapsed = asyncio.run(_check_sse_wake())
            self.assertTrue(stopped, "停机信号触发后 SSE 等待应返回 True")
            self.assertLess(elapsed, 1.0, f"SSE 唤醒过慢：{elapsed:.2f}s")
        finally:
            main._reset_sse_shutdown()

        # 3) StallGuardedProtocol.shutdown() 触发 server_guard.on_shutdown 钩子
        fired = []
        server_guard.on_shutdown(lambda: fired.append("ok"))
        try:
            cls_proto = server_guard.stall_guarded()

            class _DummyProto(cls_proto):
                def __init__(self):
                    self.super_called = False

                def shutdown(self):
                    super().shutdown()
                    self.super_called = True

                def __getattr__(self, name):
                    raise AttributeError(name)

            # 用最小桩调用 StallGuardedProtocol.shutdown（不依赖完整 H11Protocol 状态）
            stub = cls_proto.__new__(cls_proto)
            stub.cycle = None
            stub.conn = type("C", (), {"send": lambda self, ev: None})()
            stub.transport = type("T", (), {"close": lambda self: None})()
            # 仅替换基类 shutdown 避免依赖 H11 内部状态
            base_cls = cls_proto.__mro__[1]
            orig_shutdown = base_cls.shutdown
            base_cls.shutdown = lambda self: None
            try:
                stub.shutdown()
            finally:
                base_cls.shutdown = orig_shutdown
            self.assertEqual(fired, ["ok"], "StallGuardedProtocol.shutdown 必须触发已登记的停机钩子")
        finally:
            if server_guard._shutdown_hooks:
                server_guard._shutdown_hooks.pop()

        # 4) backup_loop._wait_or_stop 在 _STOP.set() 后立即退出，且 main 注册了 SIGTERM/SIGINT
        backup_loop._STOP.clear()
        t = threading.Timer(0.05, backup_loop._STOP.set)
        t0 = time.monotonic()
        t.start()
        try:
            res = backup_loop._wait_or_stop(10.0)
            self.assertTrue(res)
            self.assertLess(time.monotonic() - t0, 1.0)
        finally:
            t.join(1.0)
            backup_loop._STOP.clear()
        bl_src = inspect.getsource(backup_loop._install_signal_handlers)
        self.assertIn("SIGTERM", bl_src)
        self.assertIn("SIGINT", bl_src)

    def test_02_cas_single_source_guard_across_all_open_write_endpoints(self):
        """规则 12 守卫：全部 5 个开放 API 修改/删除端点均走 _check_expected_updated_at 收口。"""
        import inspect
        helper_src = inspect.getsource(main._check_expected_updated_at)
        self.assertIn("_is_ai_excluded", helper_src)
        self.assertIn("409", helper_src)
        for fn in (main.open_update, main.open_replace, main.open_append, main.open_revert, main.open_delete):
            src = inspect.getsource(fn)
            self.assertIn("_check_expected_updated_at(", src, f"{fn.__name__} 必须复用 _check_expected_updated_at")

    def test_03_open_api_cas_on_replace_append_revert_delete_and_ai_excluded(self):
        """开放 API 实测：replace / append / revert / delete 传 expectedUpdatedAt 均能防覆盖并防私密探测。"""
        import uuid
        h, uid, tok = self._mk_user("r65_cas")
        try:
            nb_id = "nb65" + uid[:8]
            self.client.post("/api/notes/sync", headers=h, json={
                "clientId": "r65-cas",
                "upsertNotebooks": [{"id": nb_id, "name": "CAS测试本", "createdAt": 1000}],
                "upsertNotes": [],
            })
            pat = self.client.post("/api/tokens", headers=h, json={"name": "cas"}).json()["token"]
            ph = {"X-Access-Token": pat}

            # 新建笔记并记录初始版本
            c = self.client.post("/api/open/v1/notes", headers=ph, json={"title": "版本测试", "content": "第一行\n第二行"})
            self.assertEqual(c.status_code, 200)
            nid = c.json()["note"]["id"]
            v1 = c.json()["note"]["updatedAt"]

            # 1) replace: 过期版本 409 不写入；匹配版本成功
            stale_rep = self.client.post(f"/api/open/v1/notes/{nid}/replace", headers=ph,
                                         json={"oldText": "第一行", "newText": "篡改", "expectedUpdatedAt": v1 - 1})
            self.assertEqual(stale_rep.status_code, 409)
            ok_rep = self.client.post(f"/api/open/v1/notes/{nid}/replace", headers=ph,
                                      json={"oldText": "第一行", "newText": "第零行", "expectedUpdatedAt": v1})
            self.assertEqual(ok_rep.status_code, 200)
            v2 = ok_rep.json()["note"]["updatedAt"]
            self.assertGreater(v2, v1)

            # 2) append: 过期版本 409 不写入；匹配版本成功
            stale_app = self.client.post(f"/api/open/v1/notes/{nid}/append", headers=ph,
                                         json={"text": "不该追加", "expectedUpdatedAt": v1})
            self.assertEqual(stale_app.status_code, 409)
            ok_app = self.client.post(f"/api/open/v1/notes/{nid}/append", headers=ph,
                                      json={"text": "第三行", "expectedUpdatedAt": v2})
            self.assertEqual(ok_app.status_code, 200)
            v3 = ok_app.json()["note"]["updatedAt"]

            # 3) revert: 过期版本 409 不回退；匹配版本成功
            stale_rev = self.client.post(f"/api/open/v1/notes/{nid}/revert", headers=ph,
                                         json={"expectedUpdatedAt": v1})
            self.assertEqual(stale_rev.status_code, 409)
            ok_rev = self.client.post(f"/api/open/v1/notes/{nid}/revert", headers=ph,
                                      json={"expectedUpdatedAt": v3})
            self.assertEqual(ok_rev.status_code, 200)
            v4 = ok_rev.json()["note"]["updatedAt"]

            # 4) delete: 过期查询参数 409 不删除；匹配 expected_updated_at 成功删除
            stale_del = self.client.delete(f"/api/open/v1/notes/{nid}?expected_updated_at={v1}", headers=ph)
            self.assertEqual(stale_del.status_code, 409)
            self.assertEqual(self.client.get(f"/api/open/v1/notes/{nid}", headers=ph).status_code, 200)
            ok_del = self.client.delete(f"/api/open/v1/notes/{nid}?expected_updated_at={v4}", headers=ph)
            self.assertEqual(ok_del.status_code, 200)
            self.assertEqual(self.client.get(f"/api/open/v1/notes/{nid}", headers=ph).status_code, 404)

            # 5) 「不参与 AI」的笔记带错误 expectedUpdatedAt 调 append/delete 必须回 404 而非 409（防存在探测）
            sec = self.client.post("/api/notes/sync", headers=h, json={
                "clientId": "r65-sec",
                "upsertNotes": [{
                    "id": "sec" + uuid.uuid4().hex[:8], "notebookId": nb_id, "title": "私密",
                    "content": "秘密", "aiExcluded": True, "createdAt": 1000, "updatedAt": 5000,
                }],
            })
            sec_id = sec.json()["notes"][0]["id"] if sec.json().get("notes") else None
            if not sec_id:
                conn = main.get_db()
                try:
                    sec_id = conn.execute("SELECT id FROM notes WHERE user_id=? AND title='私密'", (uid,)).fetchone()["id"]
                finally:
                    conn.close()
            self.assertEqual(
                self.client.post(f"/api/open/v1/notes/{sec_id}/append", headers=ph,
                                 json={"text": "x", "expectedUpdatedAt": 1}).status_code,
                404,
            )
            self.assertEqual(
                self.client.delete(f"/api/open/v1/notes/{sec_id}?expected_updated_at=1", headers=ph).status_code,
                404,
            )
        finally:
            self._cleanup(uid, tok)

    def test_04_mcp_write_tools_cas_and_restore_note_annotation(self):
        """MCP 工具层：replace/append/tag/revert/delete 均支持可选 expected_updated_at 且冲突不落库；
        restore_note 标非破坏性写注解，delete_note 仍保持无 destructiveHint。"""
        import asyncio
        import mcp_tools

        h, uid, tok = self._mk_user("r65_mcp")
        try:
            nb_id = "nbm65" + uid[:8]
            self.client.post("/api/notes/sync", headers=h, json={
                "clientId": "r65-mcp",
                "upsertNotebooks": [{"id": nb_id, "name": "MCP测试本", "createdAt": 1000}],
                "upsertNotes": [],
            })
            pat = self.client.post("/api/tokens", headers=h, json={"name": "mcp-cas"}).json()["token"]
            user_pat = {"id": uid, "name": "r65", "pat_id": "p1", "pat_scope": "full", "pat_nb_id": ""}
            api = mcp_tools.InProcessApi(user_pat, main)
            # 直接校验 InProcessApi + register_tools 行为
            server = mcp_tools.build_server("jianji-test", lambda _ctx: api, version="1.0.0")
            tools = {t.name: t for t in asyncio.run(server.list_tools())}

            # 1) 注解检查：restore_note 为非破坏性写；delete_note 仍不声明 destructiveHint
            restore_ann = tools["restore_note"].annotations.model_dump(by_alias=True, exclude_none=True)
            self.assertIs(restore_ann.get("readOnlyHint"), False)
            self.assertIs(restore_ann.get("destructiveHint"), False)
            del_ann = tools["delete_note"].annotations.model_dump(by_alias=True, exclude_none=True) if tools["delete_note"].annotations else {}
            self.assertNotIn("destructiveHint", del_ann)

            # 2) 全部 6 个基于已有笔记的写工具参数表都含可选 expected_updated_at
            for name in ("update_note", "replace_in_note", "tag_note", "append_to_note", "revert_note", "delete_note"):
                schema = getattr(tools[name], "input_schema", None) or getattr(tools[name], "inputSchema", {}) or {}
                props = schema.get("properties") or {}
                self.assertIn("expected_updated_at", props, f"{name} 缺少 expected_updated_at")
                self.assertNotIn("expected_updated_at", schema.get("required") or [])

            # 3) 实测 InProcessApi 全部 CAS 路径（使用真实 PAT 用户行）
            conn = main.get_db()
            try:
                row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
                u = main.row_to_user(row)
                u["pat_scope"] = "full"
                u["pat_nb_id"] = ""
            finally:
                conn.close()
            real_api = mcp_tools.InProcessApi(u, main)
            srv2 = mcp_tools.MCPServer("jianji-real")
            fns = mcp_tools.register_tools(srv2, lambda _ctx: real_api)

            created = json.loads(fns["create_note"]("MCP CAS", "hello world", ["a"]))
            nid = created["id"]
            n0 = json.loads(fns["get_note"](nid))
            v0 = n0["updatedAt"]

            with self.assertRaises(mcp_tools.ToolError) as cm:
                fns["replace_in_note"](nid, "hello", "bad", expected_updated_at=v0 - 1)
            self.assertIn("409", str(cm.exception))

            r1 = json.loads(fns["replace_in_note"](nid, "hello", "hi", expected_updated_at=v0))
            v1 = r1["updatedAt"]
            self.assertGreater(v1, v0)

            with self.assertRaises(mcp_tools.ToolError):
                fns["tag_note"](nid, add_tags=["b"], expected_updated_at=v0)
            fns["tag_note"](nid, add_tags=["b"], expected_updated_at=v1)
            v2 = json.loads(fns["get_note"](nid))["updatedAt"]

            with self.assertRaises(mcp_tools.ToolError):
                fns["append_to_note"](nid, "tail", expected_updated_at=v1)
            r3 = json.loads(fns["append_to_note"](nid, "tail", expected_updated_at=v2))
            v3 = r3["updatedAt"]

            with self.assertRaises(mcp_tools.ToolError):
                fns["revert_note"](nid, expected_updated_at=v2)
            fns["revert_note"](nid, expected_updated_at=v3)
            v4 = json.loads(fns["get_note"](nid))["updatedAt"]

            with self.assertRaises(mcp_tools.ToolError):
                fns["delete_note"](nid, expected_updated_at=v3)
            fns["delete_note"](nid, expected_updated_at=v4)
            restored = json.loads(fns["restore_note"](nid))
            self.assertEqual(restored["id"], nid)
        finally:
            self._cleanup(uid, tok)

    def test_05_http_api_forwards_expected_updated_at(self):
        """本地接入 HttpApi（stdio MCP）必须把 expected_updated_at 正确透传到全部写端点。"""
        import http.server as _hs
        import json as _json
        import threading
        import mcp_tools

        seen = []

        class _H(_hs.BaseHTTPRequestHandler):
            def _record(self, method):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n).decode("utf-8") if n else ""
                seen.append((method, self.path, body))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(_json.dumps({"ok": True, "note": {"id": "n1", "updatedAt": 99}}).encode("utf-8"))

            def do_POST(self): self._record("POST")
            def do_PUT(self): self._record("PUT")
            def do_DELETE(self): self._record("DELETE")
            def log_message(self, *a): pass

        srv = _hs.HTTPServer(("127.0.0.1", 0), _H)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            api = mcp_tools.HttpApi(f"http://127.0.0.1:{srv.server_address[1]}", "jk8_test")
            api.replace_in_note("n1", "old", "new", False, expected_updated_at=101)
            api.append_to_note("n1", "tail", expected_updated_at=102)
            api.revert_note("n1", None, expected_updated_at=103)
            api.delete_note("n1", expected_updated_at=104)
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(2)

        self.assertEqual(len(seen), 4)
        self.assertEqual(seen[0][0:2], ("POST", "/api/open/v1/notes/n1/replace"))
        self.assertEqual(_json.loads(seen[0][2])["expectedUpdatedAt"], 101)
        self.assertEqual(seen[1][0:2], ("POST", "/api/open/v1/notes/n1/append"))
        self.assertEqual(_json.loads(seen[1][2])["expectedUpdatedAt"], 102)
        self.assertEqual(seen[2][0:2], ("POST", "/api/open/v1/notes/n1/revert"))
        self.assertEqual(_json.loads(seen[2][2])["expectedUpdatedAt"], 103)
        self.assertEqual(seen[3][0:2], ("DELETE", "/api/open/v1/notes/n1?expected_updated_at=104"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
