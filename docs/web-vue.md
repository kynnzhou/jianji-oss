# 简记 Web · 湖山组件和 Vue 渐进迁移

R74–R76 采用 Vue 3 单文件组件、TypeScript 和 Vite。运行时仍由 FastAPI 直接提供 `frontend/`，最终用户不需要 Node、单独的前端服务器或外部 CDN。不是把应用改成 SPA，也不替换 Flutter 客户端、数据库、同步协议或 CodeMirror 6。

## 入口和渲染边界

| 入口 | Vue 负责 | 保留的原生职责 |
| --- | --- | --- |
| `/admin.html` → `web/admin/index.ts` → `JianjiAdmin` | 用户、邀请、审计、注册方式与待审核列表，成员详情抽屉、删除确认 | `admin.js` 鉴权、导航和请求；`admin-details.js` 写操作；`admin-registration.js` 审核和轮询 |
| `/` → `web/workspace/index.ts` → `JianjiWorkspace` | 登录、注册、待审核、忘记密码、安全表单、设置的五个页签、会话列表 | `users.js`、`account-*.js` 和 `auth-registration.js` 处理会话、账户、服务配置和业务状态 |
| 工作区 `notes.ts` | 笔记本、标签、列表、搜索结果、时间轴、日历、标题与编辑器外层、阅读容器、标签片和大纲 | `render.js`、`note-*.js` 和 `events-*.js` 构造视图数据、事件委托、编辑和保存；`JJEd` 独占编辑器内部，Markdown 及增强器负责阅读内容 |
| 工作区 `chat.ts` | 消息、来源、流式气泡、操作提案 | `chat-session.js`、`chat-stream.js`、`agent-stream.js` 和 `ai-agent.js` 负责请求、会话、执行与撤销 |
| 工作区 `tools.ts` | 每日及年度回顾、模板列表、回收站、版本列表、智能视图看板和表格 | `insights.js`、`events-modals.js`、`note-trash.js` 负责数据和操作；`history.js` 保留差异与恢复校验；`smart-views-table.js` 提供两种视图共用的首命中分组模型 |
| `web/ui/` | 两页共用的确认和输入弹窗、叠层焦点管理，以及按钮、图标、选择器、反馈组件 | 页面继续提供 SVG 符号和湖山主题。`shared.js` 统一转义、日期、相对时间和 Markdown 渲染 |

公开分享、手机引导、图谱画布、导入、版本预览等保留原生模块。它们与主工作区共用现有视觉样式，不额外加载 Vue 包。主页面与管理台分别加载 `frontend/vendor/jianji-ui/workspace.js` 和 `admin.js`，不可同时引入两个入口。每份 IIFE 都含 Vue 的许可声明，模板在构建期编译，保持原 CSP。

`lake.css` 提供主题变量，`lake-workspace.css` 控制工作区，`lake-tools.css` 收口四个入口的窗口、阅读排版和工具视图。回顾、历史列表、模板和回收站的挂载点初始为空，加载、出错和重试统一走 `toolState`，不能在挂载点预填加载文案。图谱使用已解析的主题颜色，坐标变换以画布中心为初始原点。

## 开发约束

- 主工作区的常驻控件在经典脚本绑定前同步渲染。设置页签只切换显隐，避免重新挂载导致输入丢失；所有 AI 设置入口都经 `openAccountCenter` → `acSwitchTab`，每次打开只回填一次。不要在点击事件里再发起同样的请求。
- 一个子树只有一个渲染者。列表通过稳定 id 和 `refresh` 局部更新；切换笔记前释放旧编辑器。不要用 `innerHTML` 覆盖 Vue 列表。`v-html` 只接已转义高亮或既有 Markdown 渲染结果，普通文字直接做文本插值。
- 普通问答和动手模式共用请求代次与中止控制。切会话、停止、登出时作废旧回复；旧请求的 `finally` 不能解锁新请求。管理台退出时卸载组件、关闭叠层、停止轮询。
- 通用弹窗沿用 `uiPrompt` / `uiConfirm` 等调用约定；嵌套时 Esc 只关最上层，Tab 保持在弹窗内，关闭后焦点回到触发点。控件使用原有主题变量和图标，不建立第二份主题。
- 新增、拆分静态模块时，同步核对 `frontend/index.html`、`frontend/admin.html` 的加载顺序和 `frontend/sw.js` 预缓存、缓存标识。不要手改编译产物。

## 开发与验收

在仓库根目录使用 Node 22.12+ 或 24，首次执行 `npm ci`。

| 命令 | 作用 |
| --- | --- |
| `npm run watch:ui` | 同时监听两个入口。修改 Vue 或 TS 后等重建再刷新；原生 JS 和 CSS 直接刷新，不重启后端 |
| `npm run build:ui` | 重建两份本地浏览器脚本，与源码一起纳入版本管理 |
| `npm run check:ui` | 严格类型检查、模板检查和内存重建比对；不改磁盘产物 |
| `npm run test:ui` | 使用 Edge 加载正式页面和假数据，验证权限、审核、弹窗、输入保留、窄屏、列表、阅读、AI 流式中止、回顾、回收站、看板拖动、表格分组、导入提醒、图谱导航、手机切栏、分享页和剪藏表单等 |
| `npm run test:e2e` | 启用独立端口、配置和临时数据库的端到端冒烟，不操作用户实例 |
| `node tools/check-css.mjs` | 检查样式规则 |

全部前端测试（PowerShell）：`Get-ChildItem tests/frontend/*.test.cjs | ForEach-Object { node $_.FullName; if ($LASTEXITCODE) { throw $_.Name } }`。`npm run test:frontend` 仅包含恢复和同步脚本，不代表全量。发布脚本与 CI 另有 UI 预检。

## 本地预览

- [湖山·晨雾设计稿](../design/round73-mist.html) · [管理台设计稿](../design/round74-admin.html)
- [R75 页面实拍](../design/round75-live.html)：正式组件、本地字体与样例数据，非用户账号。PowerShell 执行 `$env:JIANJI_PREVIEWS='1'; node tests/frontend/vue-workspace.test.cjs; Remove-Item Env:JIANJI_PREVIEWS` 可更新截图。
