# -*- coding: utf-8 -*-
"""简记 MCP 本地接入入口（stdio 子进程，2026-09-11 起）——对标 memos 的 MCP 工具集。

基于官方 `mcp` 包实现 stdio 传输，把简记的笔记读写能力暴露给 Claude Desktop / 其它支持
MCP 的 AI 客户端。工具实现在 backend/mcp_tools.py，与远程接入（主服务内置 /mcp，
见 mcp_http.py）共用同一份；本文件只负责「从环境变量拿到简记地址和令牌、起 stdio 服务」。

用法：
  1. 在简记「用户管理 → 开放 API 令牌」创建一个个人令牌（jk8_…）；
  2. 配置 MCP 客户端（示例，Claude Desktop claude_desktop_config.json）：
     {
       "mcpServers": {
         "jianji": {
           "command": "D:/project/notes-app/backend/.venv/Scripts/python.exe",
           "args": ["D:/project/notes-app/backend/mcp_server.py"],
           "env": {
             "JIANJI_API": "http://127.0.0.1:8008",
             "JIANJI_TOKEN": "jk8_…"
           }
         }
       }
     }
  3. 可用工具共 16 个（清单见 mcp_tools.TOOL_NAMES）：search_notes / list_notes /
     notes_by_notebook / list_notebooks / list_tags / get_note / get_note_outline /
     list_note_versions / create_note / update_note / replace_in_note / tag_note /
     append_to_note / delete_note / restore_note / revert_note。
     只改一段、末尾追加、回到上一版三个工具需要简记 1.0.40 及以上的服务端；
     令牌若是「只读」权限，写工具会被简记服务端拒绝（403）。

简记新版另提供远程接入：MCP 客户端直接连 http(s)://<简记地址>/mcp，令牌放在
Authorization: Bearer，不需要在用户机器上起子进程——设置页「开发者工具 → MCP」可复制配置。
两种接入都带 MCP 技能扩展（mcp_skills.py）：客户端连上即可用 skills/list、skills/get 发现
上面的技能说明（skill://jianji/SKILL.md），不必手动安装；Claude Code 2.1.331 起会自动读取。

令牌即用户身份：MCP 只能读写该用户自己的笔记，与服务端个人令牌权限完全一致。
"""
import os

from mcp.server.mcpserver import MCPServer

import mcp_tools

API = os.environ.get("JIANJI_API", "http://127.0.0.1:8008").rstrip("/")
TOKEN = os.environ.get("JIANJI_TOKEN", "")


def api_of(ctx) -> mcp_tools.OpenApi:
    """本地接入不走 Context：每次调用都用环境变量里的地址与令牌建 HTTP 通道（测试可改写模块属性）。"""
    return mcp_tools.HttpApi(API, TOKEN)


# mcp 2.x：FastMCP 已更名 MCPServer（stdio 传输，server.run() 即启动）
# 技能说明（资源 skill://jianji/SKILL.md）经 HTTP 向同一个简记取：每次调用现读模块属性 API / TOKEN
server: MCPServer = mcp_tools.build_server("jianji", api_of,
                                           skill_text=mcp_tools.http_skill_text(api_of))


if __name__ == "__main__":
    server.run()
