# -*- coding: utf-8 -*-
"""Round68 注册方式 / 图片验证码 / 防刷 / 审核队列的守卫。

三层：
  TestCaptchaUnit        captcha.py 的纯逻辑（出图、核销、过期、耗时）
  TestRegistrationRules  registration.py 的纯逻辑（临时内存库：三档判定、频率窗口、申请的读写）
  TestRegistrationFlows  接口流程（独立临时库 + 单独加载一份 main，不碰共享测试库与真实 config.yaml）
  TestFreshInstance      空库实例：第一位注册者在任何一档下都不需要验证码
  TestSchemaUpgrade      从结构版本 3 的旧库启动 → 升到 4，账号与笔记原样
"""
import atexit
import base64
import importlib.util
import os
import random
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import unittest
import zlib
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from tests.asgi_client import AsgiClient
import captcha
import registration

ADMIN_NAME = "r68_admin"
ADMIN_PASS = "Round68-admin-pass"
MEMBER_NAME = "r68_member"
MEMBER_PASS = "Round68-member-pass"
APPLICANT_PASS = "Applicant-pass-1"
CODE = "x-jianji-error-code"  # AsgiClient 把响应头名统一成小写


def _load_host(tag: str, base: Path):
    """在 base 目录下单独加载一份 main（独立库与配置文件；后台线程不启动）。"""
    env = dict(
        JIANJI_RUNTIME_DIR=str(base),
        JIANJI_DATA_DIR=str(base / "data"),
        NOTES_APP_DB=str(base / "data.db"),
        JIANJI_CONFIG_PATH=str(base / "config.yaml"),
        JIANJI_IMPORT_TMP_DIR=str(base / "import"),
    )
    patcher = patch.dict(os.environ, env)
    patcher.start()
    spec = importlib.util.spec_from_file_location(tag, BACKEND / "main.py")
    host = importlib.util.module_from_spec(spec)
    sys.modules[tag] = host
    with patch.object(threading.Thread, "start"):
        spec.loader.exec_module(host)
    atexit.unregister(host._share_views_exit)
    return host, patcher


class _Isolated(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="jianji-r68-")
        cls.base = Path(cls._tmp.name)
        cls.host, cls._env_patcher = _load_host("_r68_host", cls.base)
        cls.addClassCleanup(cls._env_patcher.stop)
        cls.addClassCleanup(sys.modules.pop, "_r68_host")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.client = AsgiClient(cls.host.app)
        r = cls.client.post("/api/auth/register", json={"name": ADMIN_NAME, "pass": ADMIN_PASS})
        assert r.status_code == 200, r.text
        cls.admin_id = r.json()["user"]["id"]
        cls.admin_h = cls._login(ADMIN_NAME, ADMIN_PASS)
        assert cls.client.post("/api/auth/register", json={"name": MEMBER_NAME, "pass": MEMBER_PASS},
                               headers=cls.admin_h).status_code == 200
        cls.member_h = cls._login(MEMBER_NAME, MEMBER_PASS)

    @classmethod
    def _login(cls, name, password):
        lr = cls.client.post("/api/auth/login", json={"name": name, "pass": password})
        assert lr.status_code == 200, lr.text
        return {"X-Auth-Token": lr.json()["token"]}

    def setUp(self):
        self.saved_mode = self.host.CFG["registration_mode"]
        self.host.CFG["registration_mode"] = "invite"
        captcha.clear()
        with self.db() as conn:
            conn.execute("DELETE FROM throttle_attempts")
            conn.execute("DELETE FROM registration_requests")
            conn.commit()  # closing() 只负责关连接、不提交：不写这一行，清理等于没做

    def tearDown(self):
        self.host.CFG["registration_mode"] = self.saved_mode

    def db(self):
        # closing：Windows 上连接不关，测试类的临时目录在收尾时删不掉（文件被占）
        conn = sqlite3.connect(self.host.DB_PATH, timeout=10)
        conn.row_factory = sqlite3.Row
        return closing(conn)

    def set_mode(self, mode):
        self.host.CFG["registration_mode"] = mode

    def apply(self, name, ip=None, password=APPLICANT_PASS, **extra):
        """带一张有效验证码的自助注册请求。"""
        cap = self.host.captcha.issue(answer="AB23")
        kwargs = dict(json=dict({"name": name, "pass": password, "captchaId": cap["id"],
                                 "captchaAnswer": "ab23"}, **extra))
        if ip:
            kwargs["client"] = (ip, 40000)
        return self.client.post("/api/auth/register", **kwargs)

    def audit_rows(self, action):
        with self.db() as conn:
            return conn.execute("SELECT * FROM audit_log WHERE action = ? ORDER BY id", (action,)).fetchall()


