"""R7 三期：服务端代下载更新包（update_download.py + /api/update/download*）测试。

外呼打桩：patch update_check.fetch_verified_manifest（假清单）+ update_download._download
（真实 SHA-256 落盘逻辑用本地文件模拟——校验逻辑保持真实路径覆盖）。
Round57 起「怎么取回一个源」在 update_fetch.py（它自己的测试见 test_update_fetch.py）；
这里另有两条把真取回逻辑接上假下载源、走完整状态机的用例。
"""
import hashlib
import os
import random
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

TEST_DB = Path(tempfile.gettempdir()) / "jianji-test-upddl.db"
TEST_DATA = Path(tempfile.gettempdir()) / "jianji-test-upddl-data"
os.environ["NOTES_APP_DB"] = str(TEST_DB)
os.environ["JIANJI_DATA_DIR"] = str(TEST_DATA)

import update_check
import update_download
import update_fetch
import main
from tests.asgi_client import AsgiClient as TestClient  # noqa: E402
from tests.fake_download_source import FakeSource  # noqa: E402

BODY = b"jianshi-yige-jiabao-" * 40  # 800 字节假安装包


def _entry(sha: str) -> dict:
    return {"name": "JianJi-Setup-test.exe", "sha256": sha, "size": len(BODY),
            "urls": ["https://mirror1.example/a", "https://mirror2.example/b"]}


