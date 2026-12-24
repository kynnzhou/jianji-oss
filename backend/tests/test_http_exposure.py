"""明文 HTTP 暴露提示（access_hint.py）测试：纯判断逐种输入过一遍，接口用测试客户端验证接线；
另有一组走真实 uvicorn 的守卫，钉住「来源与协议只按 trusted_proxy 判定」在真实服务上也成立。

运行：backend\\.venv\\Scripts\\python -m unittest tests.test_http_exposure -v
"""
import atexit
import http.client
import importlib.util
import inspect
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

import access_hint

# 导入 main 会初始化数据库与数据目录。全量跑时本模块按文件名排在 test_api 之后，路径已由它隔离好
# （所以这个文件名不能改成排在 test_api 前面的）；单独跑本模块时在这里补上隔离路径——每次一个全新的
# 临时目录（库是干净的，第一个注册的用户就是管理员）——绝不让测试碰 backend/data.db 与 backend/data/。
if "main" not in sys.modules and not os.environ.get("NOTES_APP_DB"):
    _ROOT = Path(tempfile.mkdtemp(prefix="jianji-http-exposure-"))
    os.environ["NOTES_APP_DB"] = str(_ROOT / "test.db")
    os.environ["JIANJI_DATA_DIR"] = str(_ROOT / "data")


class TestSplitHost(unittest.TestCase):
    def test_strips_port_and_brackets(self):
        self.assertEqual(access_hint.split_host("kynn.top:8000"), "kynn.top")
        self.assertEqual(access_hint.split_host("192.168.0.30:18000"), "192.168.0.30")
        self.assertEqual(access_hint.split_host("[::1]:8000"), "::1")
        self.assertEqual(access_hint.split_host("[2001:db8::1]:443"), "2001:db8::1")
        # 不带端口的裸 IPv6 有多个冒号，要原样返回，不能当成「主机名:端口」截断
        self.assertEqual(access_hint.split_host("2001:db8::1"), "2001:db8::1")
        self.assertEqual(access_hint.split_host("  nas.lan  "), "nas.lan")
        self.assertEqual(access_hint.split_host(""), "")
        self.assertEqual(access_hint.split_host(None), "")
        self.assertEqual(access_hint.split_host("[broken"), "")


class TestIpIsPublic(unittest.TestCase):
    def test_private_and_special_ranges_are_not_public(self):
        for ip in ("127.0.0.1", "::1", "192.168.0.30", "10.1.2.3", "172.16.0.1", "172.31.255.254",
                   "169.254.1.1", "100.100.1.1", "fd00::1", "fe80::1", "0.0.0.0", "224.0.0.1", "255.255.255.255",
                   "::ffff:192.168.0.1", "192.0.2.1", "198.51.100.7", "203.0.113.9", "2001:db8::1"):
            with self.subTest(ip=ip):
                self.assertFalse(access_hint.ip_is_public(ip))

    def test_public_addresses_are_public(self):
        for ip in ("175.10.231.207", "8.8.8.8", "1.1.1.1", "114.114.114.114", "2400:3200::1",
                   "2001:4860:4860::8888", "::ffff:8.8.8.8"):
            with self.subTest(ip=ip):
                self.assertTrue(access_hint.ip_is_public(ip))

    def test_not_an_ip_is_not_public(self):
        # 拿不准就不提示：空值、主机名、垃圾值都算「不是公网」
        for value in ("", None, "unknown", "example.com", "not-an-ip", "<script>"):
            with self.subTest(value=value):
                self.assertFalse(access_hint.ip_is_public(value))


