/* 简记 Service Worker（阶段三 2026-09-11；2026-09-11 晚改网络优先；v9 修上游错误页顶掉资源）
 * 缓存策略：
 *  - 全部请求 **网络优先**，成功响应顺手回写缓存；仅断网时回退缓存兜底。
 *    原因：本应用离开服务端毫无用处（笔记/账号全在服务器），cache-first 换来的
 *    「离线可用壳」没有价值，却让每次前端改动都要升版本+多次刷新才生效
 *    （2026-09-11 图标三连改的事故根源）。在线=永远最新，离线=至少能开壳。
 *  - **非 2xx 一律不采信**（v9，2026-09-11 晚）：反向代理/后端抖动时返回的
 *    502/503/504 错误页（正文是 HTML）此前会被原样交给 <link>/<script>，
 *    页面直接整片失去样式、SVG 图标退化成 300px 黑色实心块 —— 线上事故根因。
 *    现在只要 `res.ok` 为 false 就走缓存兜底，缓存也没有才把真实错误交出去。
 *  - **兜底只给「页面导航」**（v8）：CSS/JS 等子资源拿不到时让它正常失败，
 *    绝不用 index.html 冒充（HTML 冒充 CSS 会被服务端 nosniff 拦下，更迷惑）。
 *  - /api/* 与 /attachments/* 不经 SW（数据实时性优先）。
 * 注意：SW 只在 https 或 localhost 生效（局域网 http 注册被浏览器拒绝，
 * 注册处已 catch 静默降级，不影响正常使用）。 */
