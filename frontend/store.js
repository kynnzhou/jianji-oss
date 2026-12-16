/* =========================================================================
 * 简记 · store.js
 * 数据层：state、增量保存脏标记与 save()、查询与标签工具
 *
 * 2026-08-22 审计后由单文件 app.js（2488 行）按域拆分而来。
 * ⚠️ 这些文件是普通 <script>（非 ES module），共享同一个全局作用域，
 *    **加载顺序有依赖**，唯一权威顺序见 index.html 的 <script> 序列。
 *    前端 node 测试也从 index.html 解析该顺序，避免两处走偏。
 * ========================================================================= */
'use strict';

/* ------------------------- 数据层（localStorage） ------------------------- */
const STORAGE_KEY = 'jianji.notes.v1';
const RECOVERY_KEY = 'jianji.pending.v1';
// 草稿按「用户 + 标签页」隔离。令牌放 sessionStorage：同一标签刷新/重开稳定，跨标签天然不同。
// 过去只按用户分键，B 标签保存成功（dirty 变空）会 removeItem 整块抹掉 A 标签尚未发送的草稿。
const TAB_TOKEN_KEY = 'jianji.tabToken';
const RECOVERY_STALE_MS = 24 * 3600 * 1000;   // 收养来的陈旧副本超过一天才顺手清掉
// 第六轮 I1：保存状态机（saved/dirty/saving/error）→ 编辑器徽标消费
let saveStatus = 'saved';
let lastSaveSuccessAt = 0;
function emitSaveState(st) {
  saveStatus = st;
  document.dispatchEvent(new CustomEvent('jianji-savestate', { detail: st }));
}

function emitSaveBatch(ids, status, local) {
  const list = [...new Set((ids || []).filter(Boolean))];
  if (!list.length) return;
  document.dispatchEvent(new CustomEvent('jianji-savebatch', {
    detail: { ids: list, status, local: local === true },
  }));
}

let currentUser = loadSession();

function defaultState() {
  const now = Date.now();
  const nb = { id: uid(), name: '默认笔记本', createdAt: now };
  const welcome = {
    id: uid(),
    notebookId: nb.id,
    title: '欢迎使用简记 👋',
    titleEdited: true,
    tags: ['示例', 'Markdown'],
    content: [
      '# 欢迎使用简记',
      '',
      '先记下一条内容，再按需要整理。你的笔记会自动保存，并在其他设备打开简记时同步。',
      '',
      '## 先试三个入口',
      '',
      '- **快速记录**：在左侧输入内容，按 `Ctrl+Enter` 保存',
      '- **导入旧资料**：账号中心支持 Markdown、DOCX、HTML、PDF、Notion、Obsidian 和 Evernote',
      '- **找到内容**：全文搜索、标签、日历和关系图谱都可以直达笔记',
      '',
      '## 常用操作',
      '',
      '- 点击左下角的命令面板按钮，搜索笔记、笔记本或执行操作',
      '- 点击左下角同步状态，查看已同步、待同步或保存失败的明细',
      '- 删除的笔记保留在回收站 30 天，误删后可以立即撤销',
      '- 在正文中粘贴截图或拖入文件，简记会上传并插入 Markdown',
      '',
      '## AI、语音速记与 OCR',
      '',
      '这些能力由管理员统一配置。未配置时，入口会保留并给出明确指引，不会让功能静默消失。',
      '',
      'AI 问答会检索相关笔记作为上下文；语音速记可以把录音转成文字；图片 OCR 可以让截图中的文字也被搜索到。',
      '',
      '## 编辑与整理',
      '',
      '- 编辑器支持 Markdown、任务清单、表格、代码块、内链和附件',
      '- 输入标签后按 **回车** 或 **逗号** 确认，点击左侧标签即可筛选',
      '- 每次保存自动保留历史版本，每篇最多 20 版',
      '',
      '## 快捷键',
      '',
      '- `Ctrl+S` 保存',
      '- `Ctrl+P` 打开命令面板',
      '- `Ctrl+/` 查看全部快捷键',
      '- `Ctrl+Shift+F` 进入或退出专注模式',
      '',
      '> 所有内容保存在你的简记服务器中。需要迁移时，可在账号中心导出完整数据。',
    ].join('\n'),
    createdAt: now,
    updatedAt: now,
  };
  return { notebooks: [nb], notes: [welcome] };
}