class TestHostIsPublic(unittest.TestCase):
    def test_private_hosts(self):
        for host in ("localhost", "localhost:8000", "127.0.0.1:8008", "[::1]:8000", "192.168.0.30:8000",
                     "10.0.0.5", "172.16.3.4:18000", "nas", "jianji", "nas.lan", "NAS.LAN", "notes.local",
                     "jianji.home.arpa", "wiki.internal", "x.y.corp", "fw.home", "a.test", "b.invalid",
                     "c.example", "d.onion", "", None, "kynn.top."):
            with self.subTest(host=host):
                if host == "kynn.top.":
                    self.assertTrue(access_hint.host_is_public(host), "结尾的点只是 FQDN 写法")
                else:
                    self.assertFalse(access_hint.host_is_public(host))

    def test_public_hosts(self):
        for host in ("kynn.top", "kynn.top:8000", "notes.example-domain.com", "175.10.231.207:8000",
                     "8.8.8.8", "[2400:3200::1]:8000"):
            with self.subTest(host=host):
                self.assertTrue(access_hint.host_is_public(host))


class TestPlainHttpExposure(unittest.TestCase):
    def test_needs_all_three_conditions(self):
        pub_host, pub_client = "kynn.top:8000", "175.10.231.207"
        # 公网域名 + 公网来源 + 明文 → 提示
        self.assertTrue(access_hint.plain_http_exposure("http", pub_host, pub_client))
        # HTTPS → 不提示（大小写不敏感）
        self.assertFalse(access_hint.plain_http_exposure("https", pub_host, pub_client))
        self.assertFalse(access_hint.plain_http_exposure("HTTPS", pub_host, pub_client))
        # 来源是内网（在家里的局域网里用公网域名访问）→ 不提示
        self.assertFalse(access_hint.plain_http_exposure("http", pub_host, "192.168.0.20"))
        # 经反向代理进来、来源是代理本机 → 不提示（用户那一跳是不是加密由 scheme 决定）
        self.assertFalse(access_hint.plain_http_exposure("http", pub_host, "127.0.0.1"))
        # 地址是内网的 → 不管来源是哪里都不提示
        self.assertFalse(access_hint.plain_http_exposure("http", "192.168.0.30:8000", pub_client))
        self.assertFalse(access_hint.plain_http_exposure("http", "localhost:8008", pub_client))
        # Tailscale：来源在共享地址段 → 不提示（那段流量本身是加密的）
        self.assertFalse(access_hint.plain_http_exposure("http", pub_host, "100.64.1.9"))
        # 来源拿不准 → 不提示
        self.assertFalse(access_hint.plain_http_exposure("http", pub_host, ""))
        self.assertFalse(access_hint.plain_http_exposure("http", pub_host, "unknown"))

    def test_scheme_missing_counts_as_http(self):
        # scheme 缺失时只有地址和来源都像公网才提示，不会因为字段为空就乱报
        self.assertTrue(access_hint.plain_http_exposure("", "kynn.top", "8.8.8.8"))
        self.assertFalse(access_hint.plain_http_exposure("", "nas.lan", "8.8.8.8"))


class TestAccessState(unittest.TestCase):
    """设置页「访问加密」的三态：plain 与 plain_http_exposure 永远同真同假（同一份判定，提醒条与设置页不打架）。"""

    CASES = [  # (scheme, host, client, 期望状态)
        ("https", "kynn.top", "8.8.8.8", "https"),
        ("HTTPS", "192.168.1.30:8008", "192.168.1.20", "https"),
        ("http", "kynn.top:8000", "175.10.231.207", "plain"),
        ("", "kynn.top", "8.8.8.8", "plain"),
        ("http", "192.168.1.30:8008", "192.168.1.20", "lan"),  # 局域网
        ("http", "localhost:8008", "127.0.0.1", "lan"),        # 本机
        ("http", "kynn.top", "192.168.0.20", "lan"),           # 公网域名，但人在家里
        ("http", "kynn.top", "100.64.1.9", "lan"),             # Tailscale
        ("http", "kynn.top", "127.0.0.1", "lan"),              # 反代 / 隧道在旁，来源是代理
    ]

    def test_three_states(self):
        for scheme, host, client, want in self.CASES:
            with self.subTest(scheme=scheme, host=host, client=client):
                state = access_hint.access_state(scheme, host, client)
                self.assertEqual(state, want)
                self.assertEqual(state == "plain", access_hint.plain_http_exposure(scheme, host, client))

    def test_states_are_the_documented_values(self):
        self.assertEqual(
            (access_hint.STATE_HTTPS, access_hint.STATE_LAN, access_hint.STATE_PLAIN), ("https", "lan", "plain"))