const CACHE = 'jianji-static-v100'; // v100：湖山·晨雾界面（暖白左栏与整列滚动、工作区与管理台交互升级、全项目终审修复，lake-tools.css / vendor/jianji-ui）；v99：四入口配色与工作区样式；v99：湖山界面改版（登录 / 注册 / 工作区 / 设置 / 管理控制台 / 公开分享 / 手机入口页统一外观，lake.css / lake-workspace.css / lake-sun.svg / lake.webp / admin-details.js）；v98：注册方式与审核（登录卡片的三档说明 / 验证码 / 申请说明 + 控制台「注册」栏，auth-registration.js / admin-registration.js）；v97：访问加密提醒（公网地址 + http 时的登录条 / 顶部提示条 / 设置「访问加密」一节）；v96：v96：提示优先级——后台通知（实时刷新的「已同步其他设备的更新」）不再顶掉带「撤销」按钮的提示，用户自己操作的反馈照旧及时（events-status.js / efficiency.js，2026-12-22 飞牛商店审核整改的端到端测试时好时坏的根因）。 // v95：带密码分享页修复——密码框被「加载失败」覆盖（share.js，2026-12-22 飞牛商店审核整改实测发现）。 // v94：Round65 历史会话搜索归档（chat-history.js）与管理员 MCP 工具开关（mcp-tools-admin.js）。 // v93：MCP 附件只读工具（18 工具）、拼音首字母速搜与中英标点纯函数。 // v92：管理员整实例备份网页界面（instance-backup.js）。 // v91：AI 定时任务正式接入（ai-schedules.js）。 // v90：粘贴表格自动转 Markdown（paste-table.js）与 Web URL hash 同步（url-state.js）。 // v89：Docker 部署网页一键更新（update-apply.js 新模块，updater 侧车 + 自动回滚）。 // v88：Round64 令牌笔记本范围授权、MCP 最近改动一键还原（mcp-write-log.js）、思源/Joplin 导入源。 // v86：笔记列表、保存反馈、专注与大纲联读。 // v85：双链支持按标题查找、按章节定位及别名显示。 // v84：按部署方式显示升级指引，自动下载仅取本平台安装包。 // v83：MCP 文案两处更正（Round55）——设置「开发者工具 → MCP 工具」：「通用配置」旁的提示写明 Claude 网页版 / 桌面版的连接器要公网才连得上、局域网请用「Claude Code」页签（mcp-remote）；技能包「装到哪」加上 Claude Code 2.1.331 及以上不用装（mcp-safety）；v82：MCP 写入安全与技能包（Round54）——设置「开发者工具」：令牌列表带「可读写 / 只读」标记、「新建只读令牌」、MCP 区「生成只读 MCP 令牌」+ 选中只读令牌时的提示 + 数据去向一行 + 使用说明技能包（复制 / 下载，mcp-safety 新模块）；修「新建令牌」按钮不弹命名框（点击事件对象被当成令牌名，events-settings）；下载统一走 ui.js downloadBlob；管理台停用 / 启用提示写明公开分享随之暂停 / 恢复（admin）；v81：远程 MCP 接入（Round53）——MCP 客户端直接连 /mcp，设置「开发者工具 → MCP 工具」区重做：服务器地址 + 令牌下拉 + 通用配置 / Claude Code 两页签 + 历史令牌提醒 + 折叠的本地接入（mcp-remote 新模块自 users.js 拆出，index/events-settings/style；新守卫 mcp-remote）；v80：搜索多个词（空格分开 = 每个词都要出现，标题 / 正文 / 标签任一处即可）——拆词只有一处（core searchTerms），本地即时过滤、列表高亮、正文内高亮都按词（core/render；新守卫 search-terms）；v79：走查发现的三个布局问题修复——AI 面板开着时编辑器头部与工具栏让出面板宽度（置顶/分享/更多与工具栏靠右的按钮不再被盖住，style）+ 手机宽度往返后桌面布局原样（手机「当前在哪一栏」改记 #app[data-m-pane]，不再借用桌面端的折叠开关；events-panels/style）+ AI 面板状态行固定一行（放不下省略、全文在 title；模型下拉可见时不重复模型名；chat/ai-models/style）；v78：Round51 四件——历史版本记「来自哪一端」+ 行内增删差异视图（history/history-diff 新模块，render 版本历史段迁出）+ 单篇「不参与 AI」开关（ai-exclusion 新模块，index 更多菜单/AI 面板提示条，render 多选工具条，events-selection 右键，ai-entry 入口联动，列表标记）+ 个人 AI 指令（ai-instructions 新模块，index 个人偏好卡字段，chat 回填/提交挂钩）+ 同步请求带客户端标记（store）；v77：AI 设置管理员卡「默认模型」回填改读全员共用的默认模型（chat.js；修管理员配了个人服务后保存设置会把个人模型名写进共享配置）；v76：设置中心新增「个人 AI 服务限制」管理员卡——「允许填服务器本机地址」开关（ai-admin-limits 新模块+index 管理员区卡+chat 回填/提交挂钩+style 提醒配色；个人服务改在管理员配置保存成功后提交）；v75：分享访问密码最短 4 位→6 位（index 分享弹窗占位 + insights.js 前端校验；服务端 SHARE_PASS_MIN_LEN）；v74：2026-11 安全专项修复——Markdown 渲染器属性注入封堵（生成标签先占位后还原，shared.js）+ 公式/图表增强自 shared 拆出 markdown-extras 新模块（index/share 接线）+ 右键「复制分享链接」先读现有分享、不再把限时分享改永久（events-selection）+ 剪藏书签改经简记自身页面保存、书签代码不再内嵌令牌（clip-bridge 新模块/events-capture）+ 更新下载与安装仅管理员可见（update）；v73：动手模式「新建笔记」提案卡显示「文末附来源 N 篇」（服务端按真实标题在文末附来源链接，ai-agent.js）；v72：个人 AI 服务/管理卡新增「协议」下拉（Anthropic/Claude 协议上游——GLM Coding Plan 订阅 Key 与 Claude 官方 API 开箱即用，chat.js/ai-personal.js/index）；v71：个人 AI 服务（用户自带 Key，ai-personal 新模块+index 个人卡+chat 接线；问答/动手/摘要/周报生效上游按人收口）+ mermaid 图表渲染（vendor/mermaid 5.5MB 预缓存+懒加载，shared/events-editor/render/style）；v70：默认输出上限 2048→8192（思考型模型推理计入输出上限，2048 被思考吃空正文——实测复现）+ 管理卡新增「最大输出」输入（chat.js 回显/提交）+ 状态行生效模型；v69：状态感知占位铺全 AI 设置卡（语音速记/图片 OCR/语义检索三卡的 API Key 同对话服务：已配置/未配置如实显示，chat.js）；v68：API Key 输入框占位随状态（已配置显掩码/未配置明说必填，不再一律「留空表示不修改」，chat.js）；v67：AI 回复气泡增「整篇替换」动作（整篇生成场景——确认后替换当前笔记全文，原文自动进历史版本；chat.js）；v66：管理卡新增「默认模型」输入（可把服务端默认模型设为任意上游模型，chat.js 回显/提交）+ 状态行如实显示生效模型（不再把内置兜底 deepseek-chat 当配置展示）；v65：对话模型选择收口单一数据源（设置中心 #setModel 与问答栏切换器同用 /api/ai/models 动态列表，ai-models.js renderModelSelects；chat.js 弃硬编码 modelKind 双通道；store.js 登出清 ai.model 键）；v64：AI 入口恒显示（未配置不再藏入口，空态卡引导去配置——Round44 动手模式后 AI 是助手首页，ai-entry.js 修订）；v63：AI 每日上限按用户覆盖（管理台详情抽屉设限/跟随全局，admin.js+ai_prefs.daily_limit+index 提示，未设者跟随全局）；v62：MCP 设置说明工具数 8→12（滞后文案）；v61：设置中心对话服务卡新增「每用户每日上限」输入（admin 可视可改，0=不限，即时生效，chat.js 回显/提交）；v60：更名「AI 问答」→「AI 助手」（index 标题/入口/空态/登录页 + admin 提示，产品已能动手不止问答）；v59：AI 动手升级工具循环（服务端多轮 search/read 自主检索+SSE 进度，ai-agent.js SSE 消费+style 进度行）；v58：AI 动手模式提案卡（ai-agent 新模块：提案→勾选→执行→整批撤销，chat 分流+index 动手开关+style 提案卡）；v57：智能视图表格分组+汇总（smart-views-table 新模块，smart-views 加分组开关 svGroupSw）+ 问答栏模型临时切换（ai-models 新模块+chat 带 model+index/style）；v56：智能视图（可保存筛选器+看板/表格，smart-views/events-smart 新模块+左栏入口+全宽工作区）；v55：六色高亮（==语法==+mark 白名单，shared/cm6-live/style/index/editfmt/toolbar/editor）+ AI 用量迷你柱状（chat.js+新端点 /api/ai/usage）；v54：liveRefresh 守卫从「编辑器聚焦」收紧为「当前笔记有脏」——光标停在编辑区未打字时照常全量刷新（恢复光标无感），修安卓改了 PC 编辑区不实时（用户实测）；v53：iOS PWA 保存回声打键盘修复——sync 响应带 v、save 成功回调 liveAlignVersion 对齐 SSE 基线（自回声不再触发全量刷新）+ liveRefresh 编辑器聚焦守卫（efficiency/store）；v52：Round41 登录名/显示名分离——users/admin/index/events-settings/shared 五件套改动（displayName 字段+账号中心两行式+控制台改显示名入口），强刷；v51：用户详情抽屉会话行 UA 溢出——.l1/.l2 inline 的 ellipsis 无效须显式块化（admin.css，iPhone 实测横向撑破）；v50：管理控制台重做（b5f4c4d）改了 admin.html/admin.css/admin.js 但漏升版——iPhone 实测用户详情抽屉裸样式（UA 不裁/按钮乱飘），本次强刷；v49：Round40 品牌 mark 换 C1「一笔 K✓」——icon-192/512、apple-touch-icon 重生成，index 换 mark 符号与 favicon data-URI；v48：Round35 B1 编辑器换 CM6 内核——新增 cm6-pure/live/ta/editor 四模块 + vendor/cm6/cm6.bundle.js（异步注入也预缓存，离线可用）并改 render/events-*/ai-rewrite/efficiency/insights/chat/panel-tabs/style/dark/index；v47：速赢批 A3 新增 ai-entry.js（AI 入口未配置联动）并改 index/chat/events-toolbar/style；v46：Round31 iOS PWA——预缓存清单补齐 W1 拆分后的 events-* 九模块 + panel-tabs/ai-rewrite（此前离线壳缺这些文件，拆分后未同步）+ apple-touch-icon；v45：R7 二期新增 update.js（设置中心「关于与更新」Tab）并改 index/users/events/style；v44：R7 审计 D3-002 新增 shared.js（esc/时间/markdown 三页单源）并改 core/share/admin 三份镜像；v43：R6 审计修复 efficiency.js/admin.js/render.js（liveRefresh 丢字守卫/admin 剪贴板降级/回收站如实计数）；v42：本轮前端审计修复改动多份 JS（store/users/chat/insights/events/render/api 等）；导航响应改为网络成功后回写（见 handle）；v41：补升 store.js/users.js 近期功能（草稿标签页隔离/登出清扫/401 收敛/A批静默失效七项）——审计：资源变动未升版致离线兜底供旧 JS；v40：独立设置中心资源集；v39：离线壳预缓存自托管字体
const ASSETS = [
  '/note-preview.js', '/note-navigation.js', '/note-calendar.js', '/note-actions.js', '/note-trash.js',
  '/account-profile.js', '/account-integrations.js',
  '/chat-session.js', '/chat-stream.js',
  '/lake.css', '/lake-workspace.css', '/lake-tools.css', '/lake-sun.svg', '/lake.webp', '/admin-details.js',
  '/', '/index.html', '/share.html', '/share.js', '/mobile.html', '/mobile.js', '/shared.js', '/markdown-extras.js', '/clip-bridge.js', '/style.css', '/workflow.css', '/theme.css', '/dark.css', '/manifest.json',
  '/admin.html', '/admin.css', '/vendor/jianji-ui/admin.js', '/vendor/jianji-ui/workspace.js', '/admin.js', '/admin-registration.js',
  '/icon-192.png', '/icon-512.png', '/apple-touch-icon.png',
  '/vendor/hljs.min.js', '/vendor/cm6/cm6.bundle.js', '/vendor/mermaid/mermaid.min.js', '/vendor/qrcode-generator.js',
  '/vendor/inter-latin-wght-normal.woff2', '/vendor/jetbrains-mono-latin-wght-normal.woff2',
  '/cm6-pure.js', '/cm6-live.js', '/cm6-ta.js', '/cm6-editor.js',
  '/boot.js', '/pinyin.js', '/punctuation.js', '/core.js', '/ui.js', '/api.js', '/store.js', '/draft-recovery.js', '/note-sync.js', '/wikilinks.js', '/render.js', '/note-uploads.js', '/users.js', '/auth-registration.js', '/mcp-remote.js', '/mcp-safety.js', '/mcp-write-log.js', '/mcp-tools-admin.js', '/import.js',
  '/chat.js', '/chat-history.js', '/ai-embeddings.js', '/ai-entry.js', '/insights.js', '/graph.js', '/efficiency.js', '/update-docker.js', '/update-apply.js', '/update-safety.js', '/update.js', '/tail.js',
  '/events.js', '/capture-feedback.js', '/events-capture.js', '/events-editfmt.js', '/paste-table.js', '/events-editor.js', '/events-list.js',
  '/events-modals.js', '/workspace-layout.js', '/events-panels.js', '/events-workflow.js', '/events-selection.js', '/events-settings.js',
  '/events-status.js', '/access-hint.js', '/access-guide.js', '/mobile-entry.js', '/url-state.js', '/events-toolbar.js', '/panel-tabs.js', '/ai-rewrite.js',
  '/smart-views.js', '/smart-views-table.js', '/smart-view-editor.js', '/events-smart.js', '/ai-models.js', '/ai-personal.js', '/ai-test.js', '/ai-admin-limits.js', '/ai-agent.js', '/agent-stream.js',
  '/reading-preferences.js', '/reading-state.js', '/reading-ui.js',
  '/history-diff.js', '/history.js', '/ai-exclusion.js', '/ai-instructions.js', '/ai-schedules.js', '/instance-backup.js',
];

