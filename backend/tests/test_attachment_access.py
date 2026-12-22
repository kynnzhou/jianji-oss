# -*- coding: utf-8 -*-
"""附件访问控制守卫（2026-12-22 飞牛商店审核整改；独立临时库，不干扰共享测试会话）：
1. 纯判断（backend/attachment_access.py）：归属判定、分享页地址改写、带密码分享的短效签名；
2. 接口：私有附件须登录且归本人；分享页附件只能经分享专用地址取，撤销 / 过期 / 属主停用 /
   笔记删除随之失效；只有被分享笔记当前正文引用、归分享属主的附件能取；不计浏览量；
3. 收口守卫（规则 12）：从附件目录发文件的出口只有两个且各自过了访问判断；路径正则只有一份；
   「一条分享是否对外可见」只有一份判断。
运行：backend\\.venv\\Scripts\\python -m unittest tests.test_attachment_access -v
"""
import ast
import atexit
import importlib.util
import os
import secrets
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import attachment_access as aa
from tests.asgi_client import AsgiClient

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
HEX32 = "0123456789abcdef0123456789abcdef"


# ==================== 1. 纯判断 ====================
class TestAttachmentAccessPure(unittest.TestCase):
    def test_01_path_whitelist(self):
        self.assertTrue(aa.valid_attach_path("202612", HEX32 + ".png"))
        self.assertTrue(aa.valid_attach_path("202612", HEX32 + ".tar"), "只认第一个点之后的扩展名")
        for month, fname in (("20261", HEX32 + ".png"), ("202612", HEX32[:-1] + ".png"),
                             ("202612", HEX32.upper() + ".png"), ("202612", HEX32),
                             ("202612", "../" + HEX32 + ".png"), ("202612", HEX32 + ".PNG"),
                             ("../202612", HEX32 + ".png"), ("202612", "z" * 32 + ".png"),
                             ("202612", HEX32 + ".tar.gz")):
            self.assertFalse(aa.valid_attach_path(month, fname), (month, fname))

    def test_02_private_ownership(self):
        self.assertTrue(aa.private_allowed("u1", "u1", False), "有归属且是本人：放行")
        self.assertFalse(aa.private_allowed("u1", "u2", True), "别人的附件：即使自己笔记里贴过地址也不行")
        self.assertFalse(aa.private_allowed("u1", "u2", False))
        self.assertTrue(aa.private_allowed(None, "u2", True), "没有归属记录的存量文件：本人笔记引用过即可")
        self.assertFalse(aa.private_allowed(None, "u2", False), "没有归属记录且本人没引用：不放行")

    def test_03_shared_ownership(self):
        self.assertTrue(aa.shared_allowed("u1", "u1", True), "被分享笔记引用了本人的附件")
        self.assertFalse(aa.shared_allowed("u1", "u1", False), "笔记正文已经不引用了（改掉的旧图）")
        self.assertFalse(aa.shared_allowed("u1", "u2", True), "笔记里贴的是别人的附件地址：不带出")
        self.assertTrue(aa.shared_allowed(None, "u1", True), "没有归属记录的存量文件：只看引用")
        self.assertFalse(aa.shared_allowed(None, "u1", False))

    def test_04_sign_expiry_bucket(self):
        self.assertEqual(aa.sign_expiry(0), 3600)
        self.assertEqual(aa.sign_expiry(3599), 3600, "同一小时内到期时间不变 → 地址不变 → 缓存能命中")
        self.assertEqual(aa.sign_expiry(3600), 7200)

    def test_05_signature_roundtrip_and_rejections(self):
        sign = aa.make_share_signer("key1", "tok1", now=10)
        proof = sign("202612/" + HEX32 + ".png")
        self.assertRegex(proof, r"^3600\.[0-9a-f]{64}$")
        self.assertTrue(aa.verify_share_sig("key1", "tok1", "202612/" + HEX32 + ".png", proof, now=3599))
        self.assertTrue(aa.verify_share_sig("key1", "tok1", "202612/" + HEX32 + ".png", proof, now=3600),
                        "到期那一秒仍有效")
        self.assertFalse(aa.verify_share_sig("key1", "tok1", "202612/" + HEX32 + ".png", proof, now=3601),
                         "过期即失效")
        self.assertFalse(aa.verify_share_sig("key2", "tok1", "202612/" + HEX32 + ".png", proof, now=10),
                         "密钥变了（属主换了密码）即失效")
        self.assertFalse(aa.verify_share_sig("key1", "tok2", "202612/" + HEX32 + ".png", proof, now=10),
                         "签名绑分享")
        self.assertFalse(aa.verify_share_sig("key1", "tok1", "202612/" + HEX32 + ".txt", proof, now=10),
                         "签名绑附件：拿图片的签名去换别的文件不行")
        for bad in ("", "3600", "3600.", "abc.def", "3600." + "0" * 64, proof[:-1] + ("0" if proof[-1] != "0" else "1")):
            self.assertFalse(aa.verify_share_sig("key1", "tok1", "202612/" + HEX32 + ".png", bad, now=10), bad)

    def test_06_same_address_within_the_hour(self):
        rel = "202612/" + HEX32 + ".png"
        self.assertEqual(aa.make_share_signer("k", "t", now=100)(rel), aa.make_share_signer("k", "t", now=3500)(rel))
        self.assertNotEqual(aa.make_share_signer("k", "t", now=100)(rel), aa.make_share_signer("k", "t", now=3700)(rel))

    def test_07_rewrite_shared_content(self):
        img = "/attachments/202612/" + HEX32 + ".png"
        doc = "/attachments/202612/" + ("a" * 32) + ".pdf"
        src = "前文 ![图](%s) 中间 [文稿](%s) 外链 ![x](https://e.com/a.png) 原样 %s?t=1" % (img, doc, img)
        out = aa.rewrite_shared_content(src, "tok1")
        base = "/api/public/notes/tok1/attachments/"
        self.assertEqual(out, "前文 ![图](%s202612/%s.png) 中间 [文稿](%s202612/%s.pdf)"
                         " 外链 ![x](https://e.com/a.png) 原样 %s202612/%s.png?t=1"
                         % (base, HEX32, base, "a" * 32, base, HEX32))
        self.assertNotIn("](/attachments/", out, "不能再给匿名访客发私有附件地址")
        sign = aa.make_share_signer("key1", "tok1", now=0)
        signed = aa.rewrite_shared_content("![图](%s)" % img, "tok1", sign)
        self.assertEqual(signed, "![图](%s202612/%s.png?p=3600.%s)"
                         % (base, HEX32, aa._sig("key1", "tok1", "202612/" + HEX32 + ".png", 3600)))
        self.assertEqual(aa.rewrite_shared_content("", "t"), "")
        self.assertEqual(aa.rewrite_shared_content(None, "t"), "")
        self.assertEqual(aa.rewrite_shared_content("/attachments/202612/short.png", "t"),
                         "/attachments/202612/short.png", "不符合附件路径格式的地址不动")

    def test_08_url_shape(self):
        self.assertEqual(aa.share_attachment_url("tok1", "202612/" + HEX32 + ".png"),
                         "/api/public/notes/tok1/attachments/202612/" + HEX32 + ".png")
        self.assertEqual(aa.share_attachment_url("tok1", "202612/" + HEX32 + ".png", "1.abc"),
                         "/api/public/notes/tok1/attachments/202612/" + HEX32 + ".png?p=1.abc")

    def test_09_referenced_in(self):
        self.assertTrue(aa.referenced_in("![x](/attachments/202612/%s.png)" % HEX32, "202612/" + HEX32 + ".png"))
        self.assertFalse(aa.referenced_in("![x](/attachments/202612/%s.png)" % HEX32, "202612/" + HEX32 + ".txt"))
        self.assertFalse(aa.referenced_in(None, "202612/" + HEX32 + ".png"))