class TestDownloader(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jianji-upddl-"))
        update_download.init_updates_dir(str(self.tmp))
        update_download._STATUS.update(state="idle", key="", received=0, total=0,
                                       source="", error="", file="", startedAt=0, finishedAt=0)
        self.good_sha = hashlib.sha256(BODY).hexdigest()

    def test_ready_happy_path(self):
        def fake_dl(url, dest, maxb, expected_size=0):  # 模拟真实 _download 副作用：写盘 + 返回哈希
            Path(dest).write_bytes(BODY)
            return self.good_sha

        with mock.patch.object(update_check, "fetch_verified_manifest",
                               return_value={"files": {"windows_setup": _entry(self.good_sha)}}), \
             mock.patch.object(update_download, "_download", side_effect=fake_dl):
            st = update_download.start("windows_setup", "1.0.16", sync=True)
        st = update_download.status()
        self.assertEqual(st["state"], "ready")
        self.assertEqual(st["file"], str(self.tmp / "updates" / "JianJi-Setup-test.exe"))
        # round26：total 在下载前落位（手机端据此渲染真实百分比）
        self.assertEqual(st["total"], len(BODY))
        self.assertEqual(hashlib.sha256(Path(st["file"]).read_bytes()).hexdigest(), self.good_sha)

    def test_reuses_verified_existing_file(self):
        # 1.0.22 真机：服务端慢源磨完后手机早已放弃，重试时已校验文件必须秒就绪（不再重下）
        dest = self.tmp / "updates" / "JianJi-Setup-test.exe"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(BODY)

        def forbidden_dl(url, dest, maxb, expected_size=0):
            raise AssertionError("已校验文件存在时不应发起网络下载")

        with mock.patch.object(update_check, "fetch_verified_manifest",
                               return_value={"files": {"windows_setup": _entry(self.good_sha)}}), \
             mock.patch.object(update_download, "_download", side_effect=forbidden_dl):
            update_download.start("windows_setup", "1.0.16", sync=True)
        st = update_download.status()
        self.assertEqual(st["state"], "ready")
        self.assertEqual(st["received"], len(BODY))

    def test_stale_file_not_reused(self):
        # 已存在文件但哈希不符（如旧版本残留）→ 不得复用，走正常下载并覆盖
        dest = self.tmp / "updates" / "JianJi-Setup-test.exe"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"stale-old-version")

        def fake_dl(url, dest, maxb, expected_size=0):
            dest.write_bytes(BODY)
            return self.good_sha

        with mock.patch.object(update_check, "fetch_verified_manifest",
                               return_value={"files": {"windows_setup": _entry(self.good_sha)}}), \
             mock.patch.object(update_download, "_download", side_effect=fake_dl):
            update_download.start("windows_setup", "1.0.16", sync=True)
        st = update_download.status()
        self.assertEqual(st["state"], "ready")
        self.assertEqual(hashlib.sha256(Path(st["file"]).read_bytes()).hexdigest(), self.good_sha)

    def test_sha_mismatch_falls_to_next_source(self):
        # 源1 校验不符（下载器返回坏哈希）→ 源2 正确 → ready
        calls = {"n": 0}

        def fake_dl(url, dest, maxb, expected_size=0):
            calls["n"] += 1
            dest.write_bytes(BODY)
            return self.good_sha if calls["n"] == 2 else "0" * 64

        with mock.patch.object(update_check, "fetch_verified_manifest",
                               return_value={"files": {"windows_setup": _entry(self.good_sha)}}), \
             mock.patch.object(update_download, "_download", side_effect=fake_dl):
            update_download.start("windows_setup", "1.0.16", sync=True)
        st = update_download.status()
        self.assertEqual(st["state"], "ready")
        self.assertEqual(hashlib.sha256(Path(st["file"]).read_bytes()).hexdigest(), self.good_sha)

    def test_all_sources_fail_visible(self):
        with mock.patch.object(update_check, "fetch_verified_manifest",
                               return_value={"files": {"windows_setup": _entry(self.good_sha)}}), \
             mock.patch.object(update_download, "_download", side_effect=OSError("断网")):
            update_download.start("windows_setup", "1.0.16", sync=True)
        st = update_download.status()
        self.assertEqual(st["state"], "error")
        self.assertIn("mirror1", st["error"])
        self.assertIn("mirror2", st["error"])

    def test_bad_key_rejected(self):
        # _run 把一切异常吞进 error 状态（不向线程外抛）——坏 key 表现为 error + 明确信息
        with mock.patch.object(update_check, "fetch_verified_manifest",
                               return_value={"files": {}}):
            update_download._run("nope", "1.0.16")
        st = update_download.status()
        self.assertEqual(st["state"], "error")
        self.assertIn("nope", st["error"])

    # ---- Round57：清单大小交给取回逻辑（它据此探测与分段）；半截文件不留在盘上 ----
    def test_manifest_size_is_handed_to_the_fetcher(self):
        seen = {}

        def fake_dl(url, dest, maxb, expected_size=0):
            seen[url] = (maxb, expected_size)
            Path(dest).write_bytes(BODY)
            return self.good_sha

        with mock.patch.object(update_check, "fetch_verified_manifest",
                               return_value={"files": {"windows_setup": _entry(self.good_sha)}}), \
             mock.patch.object(update_download, "_download", side_effect=fake_dl):
            update_download.start("windows_setup", "1.0.16", sync=True)
        self.assertEqual(seen["https://mirror1.example/a"],
                         (len(BODY) + update_download.SIZE_SLACK, len(BODY)))

    def test_partial_file_removed_when_every_source_fails(self):
        dest = self.tmp / "updates" / "JianJi-Setup-test.exe"
        dest.parent.mkdir(parents=True, exist_ok=True)

        def half_done(url, dest, maxb, expected_size=0):
            Path(dest).write_bytes(b"x" * 4096)  # 每个源都下到一半出事
            raise OSError("连接被重置")

        with mock.patch.object(update_check, "fetch_verified_manifest",
                               return_value={"files": {"windows_setup": _entry(self.good_sha)}}), \
             mock.patch.object(update_download, "_download", side_effect=half_done):
            update_download.start("windows_setup", "1.0.16", sync=True)
        st = update_download.status()
        self.assertEqual(st["state"], "error")
        self.assertEqual(st["error"].count("连接被重置"), 2)
        self.assertFalse(dest.exists(), "所有源都失败后，半截文件不该留在 updates/ 里占盘")

    # ---- 真取回逻辑 + 假下载源，走完整状态机 ----
    def _segmented(self, truth, urls, sources):
        """truth = 清单描述的那份文件；按主机名把请求分给几个假下载源（当 urllib.request.urlopen 用）；
        钉住轮换起点，从 urls[0] 开始试。返回下载状态。"""
        def opener(req, timeout=None):
            return sources[req.full_url.split("/")[2]](req, timeout)

        manifest = {"files": {"android_apk": {
            "name": "Jianji-Android-test.apk", "sha256": hashlib.sha256(truth).hexdigest(),
            "size": len(truth), "urls": urls}}}
        # 轮换起点是进程级计数：下一次调用会先加 1 再取模，钉成「从 urls[0] 开始」
        update_download._run._src_rr = len(urls) - 1
        with mock.patch.object(update_check, "fetch_verified_manifest", return_value=manifest), \
             mock.patch.object(update_fetch, "SEGMENT_MIN_BYTES", 1 * 1024 * 1024), \
             mock.patch("urllib.request.urlopen", opener):
            update_download.start("android_apk", "1.0.16", sync=True)
        return update_download.status()

    APK = "updates/Jianji-Android-test.apk"

    def test_segmented_source_downloads_through_the_real_fetcher(self):
        body = random.Random(3).randbytes(3 * 1024 * 1024)
        good = FakeSource.concurrent(body)
        st = self._segmented(body, ["https://m1.example/a"], {"m1.example": good})
        self.assertEqual(st["state"], "ready", st.get("error"))
        self.assertEqual((self.tmp / self.APK).read_bytes(), body)
        self.assertEqual((st["received"], st["total"]), (len(body), len(body)))
        self.assertEqual(len(good.requests), 5, "探测一次 + 四段")
        self.assertEqual(good.max_active, 4, "四段同时在飞")

    def test_segmented_source_with_wrong_content_moves_to_next_source(self):
        body = random.Random(3).randbytes(3 * 1024 * 1024)
        bad = FakeSource(random.Random(9).randbytes(len(body)))  # 大小对得上，内容不对
        good = FakeSource(body)
        st = self._segmented(body, ["https://bad.example/a", "https://good.example/b"],
                             {"bad.example": bad, "good.example": good})
        self.assertEqual(st["state"], "ready", st.get("error"))
        self.assertEqual((self.tmp / self.APK).read_bytes(), body)
        # 第一个源探测放行、四段下完，落盘后 SHA-256 不符 → 文件删掉换下一个源从头下
        self.assertEqual((len(bad.requests), len(good.requests)), (5, 5))

    def test_size_mismatch_on_first_source_moves_to_next_source(self):
        body = random.Random(3).randbytes(3 * 1024 * 1024)
        stale = FakeSource(body + b"tail")  # 加速站缓存的是别的版本：多一个字节
        good = FakeSource(body)
        st = self._segmented(body, ["https://bad.example/a", "https://good.example/b"],
                             {"bad.example": stale, "good.example": good})
        self.assertEqual(st["state"], "ready", st.get("error"))
        self.assertEqual((self.tmp / self.APK).read_bytes(), body)
        self.assertEqual(len(stale.requests), 1, "大小不符：探测那一次就停，不往下下")
        self.assertEqual(len(good.requests), 5)


class TestEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        # 隔离其他用例遗留的下载状态（file 端点按全局状态响应）
        update_download._STATUS.update(state="idle", key="", received=0, total=0,
                                       source="", error="", file="", startedAt=0, finishedAt=0)

    def _login(self, name="upddl-user", role="user"):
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
        self.assertEqual(self.client.post("/api/update/download", json={"key": "android_apk"}).status_code, 401)
        self.assertEqual(self.client.get("/api/update/download/status").status_code, 401)
        self.assertEqual(self.client.post("/api/update/install", json={}).status_code, 401)

    def test_invalid_key_400(self):
        h = self._login(name="upddl-admin", role="admin")
        r = self.client.post("/api/update/download", json={"key": "evil"}, headers=h)
        self.assertEqual(r.status_code, 400)

    def test_member_cannot_trigger_download_or_install(self):
        """2026-11 安全专项自查 #6：让服务器代下载安装包 / 拉起安装程序仅限管理员。
        普通成员仍可读进度、取已就绪的包（各端升级要用），但发不起这两个动作。"""
        h = self._login()
        r = self.client.post("/api/update/download", json={"key": "android_apk"}, headers=h)
        self.assertEqual(r.status_code, 403, "普通成员不得让服务器代下载更新包")
        r = self.client.post("/api/update/install", json={}, headers=h)
        self.assertEqual(r.status_code, 403, "普通成员不得让服务器拉起安装程序")
        self.assertEqual(self.client.get("/api/update/download/status", headers=h).status_code, 200,
                         "读进度不受限（各端升级页依赖）")

    def test_status_shape(self):
        h = self._login()
        r = self.client.get("/api/update/download/status", headers=h)
        self.assertEqual(r.status_code, 200)
        for k in ("state", "key", "received", "total", "error", "file"):
            self.assertIn(k, r.json())
        # ok 信封：Web apiFetch 要求 data.ok 为真，缺失时 200 会被当失败（1.0.26 实测
        # 「下载触发失败：HTTP 200」）；Dart 只读 state，多出的键无害。
        self.assertIs(r.json().get("ok"), True)

    def test_file_404_when_not_ready(self):
        h = self._login()
        r = self.client.get("/api/update/download/file", headers=h)
        self.assertIn(r.status_code, (404,))  # idle/error 状态无包可拉

    def test_check_triggers_cleanup_on_fresh_result(self):
        # Round30 清单外清理：新鲜（force / 缓存为空）且 ok 的检查才触发；cached 结果
        # 可能落后于刚下载的新包（1h 缓存窗口），拿它清理会误删用户刚就绪的文件
        tmp = Path(tempfile.mkdtemp(prefix="jianji-updchk-"))
        update_download.init_updates_dir(str(tmp))
        stale = tmp / "updates" / "Jianji-Android-9.9.9.apk"
        stale.write_bytes(b"stale")
        good_sha = hashlib.sha256(BODY).hexdigest()
        manifest = {"version": "9.9.9", "notes": "", "published_at": "",
                    "files": {"windows_setup": _entry(good_sha)}}
        with mock.patch.object(update_check, "fetch_verified_manifest", return_value=manifest), \
             mock.patch.dict(update_check._cache, {"payload": None, "ts": 0.0, "ok": False}):
            r = self.client.get("/api/update/check?force=true", headers=self._login())
        self.assertEqual(r.status_code, 200)
        self.assertIs(r.json().get("ok"), True)
        self.assertFalse(stale.exists(), "新鲜验签清单检查后必须清掉清单外残留")
        # cached 结果不清理：手工把缓存回填成同一份新鲜 payload（patch.dict 退出时已把
        # 缓存还原，不回填第二次检查会重新外呼）→ 第二次检查命中缓存且 stale 原地不动
        import time as time_mod
        stale.write_bytes(b"stale-again")
        update_check._cache.update(ts=time_mod.time(), ok=True, payload=r.json())
        with mock.patch.object(update_check, "fetch_verified_manifest",
                               side_effect=AssertionError("cached 命中不应外呼")):
            r = self.client.get("/api/update/check", headers=self._login())
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json().get("cached"))
        self.assertTrue(stale.exists(), "cached 结果不得触发清理")


