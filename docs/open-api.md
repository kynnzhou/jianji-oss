# 简记开放 API（v1）

> 阶段三新增（2026-09-11）。供 iOS 快捷指令 / 脚本 / MCP 客户端调用。
> 2026-11-30 起令牌有两种带法（见「鉴权」），MCP 另有远程接入（见「MCP」）。
> 2026-12 起令牌分「可读写 / 只读」两种权限，并新增只改一段、末尾追加、历史版本与回到上一版（见「端点」）。

## 鉴权

在「用户管理 → 🔑 开放 API 令牌」创建个人令牌（`jk8_…`，明文仅创建时显示一次），请求时携带请求头，两种写法任选：

```
X-Access-Token: jk8_x7Pp2mQ…
Authorization: Bearer jk8_x7Pp2mQ…
```

令牌即用户身份：只能读写该令牌所属用户自己的笔记；删除令牌立即失效。地址：局域网 `http://<主机IP>:8008`，公网 `https://<域名>/api`（同源）。

**令牌权限与有效期**：令牌分「可读写」（默认，升级前建的令牌都是这种）和「只读」两种，并支持在创建时指定短期有效期（`expiresInDays`：`1..3650` 天，留空或 `0` 为长期有效；列表返回 `expiresAt` 与 `expired`；到期后开放 API 与远程 MCP 统一返回 `401`）。在「设置中心 → 开发者工具」里用「新建令牌」「新建只读令牌」分别创建（MCP 工具区对应「生成 MCP 令牌」「生成只读 MCP 令牌」），令牌列表里每个都带权限与剩余有效期/已过期标记。只读令牌能查询、读取、看历史版本，但所有会改动笔记的请求一律回 `403`——适合「只想让 AI 看笔记、不许它改」的场景。通过 MCP 连接时，只读令牌的工具清单里根本不会出现修改类工具。

设为「不参与 AI」的单篇笔记或**整个笔记本**，对令牌调用方一律当作不存在：按 id 读、搜索、列历史版本都回 `404`，笔记本列表（`/api/open/v1/notebooks`）与标签统计（`/api/open/v1/tags`）亦会排除；但仍可以往单篇私密笔记里追加内容——回包不带回标题和正文。

> 附：Web / 安卓会话端另提供 `POST /api/ai/test`（AI 服务连通测试 / 拉取模型，支持未保存表单参数；普通用户测试个人配置时强制经 SSRF 地址安全闸校验，禁止探测服务器本机/云元数据地址）。