# ==================== 3. 收口守卫（读源码，不运行） ====================
def _enclosing_functions(tree, predicate):
    """返回所有「函数体内存在满足 predicate 的节点」的函数名集合。"""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(predicate(sub) for sub in ast.walk(node)):
                found.add(node.name)
    return found


def _called(node):
    names = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            f = sub.func
            names.add(f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else "?")
    return names


class TestAttachmentSourceGuards(unittest.TestCase):
    """规则 12：第 7 个调用点被人新写出来时必须走错（测试红），而不是悄悄绕过访问判断。"""

    @classmethod
    def setUpClass(cls):
        cls.text = (BACKEND / "main.py").read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.text)
        cls.funcs = {n.name: n for n in ast.walk(cls.tree) if isinstance(n, ast.FunctionDef)}

    def _get_routes(self, prefix):
        routes = {}
        for name, node in self.funcs.items():
            for dec in node.decorator_list:
                if (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                        and dec.func.attr == "get" and dec.args
                        and isinstance(dec.args[0], ast.Constant)):
                    if str(dec.args[0].value).startswith(prefix):
                        routes[name] = dec.args[0].value
        return routes

    def test_01_every_attachments_get_route_requires_login(self):
        routes = self._get_routes("/attachments/")
        self.assertIn("get_attachment", routes)
        for name in routes:
            self.assertIn("Depends(get_current_user)", ast.unparse(self.funcs[name].args),
                          "%s 必须 Depends(get_current_user)" % name)

    def test_02_only_two_exits_serve_attachment_files(self):
        senders = _enclosing_functions(self.tree, lambda n: isinstance(n, ast.Call)
                                       and isinstance(n.func, ast.Name) and n.func.id == "_send_attachment")
        self.assertEqual(senders, {"get_attachment", "public_note_attachment"})
        openers = _enclosing_functions(self.tree, lambda n: isinstance(n, ast.Call)
                                       and isinstance(n.func, ast.Name) and n.func.id == "_attachment_file")
        self.assertEqual(openers, {"get_attachment", "public_note_attachment"})
        with_mime = _enclosing_functions(
            self.tree, lambda n: isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
            and n.func.id == "FileResponse" and any(isinstance(s, ast.Name) and s.id == "ATTACH_MIME"
                                                    for s in ast.walk(n)))
        self.assertEqual(with_mime, {"_send_attachment"}, "带附件 MIME 表的 FileResponse 只能出自 _send_attachment")
        self.assertRegex(ast.unparse(self.funcs["_send_attachment"]),
                         r"['\"]Cache-Control['\"]:\s*['\"]private,", "要登录才取得的响应不能标 public")

    def test_03_each_exit_passes_its_own_access_check(self):
        private = _called(self.funcs["get_attachment"])
        self.assertIn("private_allowed", private)
        self.assertNotIn("shared_allowed", private)
        shared = _called(self.funcs["public_note_attachment"])
        for required in ("_visible_share_row", "shared_allowed", "verify_share_sig", "valid_attach_path"):
            self.assertIn(required, shared)
        self.assertNotIn("get_current_user", shared, "分享页附件是匿名访客取的，不该要求登录")
        note = _called(self.funcs["public_note"])
        self.assertIn("_visible_share_row", note, "分享页正文与附件必须共用同一份可见性判断")
        self.assertIn("rewrite_shared_content", note)
        visible = _enclosing_functions(self.tree, lambda n: isinstance(n, ast.Constant)
                                       and isinstance(n.value, str) and "FROM shares s" in n.value)
        self.assertEqual(visible, {"_visible_share_row"}, "「分享是否对外可见」的 SQL 只能有一份")

    def test_04_path_regex_defined_once(self):
        self.assertNotIn("[0-9a-f]{32}\\.[a-z0-9]+", self.text, "附件路径正则只能在 attachment_access 定义")
        self.assertIn("_OPEN_ATTACH_REF_RE = attachment_access.ATTACH_REF_RE", self.text)
        self.assertEqual(aa.ATTACH_PATH_RE.pattern.count("[0-9a-f]{32}"), 1)


