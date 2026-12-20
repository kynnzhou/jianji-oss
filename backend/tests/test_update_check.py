"""R7 二期：应用内更新检查（update_check.py + /api/update/check）测试。

运行：backend\\.venv\\Scripts\\python -m unittest tests.test_update_check -v
外呼全部打桩（patch update_check._fetch），测试不触网。
"""
import base64
import os
import secrets
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

# 与 test_api.py 同款隔离：import main 前设环境（main 在 import 期 init_db）
TEST_DB = Path(tempfile.gettempdir()) / "jianji-test-update.db"
TEST_DATA = Path(tempfile.gettempdir()) / "jianji-test-update-data"
os.environ["NOTES_APP_DB"] = str(TEST_DB)
os.environ["JIANJI_DATA_DIR"] = str(TEST_DATA)

import nacl.signing

import update_apply
import update_check
import main
from tests.asgi_client import AsgiClient as TestClient  # noqa: E402


def _sign(raw: bytes, sk: nacl.signing.SigningKey) -> bytes:
    return base64.b64encode(sk.sign(raw).signature).decode()


class TestSemver(unittest.TestCase):
    def test_compare(self):
        f = update_check._semver_tuple
        self.assertGreater(f("1.0.15"), f("1.0.14"))
        self.assertGreater(f("1.1.0"), f("1.0.99"))
        self.assertEqual(f("1.0.14"), f("1.0.14"))
        self.assertLess(f("1.0.9"), f("1.0.10"))
        self.assertEqual(f(""), (0, 0, 0))
        self.assertEqual(f("abc"), (0, 0, 0))


class TestFetchVerified(unittest.TestCase):
    """验签公钥统一 patch 为现场生成的 self.sk 配对公钥（测试不依赖真公钥）。"""

    def setUp(self):
        self.sk = nacl.signing.SigningKey.generate()
        self.pub_hex = bytes(self.sk.verify_key).hex()
        self.manifest = b'{"version": "9.9.9", "files": {"windows_setup": {"name": "x"}}}'
        self.good_sig = _sign(self.manifest, self.sk)

    def test_good_signature_passes(self):
        with mock.patch.object(update_check, "PUBKEY_HEX", self.pub_hex), \
             mock.patch.object(update_check, "_fetch",
                               side_effect=[self.manifest, self.good_sig]):
            m = update_check.fetch_verified_manifest()
        self.assertEqual(m["version"], "9.9.9")

    def test_bad_signature_falls_to_next_source(self):
        bad_sig = _sign(self.manifest, nacl.signing.SigningKey.generate())  # 与验签公钥不配对
        with mock.patch.object(update_check, "PUBKEY_HEX", self.pub_hex), \
             mock.patch.object(update_check, "_fetch",
                               side_effect=[self.manifest, bad_sig,   # 源1 验签失败
                                            self.manifest, self.good_sig]):  # 源2 通过
            m = update_check.fetch_verified_manifest()
        self.assertEqual(m["version"], "9.9.9")

    def test_all_sources_fail_raises_with_both_hosts(self):
        with mock.patch.object(update_check, "_fetch", side_effect=OSError("网络不可达")):
            with self.assertRaises(update_check.UpdateCheckError) as ctx:
                update_check.fetch_verified_manifest()
        msg = str(ctx.exception)
        for host in (
            "gh-proxy.com",
            "gh-proxy.org",
            "fastly.jsdelivr.net",
            "cdn.jsdelivr.net",
            "raw.githubusercontent.com",
        ):
            self.assertIn(host, msg)

    def test_manifest_sources_have_short_timeout_and_domestic_mirrors_first(self):
        self.assertLessEqual(update_check.TIMEOUT_SEC, 6)
        hosts = [u.split("/")[2] for u in update_check.MANIFEST_URLS]
        self.assertGreaterEqual(len(hosts), 5)
        self.assertEqual(len(hosts), len(set(hosts)))
        self.assertLess(hosts.index("gh-proxy.org"), hosts.index("raw.githubusercontent.com"))
        self.assertLess(hosts.index("fastly.jsdelivr.net"), hosts.index("raw.githubusercontent.com"))

    def test_fetch_rejects_oversized_response(self):
        class FakeResp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, n=-1):
                return b"x" * n

        with mock.patch("urllib.request.urlopen", return_value=FakeResp()):
            with self.assertRaises(OSError):
                update_check._fetch("https://example.com/updates.json")


