"""Round66：Docker 一键升级（update_apply.py + updater_sidecar.py + /api/update/apply*）测试。

外呼与 docker.sock 全部打桩：update_check.fetch_verified_manifest / urllib 均不触网，
Engine API 不真的调用（侧车只测纯函数与 HTTP 鉴权，起真服务的部分用假密钥文件）。
运行：backend\\.venv\\Scripts\\python -m unittest tests.test_update_apply -v
"""
import base64
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

# 与 test_api.py 同款隔离：import main 前设环境（main 在 import 期 init_db）
TEST_DB = Path(tempfile.gettempdir()) / "jianji-test-apply.db"
TEST_DATA = Path(tempfile.gettempdir()) / "jianji-test-apply-data"
os.environ["NOTES_APP_DB"] = str(TEST_DB)
os.environ["JIANJI_DATA_DIR"] = str(TEST_DATA)

import update_apply  # noqa: E402
import update_check  # noqa: E402
import updater_sidecar  # noqa: E402
import main  # noqa: E402
from tests.asgi_client import AsgiClient as TestClient  # noqa: E402


class TestUpdateApply(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        update_apply.init_apply_dir(str(self.tmp))
        os.environ.pop(update_apply.UPDATER_URL_ENV, None)
        self._clear_status()

    def tearDown(self):
        os.environ.pop(update_apply.UPDATER_URL_ENV, None)

    def _clear_status(self):
        try:
            (self.tmp / update_apply.STATUS_FILE).unlink()
        except OSError:
            pass

    def test_configured_follows_env(self):
        self.assertFalse(update_apply.configured())
        os.environ[update_apply.UPDATER_URL_ENV] = "http://updater:8082"
        self.assertTrue(update_apply.configured())

    def test_secret_generated_once_and_reused(self):
        s1 = update_apply.ensure_secret()
        s2 = update_apply.ensure_secret()
        self.assertEqual(s1, s2)
        self.assertGreaterEqual(len(s1), 32)
        self.assertTrue((self.tmp / update_apply.SECRET_FILE).is_file())

    def test_status_idle_and_envelope(self):
        st = update_apply.status()
        self.assertTrue(st["ok"])
        self.assertEqual(st["state"], "idle")

    def test_orphan_running_reports_failed(self):
        stale = time.time() - update_apply.RUNNING_FRESH_SEC - 60
        (self.tmp / update_apply.STATUS_FILE).write_text(
            json.dumps({"state": "running", "target": "9.9.9", "updatedAt": int(stale)}),
            encoding="utf-8")
        st = update_apply.status()
        self.assertEqual(st["state"], "failed")
        self.assertIn("长时间无响应", st["detail"])

    def test_start_unsupported_without_env(self):
        st = update_apply.start("1.0.47")
        self.assertFalse(st["ok"])
        self.assertEqual(st["state"], "unsupported")

    def _ready(self):
        os.environ[update_apply.UPDATER_URL_ENV] = "http://updater:8082"

    def test_start_manifest_failure_visible(self):
        self._ready()
        with mock.patch.object(update_check, "fetch_verified_manifest",
                               side_effect=update_check.UpdateCheckError("全部源不可达")):
            st = update_apply.start("1.0.47")
        self.assertFalse(st["ok"])
        self.assertIn("取更新清单失败", st["detail"])

    def test_start_same_version_reports_up_to_date_without_notifier_call(self):
        self._ready()
        with mock.patch.object(update_check, "fetch_verified_manifest",
                               return_value={"version": "1.0.47", "files": {}}):
            st = update_apply.start("1.0.47")
        self.assertTrue(st["ok"])
        self.assertEqual(st["state"], "up-to-date")
        self.assertEqual(st["target"], "1.0.47")

    def test_start_success_posts_secret_and_version(self):
        self._ready()
        posted = {}

        class FakeResp:
            status = 202

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=None):
            posted["url"] = req.full_url
            posted["body"] = json.loads(req.data.decode())
            return FakeResp()

        with mock.patch.object(update_check, "fetch_verified_manifest",
                               return_value={"version": "9.9.9", "files": {}}), \
             mock.patch.object(update_apply.urllib.request, "urlopen", side_effect=fake_urlopen):
            st = update_apply.start("1.0.47")
        self.assertTrue(st["ok"])
        self.assertEqual(st["state"], "running")
        self.assertEqual(st["stage"], "pull")
        self.assertTrue(posted["url"].endswith("/update"))
        self.assertEqual(posted["body"]["version"], "9.9.9")
        self.assertEqual(posted["body"]["secret"], update_apply.ensure_secret())

    def test_start_notifier_failure_visible_and_status_failed(self):
        self._ready()
        with mock.patch.object(update_check, "fetch_verified_manifest",
                               return_value={"version": "9.9.9", "files": {}}), \
             mock.patch.object(update_apply.urllib.request, "urlopen",
                               side_effect=OSError("连接被拒")):
            st = update_apply.start("1.0.47")
        self.assertFalse(st["ok"])
        self.assertIn("通知更新器失败", st["detail"])
        self.assertEqual(update_apply.status()["state"], "failed")

    def test_running_not_duplicated_within_fresh_window(self):
        self._ready()
        update_apply._write_status(state="running", target="9.9.9", updatedAt=int(time.time()))
        with mock.patch.object(update_check, "fetch_verified_manifest",
                               return_value={"version": "9.9.9", "files": {}}):
            st = update_apply.start("1.0.47")
        self.assertTrue(st["ok"])
        self.assertIn("已在进行中", st["detail"])