# ==================== 2. 接口 ====================
class TestAttachmentAccessApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="jianji-attacc-")
        cls.base = Path(cls._tmp.name)
        env = dict(
            JIANJI_RUNTIME_DIR=str(cls.base),
            JIANJI_DATA_DIR=str(cls.base / "data"),
            NOTES_APP_DB=str(cls.base / "data.db"),
            JIANJI_CONFIG_PATH=str(cls.base / "config.yaml"),
            JIANJI_IMPORT_TMP_DIR=str(cls.base / "import"),
        )
        cls._env_patcher = patch.dict(os.environ, env)
        cls._env_patcher.start()
        cls.addClassCleanup(cls._env_patcher.stop)
        cls.addClassCleanup(cls._tmp.cleanup)

        spec = importlib.util.spec_from_file_location("_aa_host", BACKEND / "main.py")
        cls.host = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls.host
        cls.addClassCleanup(sys.modules.pop, spec.name)
        with patch.object(threading.Thread, "start"):
            spec.loader.exec_module(cls.host)
        atexit.unregister(cls.host._share_views_exit)
        cls.client = AsgiClient(cls.host.app)

        p_admin, p_owner, p_other = (secrets.token_hex(12) for _ in range(3))
        r = cls.client.post("/api/auth/register", json={"name": "aa_admin", "pass": p_admin})
        assert r.status_code == 200, r.text
        cls.admin_h = cls._login("aa_admin", p_admin)
        for name in ("aa_owner", "aa_other"):
            inv = cls.client.post("/api/invitations", headers=cls.admin_h, json={"name": name})
            assert inv.status_code == 200, inv.text
        r = cls.client.post("/api/auth/register", json={"name": "aa_owner", "pass": p_owner,
                                                        "inviteToken": inv.json()["token"]})
        assert r.status_code == 200, r.text
        cls.owner_id = r.json()["user"]["id"]
        r2 = cls.client.post("/api/invitations", headers=cls.admin_h, json={"name": "aa_other"})
        assert r2.status_code == 200, r2.text
        r = cls.client.post("/api/auth/register", json={"name": "aa_other", "pass": p_other,
                                                        "inviteToken": r2.json()["token"]})
        assert r.status_code == 200, r.text
        cls.owner_h = cls._login("aa_owner", p_owner)
        cls.other_h = cls._login("aa_other", p_other)
        cls.PW_OWNER = p_owner

    @classmethod
    def _login(cls, name, pw):
        return {"X-Auth-Token": cls.client.post("/api/auth/login",
                                                json={"name": name, "pass": pw}).json()["token"]}

    def _upload(self, headers, name, data):
        r = self.client.post("/api/attachments/" + name, data=data, headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["url"]

    @staticmethod
    def _rel(url):
        return url[len("/attachments/"):]

    def _note(self, headers, nid, content, book="nb_aa"):
        r = self.client.post("/api/notes/sync", headers=headers, json={
            "upsertNotebooks": [{"id": book, "name": "附件归属册", "createdAt": 1}],
            "upsertNotes": [{"id": nid, "notebookId": book, "title": nid, "content": content,
                             "tags": [], "createdAt": 1, "updatedAt": 2}]})
        self.assertEqual(r.status_code, 200, r.text)

    def _share(self, nid, **kw):
        r = self.client.post("/api/notes/" + nid + "/share", headers=self.owner_h, json=kw)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["token"]

    @staticmethod
    def _share_url(token, rel, proof=None):
        return aa.share_attachment_url(token, rel, proof or "")

    def test_01_private_requires_login_and_owner(self):
        url = self._upload(self.owner_h, "私有图.png", PNG)
        self.assertEqual(self.client.get(url).status_code, 401, "匿名：未登录")
        self.assertEqual(self.client.get(url, headers={"X-Auth-Token": "not-a-session"}).status_code, 401)
        got = self.client.get(url, headers=self.owner_h)
        self.assertEqual(got.status_code, 200)
        self.assertEqual(got.content, PNG)
        self.assertEqual(got.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(got.headers.get("content-type"), "image/png")
        self.assertEqual(got.headers.get("cache-control"), "private, max-age=31536000, immutable")
        self.assertEqual(self.client.get(url, headers=self.other_h).status_code, 404, "别的成员：知道地址也拿不到")
        self.assertEqual(self.client.get(url, headers=self.admin_h).status_code, 404, "管理员也不例外")

    def test_02_path_shapes_rejected_when_logged_in(self):
        self.assertEqual(self.client.get("/attachments/999999/" + HEX32 + ".png",
                                         headers=self.owner_h).status_code, 404, "格式合法但不存在")
        self.assertEqual(self.client.get("/attachments/9999/" + HEX32 + ".png", headers=self.owner_h).status_code, 404)
        self.assertEqual(self.client.get("/attachments/../../etc/passwd", headers=self.owner_h).status_code, 404)
        self.assertEqual(self.client.get("/attachments/202612/..%2F..%2Fetc%2Fpasswd",
                                         headers=self.owner_h).status_code, 404)

    def test_03_non_image_downloads_with_original_name(self):
        url = self._upload(self.owner_h, "会议纪要.txt", "第一行\n第二行\n".encode("utf-8"))
        self.assertEqual(self.client.get(url).status_code, 401)
        got = self.client.get(url, headers=self.owner_h)
        self.assertEqual(got.status_code, 200)
        self.assertIn("attachment;", got.headers.get("content-disposition"), "")
        self.assertIn("filename*=UTF-8''", got.headers.get("content-disposition"), "")

    def test_04_legacy_file_without_row_needs_own_reference(self):
        legacy = self.host.ATTACH_DIR / "202601" / (("e" * 32) + ".png")
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_bytes(PNG)
        rel = "202601/" + ("e" * 32) + ".png"
        url = "/attachments/" + rel
        self.assertEqual(self.client.get(url, headers=self.owner_h).status_code, 404, "没人引用：谁也拿不到")
        self.assertEqual(self.client.get(url, headers=self.other_h).status_code, 404)
        self._note(self.owner_h, "aa_legacy", "旧图 ![旧](%s)" % url)
        self.assertEqual(self.client.get(url, headers=self.owner_h).status_code, 200, "本人笔记引用过：放行")
        self.assertEqual(self.client.get(url, headers=self.other_h).status_code, 404)
        token = self._share("aa_legacy")
        self.assertEqual(self.client.get(self._share_url(token, rel)).status_code, 200)
        legacy.unlink()

    def test_05_share_rewrites_addresses_and_serves_referenced_files(self):
        img = self._upload(self.owner_h, "配图.png", PNG)
        doc = self._upload(self.owner_h, "说明.txt", b"attachment body")
        self._note(self.owner_h, "aa_pub", "图 ![图](%s) 文 [文](%s)" % (img, doc))
        token = self._share("aa_pub")
        page = self.client.get("/api/public/notes/" + token)
        self.assertEqual(page.status_code, 200, page.text)
        content = page.json()["content"]
        self.assertNotIn("](/attachments/", content, "分享页不能拿到私有附件地址")
        img_url, doc_url = self._share_url(token, self._rel(img)), self._share_url(token, self._rel(doc))
        self.assertEqual(content, "图 ![图](%s) 文 [文](%s)" % (img_url, doc_url))
        got = self.client.get(img_url)
        self.assertEqual(got.status_code, 200)
        self.assertEqual(got.content, PNG)
        self.assertEqual(got.headers.get("x-content-type-options"), "nosniff")
        self.assertIn("noindex", got.headers.get("x-robots-tag") or "", "分享页附件不进搜索引擎")
        doc_got = self.client.get(doc_url)
        self.assertEqual(doc_got.status_code, 200)
        self.assertIn("attachment;", doc_got.headers.get("content-disposition"), "")
        self.assertEqual(self.client.get("/attachments/" + self._rel(img)).status_code, 401,
                         "私有地址本身仍然要登录")

    def test_06_share_only_exposes_what_the_note_references(self):
        used = self._upload(self.owner_h, "用到.png", PNG)
        unused = self._upload(self.owner_h, "没用.png", PNG)
        self._note(self.owner_h, "aa_ref", "![用](%s)" % used)
        token = self._share("aa_ref")
        self.assertEqual(self.client.get(self._share_url(token, self._rel(used))).status_code, 200)
        self.assertEqual(self.client.get(self._share_url(token, self._rel(unused))).status_code, 404,
                         "同属主但没被这篇笔记引用的附件：不外带")
        # 笔记改掉之后，旧地址随即失效
        self._note(self.owner_h, "aa_ref", "改掉了")
        self.assertEqual(self.client.get(self._share_url(token, self._rel(used))).status_code, 404)

    def test_07_share_cannot_expose_someone_elses_attachment(self):
        foreign = self._upload(self.owner_h, "别人的.png", PNG)
        self._note(self.other_h, "aa_paste", "转贴 ![图](%s)" % foreign, book="nb_aa_other")
        r = self.client.post("/api/notes/aa_paste/share", headers=self.other_h, json={})
        self.assertEqual(r.status_code, 200, r.text)
        token = r.json()["token"]
        self.assertEqual(self.client.get(self._share_url(token, self._rel(foreign))).status_code, 404,
                         "笔记里贴了别人的附件地址：分享不带出")

    def test_08_share_revoked_expired_deleted_disabled(self):
        img = self._upload(self.owner_h, "命途多舛.png", PNG)
        rel = self._rel(img)
        self._note(self.owner_h, "aa_revoke", "![图](%s)" % img)
        token = self._share("aa_revoke")
        url = self._share_url(token, rel)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.delete("/api/notes/aa_revoke/share", headers=self.owner_h)
        self.assertEqual(self.client.get(url).status_code, 404, "撤销分享")
        self.assertEqual(self.client.get("/api/public/notes/" + token).status_code, 404)

        self._note(self.owner_h, "aa_expire", "![图](%s)" % img)
        token = self._share("aa_expire", expiresInDays=1)
        url = self._share_url(token, rel)
        conn = self.host.get_db()
        try:
            conn.execute("UPDATE shares SET expires_at = ? WHERE token = ?", (self.host.now_ms() - 1, token))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self.client.get(url).status_code, 410, "过期分享的附件：与正文一样 410")

        self._note(self.owner_h, "aa_delete", "![图](%s)" % img)
        token = self._share("aa_delete")
        url = self._share_url(token, rel)
        self.client.post("/api/notes/sync", headers=self.owner_h, json={"deleteNoteIds": ["aa_delete"]})
        self.assertEqual(self.client.get(url).status_code, 404, "笔记进了回收站")

        self._note(self.owner_h, "aa_disable", "![图](%s)" % img)
        token = self._share("aa_disable")
        url = self._share_url(token, rel)
        self.assertEqual(self.client.put("/api/users/%s/status" % self.owner_id, headers=self.admin_h,
                                         json={"status": "disabled"}).status_code, 200)
        try:
            self.assertEqual(self.client.get(url).status_code, 404, "属主被停用：附件随分享一起下线")
            self.assertEqual(self.client.get("/api/public/notes/" + token).status_code, 404)
        finally:
            self.client.put("/api/users/%s/status" % self.owner_id, headers=self.admin_h,
                            json={"status": "active"})
        # 停用会杀掉属主的登录会话：重新登录，后面的用例还要用
        TestAttachmentAccessApi.owner_h = self._login("aa_owner", self.PW_OWNER)
        self.assertEqual(self.client.get(url, headers=self.owner_h).status_code, 200, "本人重新登录后照常")
        self.assertEqual(self.client.get(url).status_code, 200, "重新启用即恢复")

    def test_09_password_share_signs_image_addresses(self):
        img = self._upload(self.owner_h, "加密图.png", PNG)
        rel = self._rel(img)
        self._note(self.owner_h, "aa_pass", "![图](%s)" % img)
        token = self._share("aa_pass", password="secret123")
        bare = self.client.get("/api/public/notes/" + token)
        self.assertEqual(bare.status_code, 401)
        self.assertTrue(bare.json()["needPassword"])
        self.assertEqual(self.client.get(self._share_url(token, rel)).status_code, 401, "没带签名：拿不到图")
        self.assertTrue(self.client.get(self._share_url(token, rel)).json()["needPassword"])
        page = self.client.get("/api/public/notes/" + token, headers={"X-Share-Pass": "secret123"})
        self.assertEqual(page.status_code, 200, page.text)
        content = page.json()["content"]
        self.assertRegex(content, r"^!\[图\]\(/api/public/notes/%s/attachments/%s\?p=\d+\.[0-9a-f]{64}\)$" % (token, rel))
        signed = content[len("![图]("):-1]
        proof = signed.split("?p=", 1)[1]
        got = self.client.get(signed)
        self.assertEqual(got.status_code, 200, "密码验过拿到的签名地址能取图")
        self.assertEqual(got.content, PNG)
        tampered = signed[:-1] + ("0" if signed[-1] != "0" else "1")
        self.assertEqual(self.client.get(tampered).status_code, 401, "签名被改：拒绝")
        # 属主换密码 → 密钥（密码摘要）变了 → 旧地址立即失效
        self._share("aa_pass", password="secret456")
        self.assertEqual(self.client.get(signed).status_code, 401, "换密码后旧地址失效")
        page2 = self.client.get("/api/public/notes/" + token, headers={"X-Share-Pass": "secret456"})
        self.assertEqual(page2.status_code, 200, page2.text)
        signed2 = page2.json()["content"][len("![图]("):-1]
        self.assertNotEqual(signed2, signed)
        self.assertEqual(self.client.get(signed2).status_code, 200)
        # 清掉密码 → 回到不带签名的地址
        self._share("aa_pass", password="")
        page3 = self.client.get("/api/public/notes/" + token)
        self.assertEqual(page3.status_code, 200, page3.text)
        self.assertEqual(page3.json()["content"], "![图](%s)" % self._share_url(token, rel))
        self.assertEqual(self.client.get(self._share_url(token, rel)).status_code, 200)

    def test_10_attachment_fetch_does_not_count_views(self):
        img = self._upload(self.owner_h, "不计数.png", PNG)
        self._note(self.owner_h, "aa_views", "![图](%s)" % img)
        token = self._share("aa_views")
        self.client.get("/api/public/notes/" + token)
        views_api = "/api/notes/aa_views/share"
        before = self.client.get(views_api, headers=self.owner_h).json()["views"]
        for _ in range(3):
            self.assertEqual(self.client.get(self._share_url(token, self._rel(img))).status_code, 200)
        after = self.client.get(views_api, headers=self.owner_h).json()["views"]
        self.assertEqual(after, before, "取附件不计浏览量")


if __name__ == "__main__":
    unittest.main()