@mock.patch.dict(os.environ, JIANJI_UPDATE_CHANNEL="")
class TestCheck(unittest.TestCase):
    def setUp(self):
        update_check._cache.update(ts=0.0, ok=False, payload=None)
        self.sk = nacl.signing.SigningKey.generate()
        self.pub_hex = bytes(self.sk.verify_key).hex()

    def _patch_sources(self, version="9.9.9"):
        manifest = ('{"version": "%s", "notes": "n", "published_at": "t", "files": '
                    '{"windows_setup": {"name": "s.exe", "size": 1, "urls": ["u"]}}}'
                    % version).encode()
        return (mock.patch.object(update_check, "PUBKEY_HEX", self.pub_hex),
                mock.patch.object(update_check, "_fetch",
                                  side_effect=[manifest, _sign(manifest, self.sk)]))

    def test_check_shape_and_update_available(self):
        manifest = ('{"version": "9.9.9", "notes": "n", "published_at": "t", "files": '
                    '{"windows_setup": {"name": "s.exe", "size": 1, "urls": ["u"]}}}').encode()

        def fetch(url):
            return _sign(manifest, self.sk) if url.endswith(update_check.SIG_SUFFIX) else manifest

        pa = mock.patch.object(update_check, "PUBKEY_HEX", self.pub_hex)
        pb = mock.patch.object(update_check, "_fetch", side_effect=fetch)
        with pa, pb:
            r = update_check.check("1.0.15", force=True)
        self.assertTrue(r["ok"])
        self.assertTrue(r["updateAvailable"])
        self.assertEqual(r["latest"], "9.9.9")
        self.assertEqual(r["files"]["windows_setup"]["urls"], ["u"])
        # 部署形态随响应下发（判定只有 deploy_kind.current() 一处），前端据此给对应的升级方式：
        # Windows 安装包 / 飞牛 FPK / Docker 升级命令。四种形态都必须原样下发——漏一种就会给错
        for kind in ("windows", "fnos", "docker", "linux"):
            with pa, pb, mock.patch.object(update_check.deploy_kind, "current", return_value=kind):
                result = update_check.check("1.0.15", force=True)
                self.assertEqual(result["serverPlatform"], kind)
                self.assertNotIn("updateChannel", result)
        self.assertFalse(r["cached"])

    def test_store_bypasses_public_cache_and_never_fetches_even_on_force(self):
        with mock.patch.dict(os.environ, JIANJI_DEPLOY="fnos"), \
                mock.patch.object(update_check, "fetch_verified_manifest") as fetch:
            fetch.return_value = {"version": "9.9.9", "files": {"fnos_fpk": {"name": "a.fpk"}}}
            public = update_check.check("1.0.15")
            self.assertTrue(public["updateAvailable"])
            self.assertIn("fnos_fpk", public["files"])
            with mock.patch.dict(os.environ, JIANJI_UPDATE_CHANNEL="store"):
                for force in (False, True):
                    result = update_check.check("1.0.15", force=force)
                    self.assertEqual(result["updateChannel"], "store")
                    self.assertEqual(result["files"], {})
                    self.assertNotIn("latest", result)
            self.assertEqual(update_check.check("1.0.15"), dict(public, cached=True))
            fetch.assert_called_once_with()

    def test_check_same_version_not_available(self):
        pa, pb = self._patch_sources("1.0.15")
        with pa, pb:
            r = update_check.check("1.0.15", force=True)
        self.assertFalse(r["updateAvailable"])

    def test_check_failure_structure_visible(self):
        with mock.patch.dict(os.environ, JIANJI_DEPLOY="docker", JIANJI_UPDATE_CHANNEL="store"), \
                mock.patch.object(update_check, "_fetch", side_effect=OSError("断网")) as fetch:
            r = update_check.check("1.0.15", force=True)
            cached = update_check.check("1.0.15")
        self.assertFalse(r["ok"])
        self.assertIn("error", r)
        self.assertEqual(r["serverPlatform"], "docker")
        self.assertNotIn("updateChannel", r)
        self.assertEqual(cached, dict(r, cached=True))
        self.assertEqual(fetch.call_count, len(update_check.MANIFEST_URLS))

    def test_cache_hit_and_force_bypass(self):
        pa, pb = self._patch_sources("9.9.9")
        with pa, pb:
            update_check.check("1.0.15", force=True)
        # 缓存命中：不再外呼（_fetch 不打桩也不会触网）
        r = update_check.check("1.0.15")
        self.assertEqual(r["latest"], "9.9.9")
        self.assertTrue(r["cached"])
        # force 绕缓存且源失败 → 失败结构
        with mock.patch.object(update_check, "_fetch", side_effect=OSError("断网")):
            r2 = update_check.check("1.0.15", force=True)
        self.assertFalse(r2["ok"])


class TestEndpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)

    def _login(self):
        """直接在隔离库造用户+会话（自给自足）：不依赖 HTTP 注册的邀请限制，
        也不依赖 test_api 的会话存活性（全量跑后段会话可能被吊销类用例影响）。"""
        import uuid as uuid_mod

        conn = main.get_db()
        token = secrets.token_hex(32)
        try:
            salt, pwd_hash = main.new_pass_fields("pass1234")
            uid = uuid_mod.uuid4().hex
            conn.execute(
                "INSERT OR IGNORE INTO users (id, name, role, salt, pass_hash, created_at, created_by)"
                " VALUES (?,?,?,?,?,?,?)",
                (uid, "upd-check-user", "user", salt, pwd_hash, main.now_ms(), ""),
            )
            row = conn.execute("SELECT id, cred_version FROM users WHERE name = ?",
                               ("upd-check-user",)).fetchone()
            sid = uuid_mod.uuid4().hex
            conn.execute(
                "INSERT INTO sessions (token, token_hash, user_id, created_at, cred_version,"
                " user_agent, ip, last_used_at, sid) VALUES (?,?,?,?,?,?,?,?,?)",
                (sid, main._sha_secret(token), row["id"], main.now_ms(),
                 (row["cred_version"] if row["cred_version"] is not None else 1),
                 "test", "127.0.0.1", main.now_ms(), sid),
            )
            conn.commit()
        finally:
            conn.close()
        return {"X-Auth-Token": token}

    def test_401_without_auth(self):
        self.assertEqual(self.client.get("/api/update/check").status_code, 401)

    @mock.patch.dict(os.environ, JIANJI_DEPLOY="fnos", JIANJI_UPDATE_CHANNEL="store")
    def test_store_reports_channel_without_querying_a_version(self):
        with mock.patch.object(update_check, "_fetch") as fetch, \
                mock.patch.object(update_apply, "configured", return_value=False):
            response = self.client.get("/api/update/check?force=true", headers=self._login())
        fetch.assert_not_called()
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertIsInstance(body.pop("checkedAt"), int)
        self.assertEqual(body, {
            "ok": True, "serverPlatform": "fnos", "updateChannel": "store",
            "current": main.APP_VERSION, "updateAvailable": False, "files": {},
            "applySupported": False,
        })

    @mock.patch.dict(os.environ, JIANJI_DEPLOY="fnos", JIANJI_UPDATE_CHANNEL="")
    def test_failure_returns_renderable_body_not_500(self):
        h = self._login()
        # force 绕过模块级缓存（前序用例可能留有成功缓存）
        with mock.patch.object(update_check, "_fetch", side_effect=OSError("测试不触网")):
            r = self.client.get("/api/update/check?force=true", headers=h)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertFalse(body["ok"])  # 外呼失败 → 失败结构可见（红线 10），不抛 500
        self.assertIn("error", body)
        self.assertEqual(body["current"], main.APP_VERSION)
        self.assertEqual(body["serverPlatform"], "fnos")
        self.assertNotIn("updateChannel", body)


if __name__ == "__main__":
    unittest.main()