class TestCleanup(unittest.TestCase):
    """Round30 清单外清理（cleanup_stale）：updates/ 只留当前清单声明的产物。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jianji-updclean-"))
        update_download.init_updates_dir(str(self.tmp))
        self.good_sha = hashlib.sha256(BODY).hexdigest()
        self.updates = self.tmp / "updates"
        (self.updates / "JianJi-Setup-test.exe").write_bytes(BODY)          # 清单内
        (self.updates / "JianJi-fnOS-0.9.9-old.fpk").write_bytes(b"old")    # 清单外
        (self.updates / "Jianji-Android-old.apk").write_bytes(b"old2")      # 清单外
        (self.updates / "subdir").mkdir()                                   # 子目录不动

    def test_removes_stale_keeps_current(self):
        r = update_download.cleanup_stale({"windows_setup": _entry(self.good_sha)})
        self.assertTrue((self.updates / "JianJi-Setup-test.exe").exists(), "清单内文件必须保留")
        self.assertTrue((self.updates / "subdir").is_dir(), "子目录不动（只清文件）")
        self.assertFalse((self.updates / "JianJi-fnOS-0.9.9-old.fpk").exists())
        self.assertFalse((self.updates / "Jianji-Android-old.apk").exists())
        self.assertEqual(sorted(r["removed"]), ["JianJi-fnOS-0.9.9-old.fpk", "Jianji-Android-old.apk"])
        self.assertEqual(r["kept"], 1)

    def test_unreadable_dir_never_raises(self):
        """Round37 实机回归：升级窗口偶发 updates/ 目录属主漂移为 root，容器用户
        连 iterdir 都 PermissionError——清理是尽力而为，绝不能把检查端点拖成 500
        （实机事故：/api/update/check 因此 500，面板「检查失败」）。"""
        bad = Path(tempfile.mkdtemp(prefix="jianji-updclean-bad-"))
        update_download.init_updates_dir(str(bad))
        target = update_download.UPDATES_DIR / "updates"
        target.mkdir()
        (target / "JianJi-fnOS-1.0.33.fpk").write_bytes(b"x")
        real_iterdir = Path.iterdir

        def _deny(self):
            raise PermissionError(13, "Permission denied")

        Path.iterdir = _deny
        try:
            r = update_download.cleanup_stale({"windows_setup": _entry(self.good_sha)})
        finally:
            Path.iterdir = real_iterdir
        self.assertEqual(r["kept"], 1, "目录不可读时优雅跳过清理，不抛异常")
        update_download.init_updates_dir(str(self.tmp))

    def test_noop_on_bad_files_structure(self):
        # 清单结构异常（非 dict / 空 / 条目无 name）一律不动任何文件——清理只在
        # 确认过验签清单后进行，绝不凭空猜该删什么
        before = sorted(p.name for p in self.updates.iterdir())
        for bad in (None, {}, {"windows_setup": {}}, {"windows_setup": {"name": ""}}, "junk"):
            update_download.cleanup_stale(bad)
        self.assertEqual(sorted(p.name for p in self.updates.iterdir()), before)

    def test_download_start_cleans_stale(self):
        # 下载触发路径：_manifest_for 拿到新鲜验签清单后顺手清理
        def fake_dl(url, dest, maxb, expected_size=0):
            Path(dest).write_bytes(BODY)
            return self.good_sha

        update_download._STATUS.update(state="idle", key="", received=0, total=0,
                                       source="", error="", file="", startedAt=0, finishedAt=0)
        with mock.patch.object(update_check, "fetch_verified_manifest",
                               return_value={"files": {"windows_setup": _entry(self.good_sha)}}), \
             mock.patch.object(update_download, "_download", side_effect=fake_dl):
            st = update_download.start("windows_setup", "1.0.16", sync=True)
        self.assertEqual(st["state"], "ready")
        self.assertFalse((self.updates / "JianJi-fnOS-0.9.9-old.fpk").exists())
        self.assertTrue((self.updates / "JianJi-Setup-test.exe").exists())

    def test_wedged_downloading_unlocked_after_15min(self):
        # Round31：下载线程卡死后 state 永远停在 downloading（1.0.28 实机：1.4h 无进展
        # 也无 error，重试被幂等返回挡住只能重启后端）——超 15 分钟自动解锁放行重试
        update_download._STATUS.update(state="downloading", key="windows_setup",
                                       startedAt=int(time.time()) - 901)
        with mock.patch.object(update_check, "fetch_verified_manifest",
                               return_value={"files": {"windows_setup": _entry(self.good_sha)}}), \
             mock.patch.object(update_download, "_download",
                               side_effect=lambda u, d, m, expected_size=0: Path(d).write_bytes(BODY) or self.good_sha):
            st = update_download.start("windows_setup", "1.0.16", sync=True)
        self.assertEqual(st["state"], "ready")

    def test_wedged_within_15min_still_idempotent(self):
        # 15 分钟内的进行中任务仍幂等返回（不误杀慢速但存活的下载）
        update_download._STATUS.update(state="downloading", key="windows_setup",
                                       startedAt=int(time.time()) - 60)
        with mock.patch.object(update_check, "fetch_verified_manifest",
                               side_effect=AssertionError("15 分钟内不应重新触发")):
            st = update_download.start("windows_setup", "1.0.16", sync=True)
        self.assertEqual(st["state"], "downloading")


if __name__ == "__main__":
    unittest.main()