## 端点

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/open/v1/notes?limit=50` | 最近笔记列表（id/标题/标签/时间，不含正文） |
| GET | `/api/open/v1/notebooks` | 笔记本列表（含各自笔记数，2026-09-20 阶段2） |
| GET | `/api/open/v1/tags` | 标签聚合（按热度降序，2026-09-20 阶段2） |
| GET | `/api/open/v1/notes/<id>` | 单篇完整笔记；带 `?section=N`（N 为大纲节号，1 起）只读第 N 节，单次最多 2000 字 |
| GET | `/api/open/v1/notes/<id>/outline` | 标题大纲（节号/级别/标题/各节字数 + 开头 300 字预览）；长笔记先看目录再按节读，省 token |
| GET | `/api/open/v1/notes/<id>/revisions` | 历史版本列表（从新到旧：版本号、当时的标题、字数、保存时间、来源；每篇最多保留 20 版） |
| POST | `/api/open/v1/notes/<id>/replace` | 只改一段：`{"oldText","newText","replaceAll":false,"expectedUpdatedAt"?}`。原文与笔记里的文字一字不差、且只出现一处才替换，其余内容原样保留；找不到或出现多处回 `400` 并说明原因，笔记不动。`newText` 可为空串（删掉这一段）；`replaceAll=true` 替换每一处。换行风格（CRLF / LF）不必与笔记一致 |
| POST | `/api/open/v1/notes/<id>/append` | 末尾追加一段：`{"text","expectedUpdatedAt"?}`。服务端一步完成，不重写全文——期间别处写进来的内容不会被盖掉 |
| POST | `/api/open/v1/notes/<id>/revert` | 回到历史版本：`{"revisionId":<版本号>,"expectedUpdatedAt"?}`；不传 = 回到上一版。恢复前先把当前内容留一版，所以恢复本身也能撤销（再调一次即回到恢复前的样子） |
| POST | `/api/open/v1/notes` | 新建：`{"title","content","tags":[…],"notebookId"?}` |
| PUT | `/api/open/v1/notes/<id>` | 只传要改的字段，传 `notebookId` 可移动笔记本。可传 `expectedUpdatedAt` 校验版本，版本不符返回 `409`，不写入 |
| DELETE | `/api/open/v1/notes/<id>` | 删除（进回收站，30 天内可恢复）；可带查询串 `?expected_updated_at=<毫秒时间戳>` 校验版本，不符回 `409` 不删除 |
| POST | `/api/open/v1/notes/<id>/restore` | 从回收站恢复（原笔记本已删则归入第一个笔记本；与 DELETE 对称，2026-10 A2） |
| POST | `/api/open/v1/transcribe` | 语音转写：请求体为音频原始字节（wav / mp3 / m4a / ogg / webm，上限 25MB），返回 `{"ok":true,"text":"…"}`；计入本人每日 AI 次数；需管理员已配置语音转录服务。请求头未声明类型或为 `application/octet-stream` 时按文件内容识别。iOS 快捷指令用法见 [ios-shortcuts.md](ios-shortcuts.md) |

示例：

```bash
# 新建
 curl -X POST -H "X-Access-Token: jk8_x7Pp…" -H "Content-Type: application/json" \
  -d '{"title":"随手记","content":"# 内容","tags":["灵感"]}' \
  http://192.168.0.40:8008/api/open/v1/notes
```

改笔记的三种力度，由轻到重：`replace`（只动匹配到的一段）→ `append`（只在末尾接）→ `PUT`（整篇覆盖）。它们都会先留一版历史再写入。

**整篇更新时避免覆盖别处的修改**。先用 `GET /api/open/v1/notes/<id>` 读全文，把响应里的 `note.updatedAt` 原样放入 `PUT`，例如 `{"content":"修改后的完整正文","expectedUpdatedAt":1760000000000}`。这里用毫秒整数，不用历史版本号或本机时间。

- 成功后，响应中的 `note.updatedAt` 是这次保存的新版本。
- 若收到 `409`，本次修改未写入，也不会新增历史版本。重新读取全文，合并双方修改，再用刚读到的版本提交。不要直接用新版本号重发旧稿。
- 不传 `expectedUpdatedAt` 则沿用旧行为，不校验版本。带版本更新只适用于可读取的笔记。
- 校验比较的是毫秒时间戳。网页或安卓同步若写入不同内容但沿用同一时间戳，整篇更新无法识别这次变化。只改一段时优先用 `replace` 校验原文。

```bash
# 只改一段（成功回 "replaced": 1；找不到 / 出现多处回 400 并说明原因）
 curl -X POST -H "X-Access-Token: jk8_x7Pp…" -H "Content-Type: application/json" \
  -d '{"oldText":"预算没定","newText":"预算已定"}' \
  http://192.168.0.40:8008/api/open/v1/notes/<id>/replace

# 回到上一版（不传版本号）
 curl -X POST -H "X-Access-Token: jk8_x7Pp…" -H "Content-Type: application/json" \
  -d '{}' http://192.168.0.40:8008/api/open/v1/notes/<id>/revert