// 服务器下发/内存中的笔记状态 → 规范化（空/损坏回退默认）
function normalizeState(data) {
  if (data && Array.isArray(data.notebooks) && data.notebooks.length && Array.isArray(data.notes)) {
    // 兼容旧版本数据：补齐 tags 字段
    for (const n of data.notes) {
      if (!Array.isArray(n.tags)) n.tags = [];
    }
    return data;
  }
  return defaultState();
}

// 服务器 API 化后：state 由登录响应/恢复会话时赋值到内存，这里只做规范化兜底。
// ⚠️ 只能在 state 已初始化之后调用（登录后 users.js、拉取笔记后 render.js）。
function loadState() {
  if (!currentUser) return defaultState(); // 未登录：不加载任何用户数据
  // 注意：此处读取的 `state` 必须已完成初始化。启动阶段（见下方 let state = ...）
  // 读它会命中 let 的暂时性死区，直接抛 ReferenceError 并中断整个 store.js ——
  // 于是 state/currentNotebookId/viewMode 全都没定义，后续脚本连锁报错、页面渲染不出来。
  return normalizeState(state);
}

// 启动：此时还没有任何服务端数据，可达分支就是 defaultState()；
// 真实数据由登录（users.js:426）/恢复会话（users.js:548）覆盖。
let state = defaultState();
let currentNotebookId = state.notebooks[0].id;
let currentNoteId = null;
let viewMode = (window.matchMedia && window.matchMedia('(max-width: 1100px)').matches) ? 'edit' : 'split';
let searchQuery = '';
let searchHits = null;   // 阶段一：服务端全文搜索结果（非 null 时中栏显示命中列表；null = 本地过滤模式）
let searchDegradeWarned = false; // 服务端搜索降级提示只随「进入降级态」发一次，不随击键刷屏（审计 F3）
let searchScope = 'all'; // 第十六轮：统一搜索范围（all/title/body/tag）
let activeTag = null;    // 当前标签筛选（null = 未筛选）
let showAllNotes = false; // 全部笔记视图（true 时中栏列出所有笔记本的笔记）
// 阶段3：中栏视图（list/timeline/calendar）+ 快速捕获记忆 + 日历视图状态
let midView = (['list', 'timeline', 'calendar'].indexOf(localStorage.getItem('jianji.midView')) >= 0)
  ? localStorage.getItem('jianji.midView') : 'list';
let qcNotebookId = '';      // 快速捕获最近使用的笔记本（空 = 跟随当前笔记本）
let calYear = 0, calMonth = 0, calSelected = ''; // 日历视图：当前年月与选中日（YYYY-MM-DD，空 = 未选）
let calDataCache = null, calDataAt = 0;          // /api/stats/daily 的 days 缓存（60s）
let saveTimer = null;
let listTimer = null;
let toastTimer = null;
let previewTimer = null; // 预览渲染节流（events.js schedulePreviewRender）
let searchTimer = null;   // 全文搜索防抖
let serverSearchSeq = 0;  // 搜索请求序号：防慢请求乱序回写旧结果

// 清空搜索（切笔记本/标签/全部笔记时调用）：同步内存状态与输入框
function resetSearch() {
  searchQuery = '';
  searchHits = null;
  searchScope = 'all';
  serverSearchSeq++;  // 使在途搜索请求的结果作废
  const inp = $('#searchInput');
  if (inp) inp.value = '';
  const scopes = $('#searchScopes');
  if (scopes) {
    scopes.hidden = true;
    scopes.querySelectorAll('[data-search-scope]').forEach(b => b.classList.toggle('on', b.dataset.searchScope === 'all'));
  }
}