// SW 里的异常默认只进 devtools，很容易被漏看；这里显式打出来，便于排查。
self.addEventListener('unhandledrejection', (e) => {
  const r = e.reason;
  console.error('[sw] 未处理的 Promise 拒绝：', (r && r.message) || r);
});

self.addEventListener('install', (e) => {
  e.waitUntil((async () => {
    const c = await caches.open(CACHE);
    // 逐个抓取，而不是 addAll：addAll 是「全有全无」，17 个资源里任何一个抖动
    // 都会让整个 install 失败 → 缓存永远建不起来 → 断网/上游抖动时无兜底可用。
    // 这里允许个别失败，先把能拿到的存下来，保证兜底至少有料。
    await Promise.all(ASSETS.map(async (u) => {
      try {
        const res = await fetch(u, { cache: 'reload' }); // 绕过 HTTP 缓存，拿最新副本
        if (res.ok) await c.put(u, res);
      } catch (err) { /* 单个资源失败不影响整体安装 */ }
    }));
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

// 兜底查找：同源同路径即可命中（忽略查询串），避免 ?v=xxx 之类导致缓存查不到
async function fromCache(req) {
  const c = await caches.open(CACHE);
  return (await c.match(req, { ignoreSearch: true })) || null;
}

async function handle(req) {
  const isNav = req.mode === 'navigate';
  let netRes = null;
  try {
    netRes = await fetch(req);
  } catch (err) {
    netRes = null; // 真断网 / 请求被浏览器打断
  }

  if (netRes && netRes.ok) {
    // v42：导航响应也回写 —— 旧版「永不回写」让离线兜底一直开 install 时的旧壳；
    // 版本串随每次改动递增（activate 清旧缓存），回写只会让壳更接近最新。
    const copy = netRes.clone();
    caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => {});
    return netRes;
  }

  if (netRes) {
    // 非 2xx：上游/代理的错误响应（多半是 HTML 错误页）。绝不能交给 <link>/<script>。
    console.warn('[sw] 上游返回 ' + netRes.status + '，改用缓存兜底：' + new URL(req.url).pathname);
  }

  const hit = await fromCache(req);
  if (hit) return hit;

  if (netRes) return netRes; // 缓存也没有：把真实错误如实交出（比用 HTML 冒充更诚实）

  if (isNav) {
    const shell = await caches.match('/index.html');
    if (shell) return shell;
  }
  return Response.error();
}

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (!url.protocol.startsWith('http')) return; // 扩展等 chrome-extension 请求不拦截不缓存
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/attachments')) return;
  if (e.request.method !== 'GET') return;
  e.respondWith(handle(e.request));
});