```

## Webhook（笔记事件推送）

在「用户管理 → 🔔 Webhook」配置接收地址后，笔记**新建/更新/删除**时会 POST JSON：

```json
{"event": "note.created", "note": {"id": "…", "title": "…", "tags": ["…"], "updatedAt": 1760000000000}}
```

- 请求头 `X-Jianji-Signature: sha256=<HMAC-SHA256(密钥, body)>`（密钥创建时自动生成，用于校验来源）；
- 投递超时 8 秒、异步执行不阻塞保存；失败记录在 `data/webhook.log`；
- 「发送测试」按钮会推一条 `event=test` 通知。

## MCP（AI 客户端接入指南）

简记内置 MCP server，共 16 个工具，两种接法共用同一份工具实现（`backend/mcp_tools.py`）：

| 接法 | 怎么连 | 适用 |
|---|---|---|
| **远程接入**（推荐，2026-11-30 起） | MCP 客户端直接连 `http(s)://<简记地址>/mcp`，令牌放请求头 | 在自己电脑上运行的客户端：Claude Code / Cursor / Cherry Studio 等 |
| 本地接入（stdio） | 客户端在本机以子进程方式拉起 `backend/mcp_server.py` | 仅当 AI 客户端和简记服务端在同一台电脑 |

两种接法的配置都可以在简记「设置中心 → 开发者工具 → MCP 工具」里选令牌后一键复制。

### 远程接入

- **地址**：`http(s)://<简记地址>/mcp`（带不带尾斜杠都行）。协议为 Streamable HTTP（官方 `mcp` SDK 进程内置，无状态、JSON 回包）。
- **鉴权**：`Authorization: Bearer jk8_…`（或 `X-Access-Token: jk8_…`）。只认个人令牌，不读登录 cookie；没有令牌 401，账号被禁用 403，令牌随改密失效 403。
- **客户端配置**（Cursor / Cherry Studio 的「导入」、Claude 桌面版的「添加自定义连接器」——后者有前提，见下面「连不上的情形」）：

  ```json
  {
    "mcpServers": {
      "jianji": {
        "type": "http",
        "url": "https://nas.example.com/mcp",
        "headers": { "Authorization": "Bearer jk8_…" }
      }
    }
  }
  ```

- **Claude Code**（终端执行一条命令）：

  ```bash
  claude mcp add --transport http jianji https://nas.example.com/mcp --header "Authorization: Bearer jk8_…"
  ```

- **连不上的情形**：Claude 网页版 / 桌面版里的「自定义连接器」是从 Anthropic 的服务器发起连接的，不是从你的电脑——简记需要有公网 HTTPS 地址（443 端口）才连得上，只在局域网内的连不上。在自己电脑上运行的客户端（Claude Code、Cursor、Cherry Studio 等）不受这条限制。

- 手动验证（MCP 规范要求 `Accept` 同时声明 JSON 与 SSE）：

  ```bash
  curl -X POST https://nas.example.com/mcp \
    -H "Authorization: Bearer jk8_…" -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" \
    -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
  ```

- 只接受 `POST`（`GET` / `DELETE` 回 405）；ChatGPT 连接器只支持 OAuth 授权，暂不在支持范围内（OAuth 接入另起一轮）。
- 离开局域网使用前请先为简记开启 HTTPS——令牌等同账号密码。
- 令牌支持有效期（`expiresInDays` 1–3650 天，到期自动 401）、只读权限（`scope: "readonly"`）以及按笔记本范围授权（`notebookId` 非空时仅允许读写、搜索与查看该指定笔记本，越界返回 403）。
- 外部应用与 MCP 的全部写操作均自动记录在 `open_write_log`（每用户保留最近 100 条），可通过「设置 → 开发者工具 → 外部 / MCP 最近改动与一键还原」或 `GET /api/tokens/write-log`、`POST /api/tokens/write-log/{id}/undo`（开放接口同型 `/api/open/v1/write-log`）一键撤销；若笔记在改动后又被手工编辑过，默认返回 409 防止误覆盖（可传 `force: true` 强制还原）。
- 服务端有「请求停顿超时」：一条连接连上后 30 秒内没把请求发完、或发到一半停住 30 秒，会被直接断开。正常发请求、上传文件不受影响（数据在走就不断）；写脚本时别建好连接后长时间不发包。