/* ---------- 增量保存：脏标记跟踪 ----------
 * 2026-08-22 审计后改造。此前 save() 把整个 state 用 PUT /api/notes 全量覆盖，
 * 服务端先删后插 —— 两台设备各改各的笔记时，后到的请求会把另一台的全部改动抹掉；
 * 前端 state 万一变空，一次 PUT 就清库。
 * 现在只上传「改过的条目」+「显式删除的 id」，服务端不再从缺失推断删除。
 */
const dirty = {
  notes: new Set(),
  notebooks: new Set(),
  delNotes: new Set(),
  delNoteVersions: new Map(),
  delNotebooks: new Set(),
};
let savingBody = null;
let saveEpoch = 0; // 切换/重新登录后，旧会话的在途响应不能改写新会话草稿
let recoveryTimer = null;
let recoveryWarningShown = false;

function markNote(id) {
  if (!id) return;
  dirty.delNotes.delete(id); // 又被改回来了：撤销删除意图
  dirty.delNoteVersions.delete(id);
  if (saveStatus !== 'saving') emitSaveState('dirty');
  dirty.notes.add(id);
  scheduleRecovery();
}
function markNotebook(id) {
  if (!id) return;
  if (saveStatus !== 'saving') emitSaveState('dirty');
  dirty.delNotebooks.delete(id);
  dirty.notebooks.add(id);
  scheduleRecovery();
}
function markNoteDeleted(id, version) {
  if (!id) return;
  if (saveStatus !== 'saving') emitSaveState('dirty');
  dirty.notes.delete(id); // 已删除就不必再 upsert
  dirty.delNotes.add(id);
  const expected = confirmedNoteVersions.get(id) ?? version;
  if (Number.isSafeInteger(expected)) dirty.delNoteVersions.set(id, expected);
  else dirty.delNoteVersions.delete(id);
  scheduleRecovery();
}
function markNotebookDeleted(id) {
  if (!id) return;
  if (saveStatus !== 'saving') emitSaveState('dirty');
  dirty.notebooks.delete(id);
  dirty.delNotebooks.add(id);
  scheduleRecovery();
}
function markAllDirty() {
  // 用于「服务端还没有任何数据」的首次落盘（如新账号的欢迎笔记）
  for (const nb of state.notebooks) markNotebook(nb.id);
  for (const n of state.notes) markNote(n.id);
}
function clearDirty() {
  dirty.notes.clear();
  dirty.notebooks.clear();
  dirty.delNotes.clear();
  dirty.delNoteVersions.clear();
  dirty.delNotebooks.clear();
}
function hasPendingChanges() {
  return !!(dirty.notes.size || dirty.notebooks.size || dirty.delNotes.size || dirty.delNotebooks.size);
}

function notebookById(id) { return state.notebooks.find(n => n.id === id) || null; }
function noteById(id) { return state.notes.find(n => n.id === id) || null; }
// 列表排序单一数据源（第二批）：置顶优先，其余按 updatedAt 倒序。
// 时间轴/日历是纯时间视图，不走这里。
function sortNotes(list) {
  return list.slice().sort((a, b) => (Boolean(b.pinned) - Boolean(a.pinned)) || (b.updatedAt - a.updatedAt));
}
function notesOf(nbId) {
  return sortNotes(state.notes.filter(n => n.notebookId === nbId));
}
function allNotesSorted() {
  return sortNotes(state.notes);
}
function currentNotebook() { return notebookById(currentNotebookId); }
function currentNote() { return currentNoteId ? noteById(currentNoteId) : null; }