class TestUpdaterSidecar(unittest.TestCase):
    def test_split_image(self):
        f = updater_sidecar.split_image
        self.assertEqual(f("ghcr.io/kynnzhou/jianji:1.0.47"), ("ghcr.io/kynnzhou/jianji", "1.0.47"))
        self.assertEqual(f("docker.io/kynnzhou/jianji:latest"), ("docker.io/kynnzhou/jianji", "latest"))
        self.assertEqual(f("localhost:5000/jianji:1.0"), ("localhost:5000/jianji", "1.0"))
        self.assertEqual(f("kynnzhou/jianji"), ("kynnzhou/jianji", None))

    def test_repo_allowlist(self):
        ok = updater_sidecar.repo_allowed
        self.assertTrue(ok("kynnzhou/jianji"))
        self.assertTrue(ok("ghcr.io/kynnzhou/jianji"))
        self.assertTrue(ok("docker.io/kynnzhou/jianji"))
        self.assertTrue(ok("mirror.example.com/kynnzhou/jianji"))
        self.assertFalse(ok("evil.com/kynnzhou/jianji-fake"))
        self.assertFalse(ok("kynnzhou/other"))
        self.assertFalse(ok(""))

    def test_clone_spec_keeps_labels_entrypoint_and_healthcheck(self):
        old = {
            "Config": {
                "Image": "docker.io/kynnzhou/jianji:1.0.47",
                "Labels": {"com.docker.compose.service": "backup"},
                "Env": ["TZ=Asia/Shanghai"],
                "User": "10001:10001",
                "Entrypoint": ["python", "/opt/jianji/backend/backup_loop.py"],
                "Healthcheck": {"Test": ["NONE"]},
            },
            "HostConfig": {
                "Binds": ["/a:/b"],
                "NetworkMode": "jianji_default",
                "PortBindings": {"8008/tcp": [{"HostPort": "8008"}]},
                "Memory": 805306368,
                "ReadonlyRootfs": True,
                "CapDrop": ["ALL"],
                "Tmpfs": {"/tmp": "size=32m,mode=1777"},
            },
            "NetworkSettings": {"Networks": {
                "jianji_default": {"Aliases": ["jianji-backup", "backup"]},
            }},
        }
        spec = updater_sidecar._clone_spec(old, "docker.io/kynnzhou/jianji:1.0.48")
        self.assertEqual(spec["Image"], "docker.io/kynnzhou/jianji:1.0.48")
        self.assertEqual(spec["Labels"]["com.docker.compose.service"], "backup")
        self.assertEqual(spec["Entrypoint"], ["python", "/opt/jianji/backend/backup_loop.py"])
        self.assertEqual(spec["Healthcheck"], {"Test": ["NONE"]})
        self.assertEqual(spec["HostConfig"]["PortBindings"]["8008/tcp"][0]["HostPort"], "8008")
        self.assertTrue(spec["HostConfig"]["ReadonlyRootfs"])
        self.assertEqual(spec["NetworkingConfig"]["EndpointsConfig"]["jianji_default"]["Aliases"],
                         ["jianji-backup", "backup"])

    def test_http_auth_and_version_validation(self):
        tmp = Path(tempfile.mkdtemp())
        secret_file = tmp / "updater-secret"
        secret_file.write_text("s3cret", encoding="utf-8")
        status_file = tmp / "updater-status.json"
        with mock.patch.object(updater_sidecar, "SECRET_FILE", str(secret_file)), \
             mock.patch.object(updater_sidecar, "STATUS_FILE", str(status_file)):
            srv = updater_sidecar.ThreadingHTTPServer(("127.0.0.1", 0), updater_sidecar._Handler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                # 错误密钥 403
                req = urllib.request.Request(base + "/update", data=json.dumps(
                    {"secret": "wrong", "version": "1.0.48"}).encode(), method="POST")
                with self.assertRaises(urllib.request.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=5)
                self.assertEqual(ctx.exception.code, 403)
                # 正确密钥 + 非法版本 400
                req = urllib.request.Request(base + "/update", data=json.dumps(
                    {"secret": "s3cret", "version": "rm -rf"}).encode(), method="POST")
                with self.assertRaises(urllib.request.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=5)
                self.assertEqual(ctx.exception.code, 400)
                # 正确密钥 + 合法版本 → 202（do_update 在线程里、Engine API 未打桩会在状态里落失败，
                # 但触发响应本身必须是 202——这是「点一下立刻返回」的契约）
                req = urllib.request.Request(base + "/update", data=json.dumps(
                    {"secret": "s3cret", "version": "1.0.48"}).encode(), method="POST")
                resp = urllib.request.urlopen(req, timeout=5)
                self.assertEqual(resp.status, 202)
            finally:
                srv.shutdown()


class TestEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        update_apply.init_apply_dir(str(TEST_DATA))

    def _login(self, name="apply-user", role="user"):
        """与 test_update_download 同款：直接建库内会话（会话上限 10，勿新登录挤掉共享会话）。"""
        import uuid as uuid_mod
        conn = main.get_db()
        token = __import__("secrets").token_hex(32)
        try:
            salt, pwd_hash = main.new_pass_fields("pass1234")
            uid = uuid_mod.uuid4().hex
            conn.execute(
                "INSERT OR IGNORE INTO users (id, name, role, salt, pass_hash, created_at, created_by)"
                " VALUES (?,?,?,?,?,?,?)",
                (uid, name, role, salt, pwd_hash, main.now_ms(), ""))
            row = conn.execute("SELECT id, cred_version FROM users WHERE name = ?",
                               (name,)).fetchone()
            sid = uuid_mod.uuid4().hex
            conn.execute(
                "INSERT INTO sessions (token, token_hash, user_id, created_at, cred_version,"
                " user_agent, ip, last_used_at, sid) VALUES (?,?,?,?,?,?,?,?,?)",
                (sid, main._sha_secret(token), row["id"], main.now_ms(),
                 (row["cred_version"] if row["cred_version"] is not None else 1),
                 "test", "127.0.0.1", main.now_ms(), sid))
            conn.commit()
        finally:
            conn.close()
        return {"X-Auth-Token": token}

    def test_401_without_auth(self):
        self.assertEqual(self.client.post("/api/update/apply", json={}).status_code, 401)
        self.assertEqual(self.client.get("/api/update/apply/status").status_code, 401)

    def test_status_envelope_ok(self):
        h = self._login(name="apply-admin", role="admin")
        r = self.client.get("/api/update/apply/status", headers=h)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertIn(body["state"], ("idle", "running", "done", "failed", "unknown"))

    def test_member_cannot_trigger(self):
        """与 update.download 同口径：普通成员发不起一键升级（403），看进度仍可。"""
        h = self._login()
        r = self.client.post("/api/update/apply", json={}, headers=h)
        self.assertEqual(r.status_code, 403, "普通成员不得触发一键升级")
        self.assertEqual(
            self.client.get("/api/update/apply/status", headers=h).status_code, 200)


if __name__ == "__main__":
    unittest.main()