### 本地接入（stdio）

`backend/mcp_server.py` 是本地接入的入口（依赖随主服务一起安装）。

#### 接入三步

1. **建令牌**：简记「设置中心 → 开放 API 令牌」创建个人令牌（`jk8_…`，明文仅创建时显示一次）；
2. **配客户端**（`command`/`args` 指向能跑 `mcp_server.py` 的 Python 与脚本路径）：

   Claude Desktop（`claude_desktop_config.json`）：

   ```json
   {
     "mcpServers": {
       "jianji": {
         "command": "D:/project/notes-app/backend/.venv/Scripts/python.exe",
         "args": ["D:/project/notes-app/backend/mcp_server.py"],
         "env": {
           "JIANJI_API": "http://192.168.0.40:8008",
           "JIANJI_TOKEN": "jk8_…"
         }
       }
     }
   }
   ```

   Cursor（`~/.cursor/mcp.json`，`mcpServers` 段结构相同）；其它 MCP 客户端按 stdio 类型照抄三要素：`command` + `args` + `env`。

3. **验证**：客户端里应看到 16 个工具（只读令牌 8 个）；问一句「帮我搜搜笔记里关于 XX 的内容」即端到端跑通。

### 工具清单（2026-12 起共 16 个，两种接法相同）

| 工具 | 对应能力 |
|---|---|
| `search_notes` | 全文搜索（服务端 `/api/search`） |
| `list_notes` / `notes_by_notebook` / `list_notebooks` / `list_tags` | 列表四件套（笔记 / 按笔记本取笔记 / 笔记本含计数 / 标签热度） |
| `get_note` / `get_note_outline` | 读单篇：默认全文；`get_note_outline` 先看大纲，`get_note(section=N)` 再按节精读（长笔记不必整篇进上下文） |
| `list_note_versions` | 列历史版本（从新到旧：版本号、当时的标题、字数、保存时间、来源） |
| `create_note` / `update_note` | 写路径与开放 API 一致（自动版本快照/双链重建）；`update_note` 可传 `notebook_id` 移动笔记本、`tags` 整组改标签 |
| `replace_in_note` | 只改一段：`old_text` 一字不差且只出现一处才换成 `new_text`，其余内容原样保留；找不到 / 出现多处时不改并说明原因（模型据此重读后重试） |
| `tag_note` / `append_to_note` | 增量改标签（不动其他标签）/ 文末追加一段（服务端一步完成，不重写全文） |
| `delete_note` | 软删进回收站（破坏性防护：30 天内可恢复） |
| `restore_note` | 回收站恢复——与 `delete_note` 对称，AI 误删可即时撤销 |
| `revert_note` | 回到历史版本：不传 `revision_id` = 回到上一版，改错了直接调用即可撤销；恢复前先留一版，恢复本身也能再撤销 |

改笔记的三种力度由轻到重：`replace_in_note`（只动一段）→ `append_to_note`（只在末尾接）→ `update_note`（整篇覆盖）。前两种不重写全文，别处同时写进来的内容不会被盖掉。

本地和远程 MCP 在基于已读内容修改、回退或删除笔记时，都建议把 `get_note` 返回的 `updatedAt` 传给对应工具的可选参数 `expected_updated_at`（`update_note` / `replace_in_note` / `tag_note` / `append_to_note` / `revert_note` / `delete_note` 均支持）。遇到版本冲突（409），用 `get_note` 重读全文并合并修改后再提交。本地接入需确认简记服务端也支持 `expectedUpdatedAt`，旧版服务端可能忽略此参数。

### 技能包（给 AI 客户端的使用说明）

简记附带一份「简记使用说明」技能（`SKILL.md`），告诉 AI 在简记里怎么找、怎么读、怎么改、改错了怎么撤。同一份文件有四个出口：