class TestEndpoint(unittest.TestCase):
    """/api/access/hint 的接线：登录页也要用，所以不要求登录；只反映这一次请求自身的三个事实（state 三态）。"""

    def setUp(self):
        import main
        from tests.asgi_client import AsgiClient
        self.main = main
        self.client = AsgiClient(main.app)

    def test_local_access_is_not_flagged(self):
        res = self.client.get("/api/access/hint")  # 测试客户端默认 Host 127.0.0.1、来源 127.0.0.1
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"ok": True, "state": "lan", "publicHost": False})

    def test_public_plain_http_is_flagged(self):
        res = self.client.get("/api/access/hint", headers={"Host": "kynn.top:8000"}, client=("175.10.231.207", 51000))
        self.assertEqual(res.json(), {"ok": True, "state": "plain", "publicHost": True})

    def test_https_via_registered_proxy_is_not_flagged(self):
        saved = self.main.CFG["trusted_proxy"]
        try:
            self.main.CFG["trusted_proxy"] = "127.0.0.1"
            # 来源是公网、地址是公网域名，但已登记的反向代理声明用户那一跳是 HTTPS → 不提示
            res = self.client.get("/api/access/hint", headers={
                "Host": "kynn.top", "X-Forwarded-For": "175.10.231.207", "X-Forwarded-Proto": "https"})
            self.assertEqual(res.json(), {"ok": True, "state": "https", "publicHost": True})
            # 同一个代理、同一来源，用户那一跳是明文 → 提示
            res = self.client.get("/api/access/hint", headers={
                "Host": "kynn.top", "X-Forwarded-For": "175.10.231.207", "X-Forwarded-Proto": "http"})
            self.assertEqual(res.json(), {"ok": True, "state": "plain", "publicHost": True})
        finally:
            self.main.CFG["trusted_proxy"] = saved

    def test_forged_headers_from_unregistered_source_cannot_flip_it(self):
        saved = self.main.CFG["trusted_proxy"]
        try:
            self.main.CFG["trusted_proxy"] = ""
            # 没登记反代时，外部伪造的 X-Forwarded-* 一概不采信：来源仍按直连地址算
            res = self.client.get("/api/access/hint", headers={
                "Host": "kynn.top", "X-Forwarded-For": "8.8.8.8", "X-Forwarded-Proto": "https"})
            self.assertEqual(res.json(), {"ok": True, "state": "lan", "publicHost": True}, "提醒看来源；地址像不像公网只看 Host")
        finally:
            self.main.CFG["trusted_proxy"] = saved


PROBE_PASS = "Probe12345!"



ADMIN_NAME, ADMIN_PASS = "exposure-admin", "Admin-pass-1"
ADMIN_DISPLAY = "管理员老周"