// 从正文第一行推导标题
function deriveTitle(content) {
  const first = String(content || '').split('\n').map(l => l.trim())
    .find(l => l && !/^(```|>|---|\*\*\*|___)$/.test(l)) || '';
  const t = first
    .replace(/^#{1,6}\s+/, '')
    .replace(/^[-*+]\s+/, '')
    .replace(/^>\s?/, '')
    .replace(/^\[[ xX]\]\s*/, '');
  const plain = t.replace(/[*_`~\[\]#|()]/g, '').trim();
  return plain.slice(0, 40) || '无标题笔记';
}

function noteSnippet(note) {
  const lines = String(note.content || '').split('\n').map(l => l.trim()).filter(l => l);
  const s = lines[1] || lines[0] || '';
  return s.replace(/^#{1,6}\s+/, '').slice(0, 60);
}

/* ------------------------- 标签工具 ------------------------- */
// 根据标签名生成稳定色相，用于徽章 / 圆点配色
function tagHue(tag) {
  let h = 0;
  for (let i = 0; i < tag.length; i++) h = (h * 31 + tag.charCodeAt(i)) % 360;
  return h;
}

// 聚合全部笔记的标签及出现次数，按次数降序、名称升序排列（阶段二：含正文行内 #标签）
function allTags() {
  const map = new Map();
  for (const n of state.notes) {
    for (const t of noteTags(n)) {
      map.set(t, (map.get(t) || 0) + 1);
    }
  }
  return Array.from(map.entries()).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'zh'));
}

// 若当前筛选的标签已不存在，自动清除筛选（阶段二：前缀语义，父标签在有子标签时保留）
function normalizeActiveTag() {
  if (activeTag && !state.notes.some(n => noteTags(n).some(t => tagMatches(t, activeTag)))) {
    activeTag = null;
  }
}

/* ------------------------- 行内标签（阶段二）：正文里的 #标签，支持 #父/子 ------------------------- */
// 行内标签正则：# 前须是行首/空白/常见标点，标签体不含空白与 #
const INLINE_TAG_RE = /(?:^|[\s（(<\[{，。；！？,;!?])#([^\s#。，；！？,;!?（）()\[\]{}"'“”]+)/g;

function inlineTagsOf(content) {
  const out = [];
  const s = String(content || '');
  let m;
  INLINE_TAG_RE.lastIndex = 0;
  while ((m = INLINE_TAG_RE.exec(s))) {
    let t = m[1].replace(/[）)】}。.,，;；!！?？]+$/, '');
    if (t && out.indexOf(t) < 0) out.push(t);
  }
  return out;
}

// 从正文中移除一个完全匹配的行内 #标签，同时尽量保留标签后的标点。
// 标签分组采用精确删除：删除 #工作 不会连带删除 #工作/项目。
function stripInlineTag(content, tag) {
  const source = String(content || '');
  INLINE_TAG_RE.lastIndex = 0;
  return source.replace(INLINE_TAG_RE, (match, rawTag, offset) => {
    const normalized = rawTag.replace(/[）)】}。.,，;；!！?？]+$/, '');
    if (normalized !== tag) return match;
    const prefixLength = match.length - rawTag.length - 1; // 去掉 # 与标签正文后，剩余的是前导边界
    const prefix = match.slice(0, Math.max(0, prefixLength));
    const trailingPunctuation = rawTag.slice(normalized.length);
    const next = source[offset + match.length] || '';
    // “正文 #标签 正文”删除后只保留一侧空格，避免产生连续空格。
    if (/^\s$/.test(prefix) && (!next || /\s/.test(next))) return trailingPunctuation;
    return prefix + trailingPunctuation;
  });
}

// 笔记的全量标签 = tags 字段 + 正文行内标签（行内标签只参与展示/检索，不回写 tags 字段）
function noteTags(note) {
  if (!note) return [];
  const t = (note.tags || []).slice();
  for (const it of inlineTagsOf(note.content)) {
    if (t.indexOf(it) < 0) t.push(it);
  }
  return t;
}

// 标签筛选命中：相等或为其父级（点 #工作 时 #工作/项目 一起命中）
function tagMatches(noteTag, active) {
  return noteTag === active || (active && noteTag.slice(0, active.length + 1) === active + '/');
}