| 出口 | 地址 / 位置 | 用途 |
|---|---|---|
| 设置页 | 「设置中心 → 开发者工具 → MCP 工具」的「复制技能说明」「下载技能包」 | 下载得到 `jianji.zip`（里面是 `jianji/SKILL.md`） |
| 直接下载 | `http(s)://<简记地址>/skills/jianji/SKILL.md`、`/skills/jianji.zip` | 浏览器或脚本直接取 |
| MCP 资源 | `skill://jianji/SKILL.md` | 支持 MCP 资源的客户端可以直接读；服务器说明也指向它 |
| MCP 技能扩展 | `skills/list`、`skills/get`（官方扩展 `io.modelcontextprotocol/skills`，2026-12-12 起） | 支持它的客户端连上就知道有这份技能，不用手动安装 |

**MCP 技能扩展**：简记的 `/mcp` 声明了 MCP 官方的技能扩展（老协议的握手回包与新修订版的 `server/discover` 里都有）。客户端先用 `skills/list` 拿到技能清单——每条带 SKILL.md 的地址、frontmatter、文件清单（大小与 SHA-256 摘要值），再用普通的 `resources/read` 读内容并核对摘要值；`skills/get` 按地址取单条，不认识的地址回 `-32602`。Claude Code 2.1.331 及以上会自动走这条路，连上即拿到简记使用说明。该扩展目前是 MCP 的 Beta 规范，回包形状将来可能调整。

装到哪（按客户端）：

- **Claude Code 2.1.331 及以上**：不用装，连上简记的 MCP 就会自动拿到；
- **Claude Code（更早的版本）**：把 `SKILL.md` 放到 `~/.claude/skills/jianji/SKILL.md`（项目内则放 `.claude/skills/`）；
- **Cursor / Codex**：放到 `~/.agents/skills/jianji/SKILL.md`（Cursor 也认 `.cursor/skills/`）；
- **Claude 网页版 / 桌面版**：在「设置 → 功能（Capabilities）」里上传下载到的 `jianji.zip`。

### 约束与前提

- 令牌即用户身份：MCP 只能读写创建令牌那个账号自己的笔记，与服务端个人令牌权限完全一致；删除令牌立即断连。设了「不参与 AI」的笔记对 MCP 不可见（搜索、列表、按 id 读一律当作不存在）。
- 只读令牌：`tools/list` 里不列修改类工具（只看得到 8 个读工具）；凭猜测强行调用会被拒绝，并说明需要换一个可读写的令牌。本地接入的只读令牌由简记服务端在接口上拒绝（`403`）。
- `replace_in_note` / `append_to_note` / `list_note_versions` / `revert_note` 需要简记服务端 1.0.40 及以上；本地接入连的是旧版服务端时，这四个工具会报「简记服务返回 404」。
- 本地接入的环境变量：`JIANJI_API`（默认 `http://127.0.0.1:8008`）与 `JIANJI_TOKEN`（必填，缺失时工具报错而非崩溃）。
- PAT 的可达面仅限 `/api/open/v1/*` 与 `/api/search`；登录会话访问其余端点，**两者凭证互斥**。
- 本 MCP 读写的是**简记笔记库**（Obsidian 同步桥已于 2026-09-20 整体移除）。

> ✅ **2026-09-20 修复 `search_notes`**：`/api/search` 现在接受 `X-Access-Token` PAT（与登录会话 `X-Auth-Token` 二选一，`get_user_session_or_pat`），MCP 八个工具全部可用。原先该端点只认会话令牌，PAT 必 401 且 MCP 进程以退出码 1 崩溃（2026-09-11 隔离环境实测记录）。

## AI 每日限额（2026-09-20 阶段2）

AI 问答/助手按**用户**按**天**计数（`ai_usage` 表，服务重启不清零），上限在 config.yaml `ai.daily_limit_per_user`（默认 100，`0` = 不限），管理员可在应用「AI 设置」里调整。超限返回 429，提示明天再来或联系管理员。