class _IsolatedApp(unittest.TestCase):
    """需要登录的用例的底座：独立临时库 + 单独加载一份 main（与 test_round65_enhancements 同法）。
    不依赖、也不扰动共享测试库与共享会话——全量跑时 tests.test_api 的管理员会话到本模块早已失效，
    共享库也可能已被换掉。子类拿到：main（隔离的那份）、asgi、admin_h；探针用户用 self.probe("名字")。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="jianji-exposure-")
        base = Path(cls._tmp.name)
        env = dict(
            JIANJI_RUNTIME_DIR=str(base),
            JIANJI_DATA_DIR=str(base / "data"),
            NOTES_APP_DB=str(base / "data.db"),
            JIANJI_CONFIG_PATH=str(base / "config.yaml"),
            JIANJI_IMPORT_TMP_DIR=str(base / "import"),
        )
        patcher = patch.dict(os.environ, env)
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        cls.addClassCleanup(cls._tmp.cleanup)
        spec = importlib.util.spec_from_file_location("_exposure_host", BACKEND / "main.py")
        cls.main = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls.main
        cls.addClassCleanup(sys.modules.pop, spec.name)
        with patch.object(threading.Thread, "start"):
            spec.loader.exec_module(cls.main)
        atexit.unregister(cls.main._share_views_exit)
        from tests.asgi_client import AsgiClient
        cls.asgi = AsgiClient(cls.main.app)
        # 全新的库：第一个注册的就是管理员。设个显示名——成员版指引里要显示它，而不是登录名
        r = cls.asgi.post("/api/auth/register", json={"name": ADMIN_NAME, "pass": ADMIN_PASS})
        assert r.status_code == 200, r.text
        cls.asgi.put("/api/users/" + r.json()["user"]["id"], json={"displayName": ADMIN_DISPLAY}, headers=cls._login())
        cls.admin_h = cls._login()

    @classmethod
    def _login(cls):
        lr = cls.asgi.post("/api/auth/login", json={"name": ADMIN_NAME, "pass": ADMIN_PASS, "mode": "token"})
        assert lr.status_code == 200, lr.text
        return {"X-Auth-Token": lr.json()["token"]}

    def probe(self, name):
        return probe_user(self.asgi, self.main, name, self.admin_h)


class probe_user:
    """临时成员：with self.probe("名字") as u → u.id / u.headers（登录一次拿到的令牌）。
    退出时先清掉失败记录（锁定按 (用户名, 来源) 计数，别的用例还用同一个来源），再经删除接口清干净。"""

    def __init__(self, asgi, host, name, admin_h):
        self.asgi, self.host, self.name, self.admin_h = asgi, host, name, admin_h
        self.id, self.headers = None, None

    def __enter__(self):
        r = self.asgi.post("/api/auth/register", json={"name": self.name, "pass": PROBE_PASS}, headers=self.admin_h)
        assert r.status_code == 200, r.text
        self.id = r.json()["user"]["id"]
        lr = self.asgi.post("/api/auth/login", json={"name": self.name, "pass": PROBE_PASS, "mode": "token"})
        assert lr.status_code == 200, lr.text
        self.headers = {"X-Auth-Token": lr.json()["token"]}
        return self

    def __exit__(self, *exc):
        conn = self.host.get_db()
        try:
            conn.execute("DELETE FROM login_attempts WHERE name = ?", (self.name,))
            conn.commit()
        finally:
            conn.close()
        d = self.asgi.delete("/api/users/" + self.id, params={"mode": "purge"}, headers=self.admin_h)
        assert d.status_code == 200, d.text

class TestGuideEndpoint(_IsolatedApp):
    """/api/access/guide：要登录；给的是指引弹窗要的实例信息——部署形态与管理员名字（成员版指路用），
    不带任何别的用户信息。"""

    def test_requires_login(self):
        res = self.asgi.get("/api/access/guide")
        self.assertEqual(res.status_code, 401)
        self.assertNotIn("admins", res.text)

    def test_member_gets_admin_names_only(self):
        with self.probe("guide-probe") as member:
            res = self.asgi.get("/api/access/guide", headers=member.headers)
            self.assertEqual(res.status_code, 200, res.text)
            body = res.json()
            self.assertEqual(set(body), {"ok", "state", "serverPlatform", "updateChannel", "admins"})
            self.assertIn(body["state"], ("https", "lan", "plain"))
            self.assertEqual(body["state"], self.asgi.get("/api/access/hint").json()["state"], "两个接口同一份判定")
            self.assertIn(body["serverPlatform"], ("windows", "fnos", "docker", "linux"))
            self.assertIn(body["updateChannel"], (None, "store"))
            # 只有管理员、显示名优先于登录名、成员本人不在里面
            self.assertEqual(body["admins"], [ADMIN_DISPLAY])
            self.assertNotIn(member.name, body["admins"])
            self.assertNotIn(member.id, res.text)

    def test_public_host_with_lan_source_is_lan_not_plain(self):
        # 公网域名、但人在内网：提醒条不出（不是 plain），设置页如实显示「局域网内访问」
        with self.probe("guide-probe") as member:
            res = self.asgi.get("/api/access/guide", headers=dict(member.headers, Host="kynn.top:8000"))
            self.assertEqual(res.json()["state"], "lan")


class TestLaunchOptions(unittest.TestCase):
    """生产入口必须关掉 uvicorn 自带的代理头处理，且用的是同一份启动参数。

    uvicorn 默认「直连来源是 127.0.0.1 就采信 X-Forwarded-*」，并在应用判断之前改写来源与协议：
    安全专项 #8（2026-11-24）的 XFF 显式登记因此在真实服务上没生效（当时只用 ASGI 测试客户端验过）。"""

    def test_proxy_headers_are_disabled_in_the_shared_launch_options(self):
        import main
        self.assertIs(main.uvicorn_launch_options().get("proxy_headers"), False)

    def test_production_entry_uses_them(self):
        import main
        src = inspect.getsource(main._cli_entry)
        self.assertEqual(src.count("kwargs = uvicorn_launch_options()"), 1)
        self.assertLess(src.index("kwargs = uvicorn_launch_options()"), src.index("uvicorn.run(app, host=host"))
        # 任何地方写死「开」都会让下面的默认值悄悄回来
        self.assertNotIn("proxy_headers=True", (BACKEND / "main.py").read_text(encoding="utf-8"))