class TestCaptchaUnit(unittest.TestCase):
    def tearDown(self):
        captcha.clear()

    def test_charset_drops_lookalikes(self):
        self.assertEqual(len(captcha.CHARS), 32)
        for ch in "0O1I":  # 0/O、1/I 两对最易混的字符只留一个
            self.assertNotIn(ch, captcha.CHARS)
        self.assertIn("L", captcha.CHARS)
        self.assertEqual(captcha.LENGTH, 4)

    def test_render_is_a_deterministic_png(self):
        rng_a, rng_b = random.Random(7), random.Random(7)
        a = captcha.render("K7MP", rng_a)
        b = captcha.render("K7MP", rng_b)
        self.assertEqual(a, b, "同一种子应出同一张图（测试可复现）")
        self.assertEqual(a[:8], b"\x89PNG\r\n\x1a\n")
        w, h = struct.unpack(">II", a[16:24])
        self.assertEqual((w, h), (captcha.WIDTH, captcha.HEIGHT))
        self.assertNotEqual(a, captcha.render("K7MQ", random.Random(7)))

    def _pixels(self, png):
        """自家编码器出的 PNG（滤波类型恒为 0）→ (宽, 高, RGB 像素)，测试里用来确认笔画真的画上去了。"""
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        pos, idat = 8, b""
        w = h = 0
        while pos < len(png):
            (length,) = struct.unpack(">I", png[pos:pos + 4])
            tag = png[pos + 4:pos + 8]
            if tag == b"IHDR":
                w, h = struct.unpack(">II", png[pos + 8:pos + 16])
            elif tag == b"IDAT":
                idat += png[pos + 8:pos + 8 + length]
            pos += 12 + length
        raw = zlib.decompress(idat)
        stride = w * 3
        rows = [raw[y * (stride + 1):(y + 1) * (stride + 1)] for y in range(h)]
        self.assertTrue(all(r[:1] == b"\x00" for r in rows), "每行滤波类型应为 0（None），否则这里按原文取像素不对")
        return w, h, b"".join(r[1:] for r in rows)

    def test_glyphs_are_actually_drawn_in_every_slot(self):
        png = captcha.render("7PEH", random.Random(3))
        w, h, rgb = self._pixels(png)
        bg = bytes(captcha._BG)
        ink = [0] * captcha.LENGTH
        for y in range(h):
            for x in range(w):
                if rgb[(y * w + x) * 3:(y * w + x) * 3 + 3] != bg:
                    ink[min(captcha.LENGTH - 1, x * captcha.LENGTH // w)] += 1
        self.assertGreater(sum(ink), w * h * 0.03, "画面里应有肉眼可见的笔画")
        self.assertTrue(all(n > w * h * 0.01 for n in ink), f"四个字符位都应有笔画，实际 {ink}")

    def test_answer_is_nowhere_in_the_image(self):
        # 答案只能留在服务端内存：图里、块的元数据里都不能出现明文（否则等于把答案发给客户端）
        for ans in ("AB23", "ZZZ9", "MMMM"):
            self.assertNotIn(ans.encode(), captcha.render(ans, random.Random(1)))
            self.assertNotIn(ans.lower().encode(), captcha.render(ans, random.Random(1)))

    def test_issue_then_verify_once_case_insensitive(self):
        cap = captcha.issue(now=1000, answer="ab23")
        self.assertEqual(set(cap), {"id", "png", "expiresMs"})
        self.assertEqual(cap["expiresMs"], captcha.TTL_MS)
        self.assertEqual(base64.b64decode(cap["png"])[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(captcha.verify(cap["id"], "  Ab23 ", now=1000 + captcha.TTL_MS - 1), "")
        self.assertEqual(captcha.verify(cap["id"], "AB23", now=1000 + 1), "captcha_required",
                         "核销即作废：用过的验证码不能再用")

    def test_wrong_answer_consumes_the_challenge(self):
        cap = captcha.issue(now=1000, answer="AB23")
        self.assertEqual(captcha.verify(cap["id"], "AB24", now=1010), "captcha_invalid")
        self.assertEqual(captcha.verify(cap["id"], "AB23", now=1020), "captcha_required", "答错即作废，不能在同一张图上接着猜")

    def test_expired_or_missing(self):
        cap = captcha.issue(now=1000, answer="AB23")
        self.assertEqual(captcha.verify(cap["id"], "AB23", now=1000 + captcha.TTL_MS), "captcha_required")
        self.assertEqual(captcha.verify("", "AB23"), "captcha_required")
        self.assertEqual(captcha.verify("no-such-id", "AB23"), "captcha_required")

    def test_answer_outside_charset_is_refused(self):
        with self.assertRaises(ValueError):
            captcha.issue(answer="0O1I")
        with self.assertRaises(ValueError):
            captcha.issue(answer="A")  # 位数不对也不行

    def test_generated_answer_is_from_charset(self):
        for _ in range(50):
            ans = captcha.new_answer(random.Random())
            self.assertEqual(len(ans), 4)
            self.assertTrue(all(ch in captcha.CHARS for ch in ans))

    def test_store_is_bounded_and_swept(self):
        for i in range(captcha.MAX_STORED + 5):
            captcha.issue(now=i, answer="AB23")
        self.assertEqual(captcha.stored(), captcha.MAX_STORED, "登记表有上限，不能被刷爆内存")
        captcha.verify("whatever", "x", now=10 ** 9)
        self.assertEqual(captcha.stored(), 0, "过期的一次清干净")

    def test_render_stays_cheap(self):
        t0 = time.perf_counter()
        for i in range(20):
            captcha.render(captcha.new_answer(random.Random(i)), random.Random(i))
        self.assertLess(time.perf_counter() - t0, 2.0, "出一张图应在几十毫秒内")


class TestRegistrationRules(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        registration.install_schema(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_normalize_mode_falls_back_to_strictest(self):
        self.assertEqual(registration.normalize_mode("approve"), "approve")
        self.assertEqual(registration.normalize_mode(" OPEN "), "open")
        for bad in ("", None, "public", 3, "invite;drop"):
            self.assertEqual(registration.normalize_mode(bad), "invite")

    def test_public_policy(self):
        self.assertEqual(registration.public_policy("invite", True), {"mode": "invite", "hasUsers": True, "captcha": False})
        self.assertEqual(registration.public_policy("approve", True), {"mode": "approve", "hasUsers": True, "captcha": True})
        self.assertEqual(registration.public_policy("open", True), {"mode": "open", "hasUsers": True, "captcha": True})
        for mode in registration.MODES:
            self.assertFalse(registration.public_policy(mode, False)["captcha"], "空库：第一位注册者不要验证码")

    def test_throttle_window(self):
        now = 1_000_000
        self.assertEqual(registration.throttle_state(self.conn, registration.KIND_REGISTER, "1.1.1.1", False, now), 0)
        for i in range(registration.REG_MAX_PER_IP_PUBLIC):
            registration.record_throttle(self.conn, registration.KIND_REGISTER, "1.1.1.1", now + i)
        remain = registration.throttle_state(self.conn, registration.KIND_REGISTER, "1.1.1.1", False, now + 500)
        self.assertEqual(remain, registration.WINDOW_MS - 500, "锚定窗口内最早一次")
        self.assertEqual(registration.throttle_state(self.conn, registration.KIND_REGISTER, "1.1.1.1", False, now + 500, slack=1), 0,
                         "记账之后放宽一次：到达上限的那一笔放行")
        # 限流期间再试不顺延
        registration.record_throttle(self.conn, registration.KIND_REGISTER, "1.1.1.1", now + 900)
        self.assertEqual(registration.throttle_state(self.conn, registration.KIND_REGISTER, "1.1.1.1", False, now + 1000),
                         registration.WINDOW_MS - 1000)
        # 窗口滑过最早的记录后放行
        self.assertEqual(registration.throttle_state(self.conn, registration.KIND_REGISTER, "1.1.1.1", False,
                                                     now + registration.WINDOW_MS + 1), 0)
        # 内网来源放宽到 30：公网额度用满时内网来源还没满
        self.assertEqual(registration.throttle_state(self.conn, registration.KIND_REGISTER, "1.1.1.1", True, now + 1000), 0)
        # 别的来源、别的动作互不影响
        self.assertEqual(registration.throttle_state(self.conn, registration.KIND_REGISTER, "1.1.1.2", False, now + 1000), 0)
        self.assertEqual(registration.throttle_state(self.conn, registration.KIND_CAPTCHA, "1.1.1.1", False, now + 1000), 0)

    def test_global_cap(self):
        now = 5_000_000
        for i in range(registration.REG_MAX_TOTAL):
            registration.record_throttle(self.conn, registration.KIND_REGISTER, f"10.0.{i // 256}.{i % 256}", now + i)
        self.assertEqual(registration.throttle_state(self.conn, registration.KIND_REGISTER, "8.8.8.8", False, now + 10),
                         registration.WINDOW_MS - 10, "换来源地址也绕不过全服务器合计的上限")

    def test_captcha_limits(self):
        self.assertEqual(registration.limits(registration.KIND_CAPTCHA, False),
                         (registration.CAPTCHA_MAX_PER_IP, registration.CAPTCHA_MAX_TOTAL))
        self.assertEqual(registration.limits(registration.KIND_REGISTER, False),
                         (registration.REG_MAX_PER_IP_PUBLIC, registration.REG_MAX_TOTAL))
        self.assertEqual(registration.limits(registration.KIND_REGISTER, True),
                         (registration.REG_MAX_PER_IP_TRUSTED, registration.REG_MAX_TOTAL))

    def test_minutes_ceiling(self):
        self.assertEqual(registration.minutes_ceiling(1), 1)
        self.assertEqual(registration.minutes_ceiling(60000), 1)
        self.assertEqual(registration.minutes_ceiling(60001), 2)
        self.assertEqual(registration.minutes_ceiling(0), 0)

    def test_clean_text(self):
        self.assertEqual(registration.clean_text("  张三\u0000，  产品部\n同事  ", 200), "张三， 产品部 同事")
        self.assertEqual(len(registration.clean_text("x" * 500, registration.NOTE_MAX)), registration.NOTE_MAX)
        self.assertEqual(registration.clean_text(None, 10), "")

    def test_request_lifecycle(self):
        now = 9_000_000
        registration.upsert_request(self.conn, "zhang", "s", "h1", "我是张三", "10.0.0.9", now, "rid-1")
        self.assertTrue(registration.name_reserved(self.conn, "zhang", now), "待审核的用户名被占住")
        self.assertFalse(registration.name_reserved(self.conn, "li", now))
        self.assertEqual(registration.pending_count(self.conn, now), 1)
        item = registration.list_pending(self.conn, now)[0]
        self.assertEqual(item["name"], "zhang")
        self.assertEqual(item["note"], "我是张三")
        self.assertNotIn("pass_hash", item, "管理台不拿口令哈希")
        self.assertIsNotNone(registration.get_pending(self.conn, "rid-1", now))
        # 到期：不再占名、列表不显示、审核时当作不存在
        self.conn.execute("UPDATE registration_requests SET expires_at = ?", (now - 1,))
        self.assertFalse(registration.name_reserved(self.conn, "zhang", now))
        self.assertEqual(registration.list_pending(self.conn, now), [])
        self.assertIsNone(registration.get_pending(self.conn, "rid-1", now))
        self.assertIsNone(registration.find_request(self.conn, "zhang", now))

    def test_reject_keeps_a_tombstone_then_reapply_replaces_it(self):
        now = 9_000_000
        registration.upsert_request(self.conn, "zhang", "s", "h1", "", "10.0.0.9", now, "rid-1")
        registration.reject_request(self.conn, "rid-1", "  请用   真实姓名 ", "admin-1", now)
        row = registration.find_request(self.conn, "zhang", now + 1)
        self.assertEqual(row["status"], "rejected")
        self.assertFalse(registration.name_reserved(self.conn, "zhang", now), "被拒的不再占用户名")
        self.assertEqual(registration.login_status_message(row), "申请未通过审核：请用 真实姓名")
        self.assertEqual(registration.list_pending(self.conn, now), [])
        # 重新申请：同一个用户名只有一份，旧的被拒记录被覆盖
        registration.upsert_request(self.conn, "zhang", "s2", "h2", "", "10.0.0.9", now + 10, "rid-2")
        self.assertEqual(registration.pending_count(self.conn, now + 10), 1)
        self.assertIsNone(self.conn.execute("SELECT id FROM registration_requests WHERE id = 'rid-1'").fetchone())
        pend = registration.find_request(self.conn, "zhang", now + 10)
        self.assertEqual((pend["id"], pend["status"]), ("rid-2", "pending"))
        self.assertEqual(registration.login_status_message(pend), "账号正在等待管理员审核，通过后才能登录")

    def test_reject_without_reason(self):
        registration.upsert_request(self.conn, "a", "s", "h", "", "", 1, "r")
        registration.reject_request(self.conn, "r", "", "", 2)
        self.assertEqual(registration.login_status_message(registration.find_request(self.conn, "a", 3)),
                         "申请未通过审核，如有疑问请联系管理员")

    def test_purge(self):
        now = 9_000_000
        registration.upsert_request(self.conn, "old", "s", "h", "", "", now - registration.PENDING_TTL_MS - 5, "old")
        registration.upsert_request(self.conn, "new", "s", "h", "", "", now, "new")
        registration.record_throttle(self.conn, registration.KIND_REGISTER, "1.1.1.1", now)
        registration.record_throttle(self.conn, registration.KIND_REGISTER, "1.1.1.1", now - registration.THROTTLE_RETAIN_MS - 1)
        counts = registration.purge(self.conn, now)
        self.assertEqual(counts, {"registration_requests": 1, "throttle_attempts": 1})
        self.assertEqual(registration.pending_count(self.conn, now), 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) AS c FROM throttle_attempts").fetchone()["c"], 1)

    def test_install_schema_is_idempotent(self):
        registration.install_schema(self.conn)
        registration.install_schema(self.conn)
        names = {r["name"] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"registration_requests", "throttle_attempts"} <= names)


class TestRegistrationFlows(_Isolated):
    def test_01_default_is_invite_and_old_behaviour_is_unchanged(self):
        self.assertEqual(self.host.CFG["registration_mode"], "invite", "配置里没写这一项时默认仅邀请")
        policy = self.client.get("/api/auth/policy")
        self.assertEqual(policy.status_code, 200)
        self.assertEqual(policy.json(), {"ok": True, "mode": "invite", "hasUsers": True, "captcha": False})
        self.assertNotIn("pending", policy.text, "待审核人数只给管理员看")
        res = self.client.post("/api/auth/register", json={"name": "路人甲", "pass": "Passw0rd-123"})
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()["detail"], self.host.INVITE_ONLY_DETAIL)
        self.assertEqual(res.headers.get(CODE), "invite_only")
        self.assertEqual(self.client.post("/api/auth/register", json={"name": "路人乙", "pass": "Passw0rd-123"},
                                          headers=self.member_h).status_code, 403, "普通成员不能建号")

    def test_02_invite_link_and_admin_need_no_captcha_in_any_mode(self):
        for mode in ("approve", "open"):
            self.set_mode(mode)
            inv = self.client.post("/api/invitations", headers=self.admin_h, json={"name": "受邀人"}).json()
            token = inv["url"].split("invite=", 1)[1]
            res = self.client.post("/api/auth/register",
                                   json={"name": f"受邀{mode}", "pass": "Passw0rd-123", "inviteToken": token})
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(res.json()["user"]["role"], "user")
            res = self.client.post("/api/auth/register", json={"name": f"管理员建{mode}", "pass": "Passw0rd-123"},
                                   headers=self.admin_h)
            self.assertEqual(res.status_code, 200, res.text)

    def test_03_open_mode_old_client_without_captcha_gets_an_upgrade_hint(self):
        self.set_mode("open")
        res = self.client.post("/api/auth/register", json={"name": "老客户端", "pass": "Passw0rd-123"})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.headers.get(CODE), "captcha_required")
        self.assertIn("刷新页面", res.json()["detail"])
        self.assertIn("更新简记", res.json()["detail"])
        with self.db() as conn:
            self.assertIsNone(conn.execute("SELECT id FROM users WHERE name = '老客户端'").fetchone())

    def test_04_open_mode_with_captcha_creates_the_account(self):
        self.set_mode("open")
        self.assertEqual(self.client.get("/api/auth/policy").json()["captcha"], True)
        res = self.apply("新人开")
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["user"]["role"], "user")
        self.assertEqual(self.client.post("/api/auth/login", json={"name": "新人开", "pass": APPLICANT_PASS}).status_code, 200)
        audit = [r["detail"] for r in self.audit_rows("user.create") if r["detail"].startswith("新人开")]
        self.assertEqual(audit, ["新人开 role=user via=open"])

    def test_05_wrong_or_reused_captcha_is_rejected(self):
        self.set_mode("open")
        cap = self.host.captcha.issue(answer="AB23")
        res = self.client.post("/api/auth/register", json={"name": "写错了", "pass": "Passw0rd-123",
                                                           "captchaId": cap["id"], "captchaAnswer": "AB24"})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.headers.get(CODE), "captcha_invalid")
        self.assertIn("验证码不正确", res.json()["detail"])
        res = self.client.post("/api/auth/register", json={"name": "还想用", "pass": "Passw0rd-123",
                                                           "captchaId": cap["id"], "captchaAnswer": "AB23"})
        self.assertEqual(res.status_code, 400, "答错一次就作废，不能在同一张图上再猜")
        self.assertEqual(res.headers.get(CODE), "captcha_required")

    def test_06_approve_flow_end_to_end(self):
        self.set_mode("approve")
        self.assertEqual(self.client.get("/api/auth/policy").json(), {"ok": True, "mode": "approve", "hasUsers": True, "captcha": True})
        res = self.apply("申请人甲", ip="203.0.113.9", note="  我是张三，\n产品部的  ")
        self.assertEqual(res.status_code, 403, res.text)
        self.assertEqual(res.headers.get(CODE), "registration_pending")
        self.assertEqual(res.json()["detail"], "申请已提交：管理员审核通过后即可登录")
        self.assertEqual(set(res.json()), {"detail"}, "响应体形状与别的拒绝一致，老客户端照旧显示这句")
        with self.db() as conn:
            self.assertIsNone(conn.execute("SELECT id FROM users WHERE name = '申请人甲'").fetchone(), "审核前不建号")
            stored = conn.execute("SELECT * FROM registration_requests WHERE name = '申请人甲'").fetchone()
        self.assertEqual((stored["note"], stored["ip"], stored["status"]), ("我是张三， 产品部的", "203.0.113.9", "pending"))
        self.assertTrue(stored["pass_hash"].startswith("$argon2"), "申请时就按正式账号的参数算好哈希")
        self.assertTrue(self.host.verify_pass(stored["pass_hash"], stored["salt"], APPLICANT_PASS))

        lst = self.client.get("/api/registration/requests", headers=self.admin_h)
        self.assertEqual(lst.status_code, 200)
        self.assertEqual([i["name"] for i in lst.json()["items"]], ["申请人甲"])
        self.assertNotIn("pass_hash", lst.text)
        self.assertNotIn("salt", lst.text)
        self.assertEqual(self.client.get("/api/registration/policy", headers=self.admin_h).json()["pending"], 1)

        # 申请人登录：密码输对才知道在审核；输错与查无此人一模一样
        pend = self.client.post("/api/auth/login", json={"name": "申请人甲", "pass": APPLICANT_PASS})
        self.assertEqual(pend.status_code, 403)
        self.assertEqual(pend.headers.get(CODE), "registration_pending")
        self.assertEqual(pend.json()["detail"], "账号正在等待管理员审核，通过后才能登录")
        wrong = self.client.post("/api/auth/login", json={"name": "申请人甲", "pass": "not-the-password"})
        nobody = self.client.post("/api/auth/login", json={"name": "没这个人", "pass": APPLICANT_PASS})
        self.assertEqual((wrong.status_code, wrong.json()), (nobody.status_code, nobody.json()))
        self.assertIsNone(wrong.headers.get(CODE))

        # 待审核的用户名被占住：管理员也不能用它建号
        res = self.client.post("/api/auth/register", json={"name": "申请人甲", "pass": "Passw0rd-123"}, headers=self.admin_h)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()["detail"], "用户名已存在")

        ok = self.client.post(f"/api/registration/requests/{stored['id']}/approve", headers=self.admin_h)
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["user"]["role"], "user")
        self.assertEqual(self.client.get("/api/registration/requests", headers=self.admin_h).json()["items"], [])
        self.assertEqual(self.client.post("/api/auth/login", json={"name": "申请人甲", "pass": APPLICANT_PASS}).status_code, 200,
                         "通过后用申请时设的密码登录")
        with self.db() as conn:
            user = conn.execute("SELECT * FROM users WHERE name = '申请人甲'").fetchone()
            self.assertEqual(user["created_by"], self.admin_id)
            self.assertEqual(conn.execute("SELECT COUNT(*) AS c FROM registration_requests").fetchone()["c"], 0)
        self.assertEqual([r["detail"] for r in self.audit_rows("user.create") if "申请人甲" in r["detail"]],
                         ["申请人甲 role=user via=approve"])
        self.assertEqual(len(self.audit_rows("registration.apply")), 1)
        self.assertEqual([r["detail"] for r in self.audit_rows("registration.approve")], ["申请人甲"])

    def test_07_reject_shows_reason_then_reapply(self):
        self.set_mode("approve")
        self.apply("申请人乙")
        rid = self.client.get("/api/registration/requests", headers=self.admin_h).json()["items"][0]["id"]
        res = self.client.post(f"/api/registration/requests/{rid}/reject", headers=self.admin_h, json={"reason": "请用真名"})
        self.assertEqual(res.status_code, 200, res.text)
        rejected = self.client.post("/api/auth/login", json={"name": "申请人乙", "pass": APPLICANT_PASS})
        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(rejected.headers.get(CODE), "registration_rejected")
        self.assertEqual(rejected.json()["detail"], "申请未通过审核：请用真名")
        self.assertEqual(self.client.get("/api/registration/requests", headers=self.admin_h).json()["items"], [],
                         "被拒的不在待审核列表里")
        self.assertEqual(self.client.post(f"/api/registration/requests/{rid}/approve", headers=self.admin_h).status_code, 404,
                         "处理过的不能再处理")
        # 可以重新申请（覆盖被拒的记录）
        self.assertEqual(self.apply("申请人乙").status_code, 403)
        with self.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) AS c FROM registration_requests WHERE name = '申请人乙'")
                             .fetchone()["c"], 1)
        self.assertEqual(self.client.post("/api/auth/login", json={"name": "申请人乙", "pass": APPLICANT_PASS}).json()["detail"],
                         "账号正在等待管理员审核，通过后才能登录")

    def test_08_reject_without_body(self):
        self.set_mode("approve")
        self.apply("申请人丙")
        rid = self.client.get("/api/registration/requests", headers=self.admin_h).json()["items"][0]["id"]
        res = self.client.post(f"/api/registration/requests/{rid}/reject", headers=self.admin_h)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(self.client.post("/api/auth/login", json={"name": "申请人丙", "pass": APPLICANT_PASS}).json()["detail"],
                         "申请未通过审核，如有疑问请联系管理员")

    def test_09_expired_application_is_gone(self):
        self.set_mode("approve")
        self.apply("过期申请")
        with self.db() as conn:
            conn.execute("UPDATE registration_requests SET expires_at = 1")
            conn.commit()
        self.assertEqual(self.client.post("/api/auth/login", json={"name": "过期申请", "pass": APPLICANT_PASS}).status_code, 401,
                         "过期的申请按「没这个人」处理，不泄露曾经有人申请过")
        self.assertEqual(self.client.get("/api/registration/requests", headers=self.admin_h).json()["items"], [])

    def test_10_approve_conflicts_with_an_existing_account(self):
        self.set_mode("approve")
        self.apply("重名申请")
        # 绕过占名（直接改库）造出「申请期间同名账号已存在」
        with self.db() as conn:
            rid = conn.execute("SELECT id FROM registration_requests WHERE name = '重名申请'").fetchone()["id"]
            conn.execute("INSERT INTO users (id, name, role, salt, pass_hash, created_at) VALUES ('u-dup', '重名申请', 'user', '', 'x', 1)")
            conn.commit()
        res = self.client.post(f"/api/registration/requests/{rid}/approve", headers=self.admin_h)
        self.assertEqual(res.status_code, 409)
        self.assertIn("已被占用", res.json()["detail"])

    def test_11_pending_cap(self):
        self.set_mode("approve")
        with patch.object(registration, "PENDING_CAP", 2):
            self.assertEqual(self.apply("排队1").status_code, 403)
            self.assertEqual(self.apply("排队2").status_code, 403)
            full = self.apply("排队3")
        self.assertEqual(full.status_code, 429)
        self.assertEqual(full.headers.get(CODE), "rate_limited")
        self.assertIn("申请较多", full.json()["detail"])

    def test_12_admin_endpoints_are_admin_only(self):
        self.assertEqual(self.client.get("/api/registration/policy").status_code, 401)
        self.assertEqual(self.client.get("/api/registration/requests").status_code, 401)
        self.assertEqual(self.client.get("/api/registration/policy", headers=self.member_h).status_code, 403)
        self.assertEqual(self.client.get("/api/registration/requests", headers=self.member_h).status_code, 403)
        self.assertEqual(self.client.post("/api/registration/requests/x/approve", headers=self.member_h).status_code, 403)
        self.assertEqual(self.client.post("/api/registration/requests/x/reject", headers=self.member_h).status_code, 403)
        self.assertEqual(self.client.put("/api/registration/policy", headers=self.member_h, json={"mode": "open"}).status_code, 403)
        self.assertEqual(self.host.CFG["registration_mode"], "invite")
        bad = self.client.put("/api/registration/policy", headers=self.admin_h, json={"mode": "everyone"})
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.host.CFG["registration_mode"], "invite", "认不出的值不改内存")

    def test_13_policy_switch_persists_to_config_file_and_is_audited(self):
        res = self.client.put("/api/registration/policy", headers=self.admin_h, json={"mode": "approve"})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json(), {"ok": True, "mode": "approve"})
        text = (self.base / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("registration_mode: approve", text, "落盘，重启后还是这一档")
        self.assertEqual(self.host.load_config()["registration_mode"], "approve")
        self.assertEqual(self.client.get("/api/auth/policy").json()["mode"], "approve", "不用重启")
        self.assertEqual([r["detail"] for r in self.audit_rows("registration.policy")], ["invite → approve"])
        # 再切一次：原位替换，不追加第二行
        self.client.put("/api/registration/policy", headers=self.admin_h, json={"mode": "open"})
        self.client.put("/api/registration/policy", headers=self.admin_h, json={"mode": "open"})
        text = (self.base / "config.yaml").read_text(encoding="utf-8")
        self.assertEqual(text.count("registration_mode:"), 1)
        self.assertIn("registration_mode: open", text)
        self.assertEqual(len(self.audit_rows("registration.policy")), 2, "值没变不留审计")

    def test_14_policy_write_failure_leaves_everything_unchanged(self):
        before = len(self.audit_rows("registration.policy"))
        with patch.object(self.host, "_write_top_level_scalar", side_effect=OSError("read-only")):
            res = self.client.put("/api/registration/policy", headers=self.admin_h, json={"mode": "open"})
        self.assertEqual(res.status_code, 500)
        self.assertIn("没有生效", res.json()["detail"])
        self.assertEqual(self.host.CFG["registration_mode"], "invite")
        self.assertEqual(len(self.audit_rows("registration.policy")), before, "没生效就不留审计")

    def test_15_register_is_rate_limited_per_source(self):
        self.set_mode("open")
        ip = ("203.0.113.77", 4000)
        codes = []
        for i in range(registration.REG_MAX_PER_IP_PUBLIC):
            codes.append(self.client.post("/api/auth/register", json={"name": f"刷子{i}", "pass": "Passw0rd-123"},
                                          client=ip).status_code)
        self.assertEqual(set(codes), {400}, "额度内的尝试照常处理（这里是没带验证码被拒）")
        blocked = self.client.post("/api/auth/register", json={"name": "刷子超", "pass": "Passw0rd-123"}, client=ip)
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.headers.get(CODE), "rate_limited")
        self.assertIn("操作太频繁", blocked.json()["detail"])
        self.assertGreaterEqual(int(blocked.headers["retry-after"]), 1)
        # 别的来源不受影响
        self.assertEqual(self.apply("别处的正常人", ip="203.0.113.78").status_code, 200)

    def test_16_invites_count_toward_the_same_limit(self):
        inv = self.client.post("/api/invitations", headers=self.admin_h, json={"name": "受邀人"}).json()
        token = inv["url"].split("invite=", 1)[1]
        ip = ("203.0.113.79", 4000)
        with patch.object(registration, "REG_MAX_PER_IP_PUBLIC", 2):
            self.assertEqual(self.client.post("/api/auth/register", json={"name": "受邀甲", "pass": "Passw0rd-123",
                                                                          "inviteToken": token}, client=ip).status_code, 200)
            bad = self.client.post("/api/auth/register", json={"name": "受邀乙", "pass": "Passw0rd-123",
                                                               "inviteToken": "bogus"}, client=ip)
            self.assertEqual(bad.status_code, 400, "额度内：照常处理")
            self.assertEqual(self.client.post("/api/auth/register", json={"name": "受邀丙", "pass": "Passw0rd-123"},
                                              client=ip).status_code, 429, "带不带邀请链接都计入同一个额度")

    def test_17_captcha_endpoint_and_its_limit(self):
        ip = ("203.0.113.80", 4000)
        res = self.client.get("/api/auth/captcha", client=ip)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(set(res.json()), {"ok", "id", "png", "expiresMs"})
        png = base64.b64decode(res.json()["png"])
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        with patch.object(registration, "CAPTCHA_MAX_PER_IP", 3):
            self.assertEqual(self.client.get("/api/auth/captcha", client=ip).status_code, 200)
            self.assertEqual(self.client.get("/api/auth/captcha", client=ip).status_code, 200)
            full = self.client.get("/api/auth/captcha", client=ip)
        self.assertEqual(full.status_code, 429)
        self.assertGreaterEqual(int(full.headers["retry-after"]), 1)

    def test_18_tables_and_version(self):
        self.assertEqual(self.host.DB_SCHEMA_VERSION, 4)
        self.assertEqual(self.client.get("/api/health").json()["schemaVersion"], 4)
        with self.db() as conn:
            names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"registration_requests", "throttle_attempts"} <= names)


