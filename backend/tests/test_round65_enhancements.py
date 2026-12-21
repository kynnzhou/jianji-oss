# -*- coding: utf-8 -*-
"""Round65 竞品高性价比增强后端守卫（独立临时库，不干扰共享测试会话）：
1. MCP 附件只读工具（list_attachments / read_attachment：文本分片、图片拒绝、AI 排除与跨用户隔离、18 工具）
2. 管理员逐个开关 MCP 工具（统一 McpToolPolicyFilter：tools/list 隐藏 + tools/call 拦截 + 持久化）
3. AI 历史对话搜索与归档（?q= 标题+消息正文检索、?archived=0|1|-1、PATCH 重命名/归档与跨用户隔离）
"""
import atexit
import importlib.util
import json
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

from tests.asgi_client import AsgiClient
import mcp_tools
import mcp_http


class TestRound65Enhancements(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="jianji-r65-")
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

        spec = importlib.util.spec_from_file_location("_r65_host", BACKEND / "main.py")
        cls.host = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = cls.host
        cls.addClassCleanup(sys.modules.pop, spec.name)
        with patch.object(threading.Thread, "start"):
            spec.loader.exec_module(cls.host)
        atexit.unregister(cls.host._share_views_exit)
        cls.client = AsgiClient(cls.host.app)

        p_admin = secrets.token_hex(12)
        p_user = secrets.token_hex(12)
        r1 = cls.client.post("/api/auth/register", json={"name": "r65_admin", "pass": p_admin})
        assert r1.status_code == 200, r1.text
        cls.admin_id = r1.json()["user"]["id"]
        cls.admin_h = {"X-Auth-Token": cls.client.post("/api/auth/login", json={"name": "r65_admin", "pass": p_admin}).json()["token"]}
        inv = cls.client.post("/api/invitations", headers=cls.admin_h, json={"name": "r65_user"})
        assert inv.status_code == 200, inv.text
        r2 = cls.client.post("/api/auth/register", json={"name": "r65_user", "pass": p_user, "inviteToken": inv.json()["token"]})
        assert r2.status_code == 200, r2.text
        cls.user_h = {"X-Auth-Token": cls.client.post("/api/auth/login", json={"name": "r65_user", "pass": p_user}).json()["token"]}

    def _mcp_post(self, token: str, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        res = AsgiClient(self.host.app).post("/mcp", data=body, headers=headers, lifespan=True)
        return res.status_code, res.text

    def test_01_tool_names_and_skill_doc_sync(self):
        self.assertEqual(len(mcp_tools.TOOL_NAMES), 18)
        self.assertIn("list_attachments", mcp_tools.TOOL_NAMES)
        self.assertIn("read_attachment", mcp_tools.TOOL_NAMES)
        self.assertNotIn("list_attachments", mcp_tools.WRITE_TOOLS)
        self.assertNotIn("read_attachment", mcp_tools.WRITE_TOOLS)
        skill = (BACKEND.parent / "frontend" / "skills" / "jianji" / "SKILL.md").read_text(encoding="utf-8")
        for name in ("list_attachments", "read_attachment"):
            self.assertIn(name, skill)

    def test_02_open_attachments_read_ai_exclude_and_isolation(self):
        up = self.client.post("/api/attachments/demo.txt", data="第一行简记附件\n第二行测试内容".encode("utf-8"),
                              headers=self.admin_h)
        self.assertEqual(up.status_code, 200, up.text)
        txt_url = up.json()["url"]
        img = self.client.post("/api/attachments/pic.png", data=b"\x89PNG\r\n\x1a\n" + b"0" * 32,
                               headers=self.admin_h)
        self.assertEqual(img.status_code, 200, img.text)
        img_url = img.json()["url"]

        nb = self.client.post("/api/notes/sync", headers=self.admin_h,
                              json={"upsertNotebooks": [{"id": "nb_r65", "name": "附件单测本", "createdAt": 1}]})
        self.assertEqual(nb.status_code, 200, nb.text)
        nb_id = "nb_r65"

        content = f"参考文档：[demo]({txt_url}) 与 ![图]({img_url})"
        n_pub = self.client.post("/api/notes/sync", headers=self.admin_h,
                                 json={"upsertNotes": [{"id": "n_r65_pub", "notebookId": nb_id, "title": "公开附件笔记",
                                                        "content": content, "tags": [], "createdAt": 1, "updatedAt": 2}]})
        self.assertEqual(n_pub.status_code, 200, n_pub.text)
        pub_id = "n_r65_pub"

        n_priv = self.client.post("/api/notes/sync", headers=self.admin_h,
                                  json={"upsertNotes": [{"id": "n_r65_priv", "notebookId": nb_id, "title": "私密附件笔记",
                                                         "content": content, "tags": [], "aiExcluded": True,
                                                         "createdAt": 1, "updatedAt": 2}]})
        self.assertEqual(n_priv.status_code, 200, n_priv.text)
        priv_id = "n_r65_priv"

        pat = self.client.post("/api/tokens", headers=self.admin_h, json={"name": "r65-att"}).json()["token"]
        pat_h = {"X-Access-Token": pat}
        lst = self.client.get(f"/api/open/v1/notes/{pub_id}/attachments", headers=pat_h)
        self.assertEqual(lst.status_code, 200, lst.text)
        items = lst.json()["items"]
        self.assertEqual(len(items), 2)
        txt_item = next(x for x in items if x["filename"] == "demo.txt")
        img_item = next(x for x in items if x["filename"] == "pic.png")
        self.assertTrue(txt_item["readable"] and txt_item["isText"])
        self.assertTrue(img_item["isImage"] and not img_item["readable"])

        part1 = self.client.get(f"/api/open/v1/notes/{pub_id}/attachments/demo.txt/text?offset=0&max_chars=7",
                                headers=pat_h)
        self.assertEqual(part1.status_code, 200, part1.text)
        p1 = part1.json()
        self.assertEqual(p1["content"], "第一行简记附件")
        self.assertTrue(p1["truncated"])
        part2 = self.client.get(f"/api/open/v1/notes/{pub_id}/attachments/demo.txt/text?offset={p1['nextOffset']}&max_chars=50",
                                headers=pat_h)
        self.assertEqual(part2.status_code, 200, part2.text)
        self.assertFalse(part2.json()["truncated"])
        self.assertIn("第二行测试内容", part2.json()["content"])

        # 图片二进制应返回 400 明确提示
        r_img = self.client.get(f"/api/open/v1/notes/{pub_id}/attachments/pic.png/text", headers=pat_h)
        self.assertEqual(r_img.status_code, 400)
        self.assertIn("图片或二进制", r_img.json()["detail"])

        # 「不参与 AI」的笔记通过开放 API / MCP 应返回 404
        r_priv = self.client.get(f"/api/open/v1/notes/{priv_id}/attachments", headers=pat_h)
        self.assertEqual(r_priv.status_code, 404)

        # 普通用户不得读取管理员的附件
        pat_u = self.client.post("/api/tokens", headers=self.user_h, json={"name": "r65-att-u"}).json()["token"]
        r_other = self.client.get(f"/api/open/v1/notes/{pub_id}/attachments", headers={"X-Access-Token": pat_u})
        self.assertEqual(r_other.status_code, 404)

    def test_03_admin_mcp_tool_policy_single_source(self):
        self.assertEqual(self.client.get("/api/admin/mcp/tools", headers=self.user_h).status_code, 403)
        self.assertEqual(self.client.put("/api/admin/mcp/tools", headers=self.user_h, json={"disabled": []}).status_code, 403)

        g = self.client.get("/api/admin/mcp/tools", headers=self.admin_h)
        self.assertEqual(g.status_code, 200, g.text)
        self.assertEqual(len(g.json()["items"]), 18)

        bad = self.client.put("/api/admin/mcp/tools", headers=self.admin_h, json={"disabled": ["not_a_tool"]})
        self.assertEqual(bad.status_code, 400)

        tok = self.client.post("/api/tokens", headers=self.admin_h, json={"name": "r65-mcp"}).json()["token"]
        put = self.client.put("/api/admin/mcp/tools", headers=self.admin_h, json={"disabled": ["delete_note"]})
        self.assertEqual(put.status_code, 200, put.text)
        try:
            self.assertIn("delete_note", self.host.CFG["mcp_disabled_tools"])
            self.assertIsNotNone(mcp_http.mcp_tool_block_reason(
                "delete_note", {"role": "admin"},
                write_tools=mcp_tools.WRITE_TOOLS,
                is_readonly=lambda _u: False,
                disabled_tools=lambda: set(self.host.CFG["mcp_disabled_tools"]),
            ))
            self.assertIsNone(mcp_http.mcp_tool_block_reason(
                "search_notes", {"role": "admin"},
                write_tools=mcp_tools.WRITE_TOOLS,
                is_readonly=lambda _u: False,
                disabled_tools=lambda: set(self.host.CFG["mcp_disabled_tools"]),
            ))
            # 真实 /mcp JSON-RPC：tools/list 不含 delete_note，tools/call 调 delete_note 被拦截
            code, text = self._mcp_post(tok, {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
            self.assertEqual(code, 200, text)
            listed_names = {t["name"] for t in json.loads(text)["result"]["tools"]}
            self.assertEqual(len(listed_names), 17)
            self.assertNotIn("delete_note", listed_names)
            self.assertIn("list_attachments", listed_names)
            self.assertIn("read_attachment", listed_names)

            code2, text2 = self._mcp_post(tok, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                                "params": {"name": "delete_note", "arguments": {"note_id": "x"}}})
            self.assertEqual(code2, 200, text2)
            res2 = json.loads(text2)["result"]
            self.assertTrue(res2.get("isError"))
            self.assertIn("停用", json.dumps(res2, ensure_ascii=False))
        finally:
            self.client.put("/api/admin/mcp/tools", headers=self.admin_h, json={"disabled": []})
        self.assertEqual(self.host.CFG["mcp_disabled_tools"], [])

    def test_04_ai_conversation_search_and_archive(self):
        c1, c2 = "conv65_" + secrets.token_hex(4), "conv65_" + secrets.token_hex(4)
        conn = self.host.get_db()
        try:
            now = self.host.now_ms()
            conn.execute("INSERT INTO conversations (id, user_id, title, created_at, updated_at, archived) VALUES (?,?,?,?,?,0)",
                         (c1, self.admin_id, "季度复盘计划", now, now + 10))
            conn.execute("INSERT INTO messages (conversation_id, user_id, role, content, created_at) VALUES (?,?,?,?,?)",
                         (c1, self.admin_id, "user", "包含特殊词菠萝蜜的正文", now + 10))
            conn.execute("INSERT INTO conversations (id, user_id, title, created_at, updated_at, archived) VALUES (?,?,?,?,?,0)",
                         (c2, self.admin_id, "归档目标会话", now, now + 20))
            conn.commit()
        finally:
            conn.close()

        try:
            r_title = self.client.get("/api/ai/conversations", params={"q": "季度复盘"}, headers=self.admin_h)
            self.assertEqual(r_title.status_code, 200)
            self.assertTrue(any(x["id"] == c1 for x in r_title.json()["items"]))

            r_msg = self.client.get("/api/ai/conversations", params={"q": "菠萝蜜"}, headers=self.admin_h)
            self.assertEqual(r_msg.status_code, 200)
            self.assertTrue(any(x["id"] == c1 for x in r_msg.json()["items"]))

            # 跨用户隔离：普通用户不可改名或归档管理员的会话
            r_404 = self.client.request("PATCH", f"/api/ai/conversations/{c2}", headers=self.user_h, json={"archived": True})
            self.assertEqual(r_404.status_code, 404)

            p = self.client.request("PATCH", f"/api/ai/conversations/{c2}", headers=self.admin_h,
                                    json={"title": "已归档旧会话", "archived": True})
            self.assertEqual(p.status_code, 200, p.text)
            self.assertEqual(p.json()["title"], "已归档旧会话")
            self.assertTrue(p.json()["archived"])

            active = {x["id"] for x in self.client.get("/api/ai/conversations?archived=0&limit=100", headers=self.admin_h).json()["items"]}
            archived = {x["id"] for x in self.client.get("/api/ai/conversations?archived=1&limit=100", headers=self.admin_h).json()["items"]}
            all_c = {x["id"] for x in self.client.get("/api/ai/conversations?archived=-1&limit=100", headers=self.admin_h).json()["items"]}
            self.assertNotIn(c2, active)
            self.assertIn(c2, archived)
            self.assertIn(c1, active)
            self.assertTrue({c1, c2}.issubset(all_c))
        finally:
            self.client.delete(f"/api/ai/conversations/{c1}", headers=self.admin_h)
            self.client.delete(f"/api/ai/conversations/{c2}", headers=self.admin_h)