class TestRealServerForwardedHeaders(_IsolatedApp):
    """真实 uvicorn + 生产启动参数，在真实套接字上验：没登记的来源，伪造 X-Forwarded-* 一概不采信
    （登录锁定锁得住、cookie 不被标成加密）；登记之后照常采信。

    AsgiClient 不经过 uvicorn 的代理头中间件，这一层只有在真实服务上才验得出来。"""

    @classmethod
    def setUpClass(cls):
        import uvicorn
        super().setUpClass()  # 隔离的那份 main 在 cls.main 上；真实服务跑的就是它
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        cls.port = sock.getsockname()[1]
        sock.close()
        cls.server = uvicorn.Server(uvicorn.Config(
            cls.main.app, host="127.0.0.1", port=cls.port, log_level="error", lifespan="off",
            loop="asyncio", **cls.main.uvicorn_launch_options()))
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        for _ in range(200):
            if cls.server.started:
                break
            time.sleep(0.05)
        if not cls.server.started:
            raise RuntimeError("测试用的 uvicorn 没起来")

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(timeout=10)

    def _http(self, method, path, headers=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        hdrs = {"Content-Type": "application/json"}
        hdrs.update(headers or {})
        conn.request(method, path, json.dumps(body).encode("utf-8") if body is not None else None, hdrs)
        res = conn.getresponse()
        raw = res.read()
        out = res.status, res.getheader("Set-Cookie") or "", json.loads(raw.decode("utf-8")) if raw[:1] in (b"{", b"[") else raw
        conn.close()
        return out

    def setUp(self):
        self._probe = self.probe("launch-probe-" + uuid.uuid4().hex[:6])
        self._probe.__enter__()
        self.name = self._probe.name

    def tearDown(self):
        self._probe.__exit__(None, None, None)

    def _wrong(self, xff):
        return self._http("POST", "/api/auth/login", {"X-Forwarded-For": xff},
                          {"name": self.name, "pass": "wrong-password"})[0]

    def test_forged_forwarded_for_cannot_rotate_past_the_lock(self):
        saved_limit, saved_proxy = self.main.LOCK_MAX_TRUSTED, self.main.CFG["trusted_proxy"]
        self.main.CFG["trusted_proxy"] = ""
        self.main.LOCK_MAX_TRUSTED = 3
        try:
            # 经本机隧道暴露时的攻击：每次猜错换一个伪造的来源，想永远凑不满锁定
            seq = [self._wrong("203.0.113.%d" % (i + 1)) for i in range(5)]
        finally:
            self.main.LOCK_MAX_TRUSTED, self.main.CFG["trusted_proxy"] = saved_limit, saved_proxy
        self.assertEqual(seq[-1], 429, seq)
        first_lock = seq.index(429) if 429 in seq else len(seq)
        self.assertTrue(all(code == 429 for code in seq[first_lock:]), seq)

    def test_unregistered_source_keeps_loopback_identity(self):
        saved = self.main.CFG["trusted_proxy"]
        self.main.CFG["trusted_proxy"] = ""
        try:
            status, _, body = self._http("GET", "/api/access/hint", {"Host": "kynn.top", "X-Forwarded-For": "8.8.8.8"})
            self.assertEqual((status, body), (200, {"ok": True, "state": "lan", "publicHost": True}))
            # 伪造「这一跳是 https」不能让会话 cookie 带上 Secure（否则明文环境里登录后 cookie 发不出去）
            status, cookie, _ = self._http("POST", "/api/auth/login",
                                           {"X-Forwarded-Proto": "https", "X-Forwarded-For": "8.8.8.8"},
                                           {"name": self.name, "pass": PROBE_PASS})
            self.assertEqual(status, 200)
            self.assertIn("jianji_session=", cookie)
            self.assertNotIn("secure", cookie.lower())
        finally:
            self.main.CFG["trusted_proxy"] = saved

    def test_registered_proxy_is_still_honored(self):
        saved = self.main.CFG["trusted_proxy"]
        self.main.CFG["trusted_proxy"] = "127.0.0.1"
        try:
            base = {"Host": "kynn.top", "X-Forwarded-For": "8.8.8.8"}
            status, _, body = self._http("GET", "/api/access/hint", dict(base, **{"X-Forwarded-Proto": "http"}))
            self.assertEqual(body, {"ok": True, "state": "plain", "publicHost": True}, "登记后采信来源：公网来源 + 公网地址 + 明文 → 提示")
            status, _, body = self._http("GET", "/api/access/hint", dict(base, **{"X-Forwarded-Proto": "https"}))
            self.assertEqual(body, {"ok": True, "state": "https", "publicHost": True}, "登记后采信协议：反代声明 https → 不提示")
            status, cookie, _ = self._http("POST", "/api/auth/login", {"X-Forwarded-Proto": "https"},
                                           {"name": self.name, "pass": PROBE_PASS})
            self.assertEqual(status, 200)
            self.assertIn("secure", cookie.lower(), "反代声明 https 时 cookie 要带 Secure")
        finally:
            self.main.CFG["trusted_proxy"] = saved


class TestCandidateAddresses(unittest.TestCase):
    """「手机上用」的局域网地址候选：纯判断（拼地址、过滤、排序）逐种输入过一遍。"""

    def test_split_port(self):
        self.assertEqual(access_hint.split_port("localhost:8008"), "8008")
        self.assertEqual(access_hint.split_port("[::1]:8008"), "8008")
        self.assertEqual(access_hint.split_port("localhost"), "")
        self.assertEqual(access_hint.split_port("[::1]"), "")
        self.assertEqual(access_hint.split_port("::1"), "", "裸 IPv6 没有方括号，不能当成主机名:端口")
        self.assertEqual(access_hint.split_port(""), "")
        self.assertEqual(access_hint.split_port(None), "")

    def test_filters_and_dedupes(self):
        ips = ["192.168.1.30", "127.0.0.1", "169.254.1.1", "224.0.0.1", "0.0.0.0", "240.0.0.1", "not-an-ip",
               "", None, "192.168.1.30", "::1", "10.0.0.5", "[172.20.0.2]"]
        self.assertEqual(access_hint.candidate_addresses(ips, "http", "8008"),
                         ["http://192.168.1.30:8008", "http://10.0.0.5:8008", "http://172.20.0.2:8008"])

    def test_primary_stays_first_and_rest_sorted(self):
        # 第一项是默认出口网卡上的地址，保持第一；其余 192.168 → 10 → 172.16~31 → 其它
        ips = ["10.1.2.3", "172.17.0.1", "192.168.0.5", "100.64.0.9", "192.168.1.1", "172.20.0.2", "175.10.231.207"]
        self.assertEqual(access_hint.candidate_addresses(ips, "http", "9000"), [
            "http://10.1.2.3:9000", "http://192.168.0.5:9000", "http://192.168.1.1:9000",
            "http://172.17.0.1:9000", "http://172.20.0.2:9000", "http://100.64.0.9:9000", "http://175.10.231.207:9000"])

    def test_drops_addresses_a_phone_can_never_reach(self):
        # 代理软件的 TUN 虚拟网卡（198.18.0.0/15 基准测试段）、文档示例段：手机连不上，不给当候选；
        # 组网工具分的 100.64 段与公网地址照常保留（手机装了同一个组网工具 / 服务器直接在公网上时能连）
        ips = ["198.18.0.1", "192.0.2.5", "203.0.113.9", "0.0.0.5", "100.64.0.9", "8.8.8.8", "192.168.0.41"]
        self.assertEqual(access_hint.candidate_addresses(ips, "http", "8008"),
                         ["http://100.64.0.9:8008", "http://192.168.0.41:8008", "http://8.8.8.8:8008"])

    def test_scheme_and_port(self):
        self.assertEqual(access_hint.candidate_addresses(["192.168.1.30"], "https", ""), ["https://192.168.1.30"])
        self.assertEqual(access_hint.candidate_addresses([], "http", "8008"), [])
        self.assertEqual(access_hint.candidate_addresses(["127.0.0.1"], "http", "8008"), [], "只有回环地址 = 没有候选")


class TestAddressesEndpoint(_IsolatedApp):
    """/api/access/addresses：要登录；探测结果换成固定值验接线，真探测只做冒烟（结果因机器而异）。"""

    def test_requires_login(self):
        res = self.asgi.get("/api/access/addresses")
        self.assertEqual(res.status_code, 401)
        self.assertNotIn("addresses", res.text)

    def test_wiring(self):
        saved = self.main.local_ipv4_addresses
        self.main.local_ipv4_addresses = lambda: ["192.168.1.30", "172.17.0.1", "127.0.0.1", "10.0.0.5"]
        try:
            with self.probe("addr-probe-" + uuid.uuid4().hex[:6]) as member:
                res = self.asgi.get("/api/access/addresses", headers=dict(member.headers, Host="localhost:8008"))
                self.assertEqual(res.status_code, 200, res.text)
                body = res.json()
                self.assertEqual(set(body), {"ok", "addresses", "serverPlatform"}, "只给候选地址和安装方式，不带别的")
                self.assertEqual(body["addresses"], ["http://192.168.1.30:8008", "http://10.0.0.5:8008", "http://172.17.0.1:8008"])
                self.assertIn(body["serverPlatform"], ("windows", "fnos", "docker", "linux"))
                # 已登记的反向代理声明这一跳是 https → 候选地址也用 https
                saved_proxy = self.main.CFG["trusted_proxy"]
                self.main.CFG["trusted_proxy"] = "127.0.0.1"
                try:
                    res = self.asgi.get("/api/access/addresses", headers=dict(
                        member.headers, Host="localhost:8443", **{"X-Forwarded-Proto": "https"}))
                    self.assertEqual(res.json()["addresses"][0], "https://192.168.1.30:8443")
                finally:
                    self.main.CFG["trusted_proxy"] = saved_proxy
        finally:
            self.main.local_ipv4_addresses = saved

    def test_real_probe_smoke(self):
        out = self.main.local_ipv4_addresses()
        self.assertIsInstance(out, list)
        for ip in out:
            addr = access_hint.ipaddress.IPv4Address(ip)
            self.assertFalse(addr.is_loopback, ip)
        self.assertEqual(len(out), len(set(out)), "不重复")


if __name__ == "__main__":
    unittest.main()