class TestFreshInstance(_Isolated):
    """空库：第一位注册者在任何一档下都不需要验证码、也不需要走审核。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="jianji-r68-fresh-")
        cls.base = Path(cls._tmp.name)
        cls.host, cls._env_patcher = _load_host("_r68_fresh", cls.base)
        cls.addClassCleanup(cls._env_patcher.stop)
        cls.addClassCleanup(sys.modules.pop, "_r68_fresh")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.client = AsgiClient(cls.host.app)

    def setUp(self):
        self.saved_mode = self.host.CFG["registration_mode"]
        captcha.clear()

    def tearDown(self):
        self.host.CFG["registration_mode"] = self.saved_mode

    def db(self):
        conn = sqlite3.connect(self.host.DB_PATH, timeout=10)
        conn.row_factory = sqlite3.Row
        return closing(conn)

    def test_01_policy_on_an_empty_instance(self):
        for mode in registration.MODES:
            self.set_mode(mode)
            self.assertEqual(self.client.get("/api/auth/policy").json(),
                             {"ok": True, "mode": mode, "hasUsers": False, "captcha": False}, f"{mode}：空库不要验证码")
        self.assertEqual(self.client.get("/api/health").json()["hasUsers"], False)

    def test_02_first_admin_registers_without_captcha(self):
        # 这一条必须在空库上跑（上一条已确认过库是空的）：选最宽松的「自由注册」档，不带验证码直接成为管理员
        self.set_mode("open")
        res = self.client.post("/api/auth/register", json={"name": "首管", "pass": ADMIN_PASS})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["user"]["role"], "admin")
        self.assertEqual(self.client.get("/api/health").json()["hasUsers"], True)
        # 库非空之后，这一档就开始要验证码了
        self.assertEqual(self.client.get("/api/auth/policy").json()["captcha"], True)
        self.assertEqual(self.client.post("/api/auth/register", json={"name": "第二个", "pass": ADMIN_PASS}).headers.get(CODE),
                         "captcha_required")


class TestSchemaUpgrade(unittest.TestCase):
    """结构版本 3 的库（1.0.51）→ 新程序启动后升到 4：账号、笔记原样，新表就位，注册方式默认仅邀请。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="jianji-r68-upgrade-")
        cls.base = Path(cls._tmp.name)
        host, patcher = _load_host("_r68_old", cls.base)
        client = AsgiClient(host.app)
        assert client.post("/api/auth/register", json={"name": "老用户", "pass": "Old-pass-1234"}).status_code == 200
        token = client.post("/api/auth/login", json={"name": "老用户", "pass": "Old-pass-1234"}).json()["token"]
        headers = {"X-Auth-Token": token}
        sync = client.post("/api/notes/sync", headers=headers, json={
            "upsertNotebooks": [{"id": "nb1", "name": "旧笔记本", "createdAt": 1}],
            "upsertNotes": [{"id": "n1", "notebookId": "nb1", "title": "升级前的笔记", "content": "正文",
                             "tags": [], "createdAt": 2, "updatedAt": 2}]})
        assert sync.status_code == 200, sync.text
        patcher.stop()
        sys.modules.pop("_r68_old", None)
        # 退回 1.0.51 的结构：没有 Round68 的两张表，版本号是 3
        conn = sqlite3.connect(cls.base / "data.db")
        conn.execute("DROP TABLE registration_requests")
        conn.execute("DROP TABLE throttle_attempts")
        conn.execute("UPDATE app_meta SET value = '3' WHERE key = 'schema_version'")
        conn.commit()
        conn.close()

    def _start_new(self):
        host, patcher = _load_host("_r68_new", self.base)
        self.addCleanup(patcher.stop)
        self.addCleanup(sys.modules.pop, "_r68_new")
        return host, AsgiClient(host.app)

    def test_upgrade_keeps_data_and_adds_tables(self):
        host, client = self._start_new()
        self.assertEqual(host.CFG["registration_mode"], "invite", "老实例升级后行为不变")
        conn = sqlite3.connect(self.base / "data.db")
        conn.row_factory = sqlite3.Row
        self.assertEqual(conn.execute("SELECT value FROM app_meta WHERE key = 'schema_version'").fetchone()["value"], "4")
        names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"registration_requests", "throttle_attempts"} <= names)
        conn.close()
        lr = client.post("/api/auth/login", json={"name": "老用户", "pass": "Old-pass-1234"})
        self.assertEqual(lr.status_code, 200, "老账号照常登录")
        notes = client.get("/api/notes", headers={"X-Auth-Token": lr.json()["token"]}).json()
        self.assertEqual([n["title"] for n in notes["notes"]], ["升级前的笔记"])
        self.assertEqual(client.get("/api/auth/policy").json(),
                         {"ok": True, "mode": "invite", "hasUsers": True, "captcha": False})
        self.assertEqual(client.post("/api/auth/register", json={"name": "新人", "pass": "Passw0rd-123"}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
