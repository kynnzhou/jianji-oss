/* 简记 · 效率批（2026-09-20）：标签自动补全 / 保存的筛选 / 命令面板 / SSE 实时刷新
 *
 * 与其他文件一致是普通 <script> 顶层作用域（index.html 在 events.js 之后加载）。
 * 跨文件直接使用 store.js / render.js / events.js / api.js 的顶层符号
 * （state、searchQuery、activeTag、midView、renderAll、openNote、allTags、apiFetch…），
 * 这些是全局词法绑定，本文件内按名可见；本文件自带的顶层函数（cmdkOpen 等）
 * 也会被 events.js 的快捷键处理器在**调用时**解析到，加载顺序因此无关紧要。
 */
'use strict';

/* ==================== ① #标签自动补全（编辑器 + 快速捕获共用） ====================
 * Round35 B1：触发源抽象成 src {el, getText, pos, hasSel, caret, apply} ——
 * 快速捕获 textarea 与 JJEd 编辑面（CM6/后备）共用同一套浮层与键盘导航。 */

let tagAcBox = null;      // 补全浮层（动态建，body 直挂）
let tagAcItems = [];      // 候选标签
let tagAcActive = 0;      // 当前高亮项
let tagAcSrc = null;      // 触发源（textarea 壳或 JJEd 门面壳）
let tagAcHostEl = null;   // 触发元素（点击外部关闭判定用）
let tagAcFrom = 0;        // '#' 字符在文本中的位置

function tagAcClose() {
  if (tagAcBox) { tagAcBox.remove(); tagAcBox = null; }
  tagAcItems = []; tagAcActive = 0; tagAcSrc = null; tagAcHostEl = null;
}

// 光标前文本是否是「#标签片段」：# 前须行首/空白，片段不含空白与 #（与后端行内标签语义对齐）
function tagAcDetectVal(text, pos, hasSel) {
  if (hasSel) return null; // 有选区时不补全
  const m = String(text).slice(0, pos).match(/(?:^|[\s（(<\[{，。；！？,;!?])#([^\s#。，；！？,;!?（）()\[\]{}"'“”]*)$/);
  if (!m) return null;
  return { from: pos - m[1].length - 1, query: m[1] };
}

// —— 触发源两壳 ——
function tagAcTaSrc(ta) {
  return {
    el: ta,
    getText: () => ta.value,
    pos: () => ta.selectionStart,
    hasSel: () => ta.selectionStart !== ta.selectionEnd,
    caret: () => measureCaretXY(ta, ta.selectionStart),
    apply(from, to, str, caret) {
      // 第六轮 I6：走 execCommand 保留原生撤销栈
      ta.focus();
      ta.setSelectionRange(from, to);
      let ok = false;
      try { ok = document.execCommand('insertText', false, str); } catch (e) {}
      if (!ok) ta.value = ta.value.slice(0, from) + str + ta.value.slice(to);
      ta.setSelectionRange(caret, caret);
      ta.dispatchEvent(new Event('input', { bubbles: true }));
      ta.focus();
    },
  };
}
function tagAcEditorSrc() {
  if (!JJEd.has()) return null;
  return {
    el: document.getElementById('edMount'),
    getText: () => JJEd.getText(),
    pos: () => JJEd.getSel().start,
    hasSel: () => JJEd.getSel().start !== JJEd.getSel().end,
    caret() {
      const c = JJEd.caretRect(JJEd.getSel().start);
      return c ? { x: c.left, y: c.top } : { x: 8, y: 8 };
    },
    apply(from, to, str, caret) {
      JJEd.replaceRange(from, to, str, caret, caret);
    },
  };
}

// 编辑面入口（handleEditorDocChange 每次内容变化调用）
function tagAcOpenEditor() {
  const src = tagAcEditorSrc();
  if (src) tagAcOpen(src); else tagAcClose();
}

function tagAcOpenFor(ta) { tagAcOpen(tagAcTaSrc(ta)); }

function tagAcOpen(src) {
  const hit = tagAcDetectVal(src.getText(), src.pos(), src.hasSel());
  if (!hit) { tagAcClose(); return; }
  const q = hit.query.toLowerCase();
  const matches = allTags().map(t => t[0])
    .filter(t => t.toLowerCase() !== q && t.toLowerCase().includes(q))
    .slice(0, 8); // allTags 已按使用频次排序，取前 8 个就够
  if (!matches.length) { tagAcClose(); return; }
  tagAcSrc = src; tagAcHostEl = src.el; tagAcFrom = hit.from; tagAcItems = matches; tagAcActive = 0;
  if (!tagAcBox) {
    tagAcBox = document.createElement('div');
    tagAcBox.className = 'tag-ac';
    tagAcBox.addEventListener('mousedown', (e) => {
      const b = e.target.closest('button');
      if (b) { e.preventDefault(); tagAcActive = Number(b.dataset.i); tagAcApply(); }
    });
    document.body.appendChild(tagAcBox);
  }
  tagAcBox.innerHTML = '';
  matches.forEach((t, i) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.dataset.i = i;
    // 第八轮（2026-09-21）方案 A：写入色相变量供 .tag-ac button::before 画彩点（与列表标签同源）
    b.style.setProperty('--th', tagHue(t));
    if (i === tagAcActive) b.classList.add('on');
    b.textContent = '#' + t;
    tagAcBox.appendChild(b);
  });
  const p = src.caret();
  tagAcBox.style.left = Math.max(8, p.x) + 'px';
  tagAcBox.style.top = (p.y + 4) + 'px';
  tagAcBox.style.visibility = 'visible';
}

function tagAcMove(dir) {
  if (!tagAcBox) return;
  tagAcActive = (tagAcActive + dir + tagAcItems.length) % tagAcItems.length;
  tagAcBox.querySelectorAll('button').forEach((b, i) => b.classList.toggle('on', i === tagAcActive));
}

// 补全：把「#片段」替换成「#完整标签 」（写入与事件派发由触发源自己完成）
function tagAcApply() {
  const src = tagAcSrc, tag = tagAcItems[tagAcActive];
  if (!src || !tag) { tagAcClose(); return; }
  const pos = src.pos();
  const np = tagAcFrom + tag.length + 2;
  tagAcClose();
  src.apply(tagAcFrom, pos, '#' + tag + ' ', np);
}

/* ==================== ② 保存的筛选 / 智能视图（localStorage） ==================== */

const SAVED_FILTER_KEY = 'jianji.savedFilters.v1';

function savedFilterList() {
  try {
    const key = userStorageKey(SAVED_FILTER_KEY);
    let raw = localStorage.getItem(key);
    if (currentUser && !raw) {
      raw = localStorage.getItem(SAVED_FILTER_KEY);
      if (raw) {
        localStorage.setItem(key, raw);
        localStorage.removeItem(SAVED_FILTER_KEY);
      }
    }
    return JSON.parse(raw) || [];
  }
  catch (e) { return []; }
}
function savedFilterStore(list) {
  try {
    localStorage.setItem(userStorageKey(SAVED_FILTER_KEY), JSON.stringify(list));
    return true;
  } catch (e) {
    toast('快捷筛选保存失败，请检查浏览器存储空间');
    return false;
  }
}

// 是否处于「值得保存」的筛选态（有搜索词或标签筛选；笔记本属于随时会变的环境，不作为条件）
function savedFilterActive() {
  return !!(searchQuery.trim() || activeTag);
}

function savedFilterRender() {
  const sec = $('#savedSection'), list = $('#savedList'), btn = $('#btnSaveFilter');
  if (!sec || !list || !btn) return;
  const items = savedFilterList();
  sec.hidden = !items.length && !savedFilterActive(); // 空且无可存时整节隐藏，不占侧栏
  btn.hidden = !savedFilterActive();
  list.innerHTML = '';
  items.forEach(f => {
    const row = document.createElement('div');
    row.className = 'sf-row';
    const main = document.createElement('button');
    main.type = 'button';
    main.className = 'sf-main';
    main.title = [f.q && '搜索 ' + f.q, f.tag && '#' + f.tag, f.view && '视图 ' + f.view]
      .filter(Boolean).join(' · ') || '无附加条件';
    main.textContent = f.name;
    main.addEventListener('click', () => savedFilterApply(f));
    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'sf-del';
    del.title = '删除该快捷筛选';
    del.innerHTML = '<svg class="ic ic-in"><use href="#i-x"/></svg>';
    del.setAttribute('aria-label', '删除 ' + f.name);
    del.addEventListener('click', (e) => {
      e.stopPropagation();
      if (savedFilterStore(savedFilterList().filter(x => x.id !== f.id))) savedFilterRender();
    });
    row.appendChild(main); row.appendChild(del);
    list.appendChild(row);
  });
  if (!items.length) {
    const hint = document.createElement('div');
    hint.className = 'tags-empty';
    hint.textContent = '筛选笔记后点右上角 + 保存';
    list.appendChild(hint);
  }
}

function savedFilterSaveCurrent() {
  if (!savedFilterActive()) return;
  const nbName = (notebookById(currentNotebookId) || {}).name || '';
  const prefill = searchQuery.trim() || activeTag || nbName || '我的筛选';
  uiPrompt({
    title: '保存快捷筛选',
    message: '把当前的搜索词、标签、笔记本与视图存成一条侧栏快捷方式。',
    value: prefill,
    label: '名称',
    confirmText: '保存',
  }).then(name => {
    name = String(name || '').trim();
    if (!name) return;
    const list = savedFilterList().filter(x => x.name !== name); // 同名覆盖
    list.push({
      id: Date.now().toString(36), name,
      q: searchQuery.trim(), tag: activeTag || '',
      nb: currentNotebookId || '', view: midView || 'list',
    });
    if (!savedFilterStore(list)) return;
    savedFilterRender();
    toast('已保存快捷筛选「' + name + '」');
  }).catch(() => {});
}

function savedFilterApply(f) {
  // 笔记本已不存在则留在当前笔记本；标签/视图同理做兜底
  if (f.nb && notebookById(f.nb)) currentNotebookId = f.nb;
  showAllNotes = false;
  activeTag = f.tag || null;
  midView = ['list', 'timeline', 'calendar'].indexOf(f.view) >= 0 ? f.view : 'list';
  calSelected = '';
  const si = $('#searchInput');
  si.value = f.q || '';
  si.dispatchEvent(new Event('input', { bubbles: true })); // 走既有搜索链路（防抖服务端检索/清空路径）
  activeTag = f.tag || null; // 搜索链路可能重置标签态，回写保证 #标签 单独筛选也生效
  renderTags();
  renderNotebooks();
  renderNotes();
  savedFilterRender();
  showMobilePane('mid');
}

function savedFilterSwitchView(v) {
  midView = v;
  if (searchQuery.trim() || activeTag) { activeTag = null; resetSearch(); }
  calSelected = '';
  renderTags();
  renderNotebooks();
  renderNotes();
}

/* ==================== ③ 命令面板（Ctrl+P） ==================== */

// —— 最近打开（Round28 W1 三合一）：openNote 时记录，空查询时优先展示
const RECENT_NOTES_KEY = 'jianji.recentNotes.v1';

function recentNoteIds() {
  try { return JSON.parse(localStorage.getItem(userStorageKey(RECENT_NOTES_KEY))) || []; }
  catch (e) { return []; }
}

function recordRecentNote(id) {
  if (!id) return;
  try {
    const list = recentNoteIds().filter(x => x !== id);
    list.unshift(id);
    localStorage.setItem(userStorageKey(RECENT_NOTES_KEY), JSON.stringify(list.slice(0, 12)));
  } catch (e) { /* 隐私模式等存储不可写时静默 */ }
}

function cmdkOpen() {
  const modal = $('#cmdkModal'), input = $('#cmdkInput');
  if (!modal || !input) return;
  modal.hidden = false;
  input.value = '';
  cmdkRender('');
  input.focus();
}
function cmdkClose() { const m = $('#cmdkModal'); if (m) m.hidden = true; }

function cmdkBuildItems() {
  // Round28 W1：最近打开置顶（按记录序，最多 12 条，失效 id 自动过滤）
  const recents = recentNoteIds().map(id => noteById(id)).filter(Boolean).map(n => ({
    group: '最近打开', ic: 'i-clock', label: n.title || '无标题',
    sub: relativeTime(n.updatedAt),
    run: () => openNote(n.id),
  }));
  const actions = [
    { group: '操作', label: '新建笔记', run: () => $('#btnAddNote').click() },
    { group: '操作', label: '快速捕获（聚焦输入框）', run: () => { const t = $('#qcText'); if (t) { t.focus(); t.scrollIntoView({ block: 'nearest' }); } } },
    { group: '操作', label: '今日笔记', run: () => openOrCreateDailyNote() },
    { group: '操作', label: '保存全部（Ctrl+S）', run: () => save() },
    { group: '操作', label: '专注模式 开/关（Ctrl+Shift+F）', run: () => setFocusMode(!$('#app').classList.contains('focus-mode')) },
    { group: '操作', label: '中文标点 → 英文标点（跳过代码/链接）', run: () => convertEditorPunctuation('to-en') },
    { group: '操作', label: '英文标点 → 中文标点（跳过代码/链接）', run: () => convertEditorPunctuation('to-zh') },
    { group: '操作', label: '切换深色 / 浅色主题', run: () => $('#btnTheme').click() },
    { group: '操作', label: '视图：列表', run: () => savedFilterSwitchView('list') },
    { group: '操作', label: '视图：时间轴', run: () => savedFilterSwitchView('timeline') },
    { group: '操作', label: '视图：日历', run: () => savedFilterSwitchView('calendar') },
    { group: '操作', label: '打开模板弹窗', run: () => { const b = document.querySelector('#editorToolbar [data-cmd="template"]'); if (b) b.click(); } },
    { group: '操作', label: '打开回收站', run: () => openTrashModal() },
    { group: '操作', label: 'AI 设置', run: () => $('#btnChatSettings').click() },
    { group: '操作', label: '设置中心 / 导出数据', run: () => $('#btnUserManage').click() },
    { group: '操作', label: '导入与迁移', run: () => openImportCenter() },
    { group: '操作', label: '快捷键帮助（Ctrl+/）', run: openHelpPanel },
  ];
  // 批3-④：标签直达（按出现次数取前 40，回车即切该标签筛选）
  const tags = allTags().slice(0, 40).map(t => ({
    group: '标签', ic: 'i-tag', label: '#' + t[0] + '（' + t[1] + '）',
    run: () => { setActiveTag(t[0]); cmdkClose(); },
  }));
  const filters = savedFilterList().map(f => ({
    group: '快捷筛选', ic: 'i-chevron-right', label: f.name,
    run: () => savedFilterApply(f),
  }));
  const notebooks = state.notebooks.map(nb => ({
    group: '笔记本', label: nb.name,
    run: () => {
      currentNotebookId = nb.id; showAllNotes = false; resetSearch();
      renderNotebooks(); renderNotes();
      showMobilePane('mid');
    },
  }));
  const notes = state.notes.slice().sort((a, b) => b.updatedAt - a.updatedAt).slice(0, 120).map(n => ({
    group: '笔记', label: n.title || '无标题',
    sub: (notebookById(n.notebookId) || {}).name || '',
    run: () => openNote(n.id),
  }));
  // Round28 W1 三合一：显示优先级 笔记→标签→笔记本→快捷筛选→操作（命令面板「找东西优先」），
  // 最近打开由 cmdkRender 在空查询时单独置顶
  return recents.concat(notes, tags, notebooks, filters, actions);
}

// 有输入时按组限额（总上限仍 30）：命中往往扎堆笔记组，不限额会挤掉后面所有组
function _cmdkGroup(all, group, cap) {
  return all.filter(it => it.group === group).slice(0, cap);
}

// Round28 W1：命中片段高亮（先 esc 再插 mark，无注入面；只标第一处即可扫读定位）
function _cmdkHighlight(label, query) {
  const low = label.toLowerCase();
  const i = query ? low.indexOf(query) : -1;
  if (i < 0) return esc(label);
  return esc(label.slice(0, i)) + '<mark class="cmdk-mark">' + esc(label.slice(i, i + query.length)) + '</mark>' + esc(label.slice(i + query.length));
}

function cmdkRender(q) {
  const list = $('#cmdkList');
  if (!list) return;
  const query = q.trim().toLowerCase();
  const all = cmdkBuildItems();
  let hits;
  if (query) {
    const pool = all.filter(it => it.label.toLowerCase().includes(query) || (it.sub || '').toLowerCase().includes(query));
    hits = _cmdkGroup(pool, '笔记', 12)
      .concat(_cmdkGroup(pool, '标签', 6))
      .concat(_cmdkGroup(pool, '笔记本', 6))
      .concat(_cmdkGroup(pool, '快捷筛选', 6))
      .concat(_cmdkGroup(pool, '操作', 8));
  } else {
    // 空查询：最近打开前 5 + 全部操作 + 最近笔记 8 篇（面板即「接着上次干」的起点）
    hits = _cmdkGroup(all, '最近打开', 5)
      .concat(_cmdkGroup(all, '操作', 99))
      .concat(_cmdkGroup(all, '笔记', 8));
  }
  const shown = hits.slice(0, 30);
  const cnt = $('#cmdkCount');
  if (cnt) cnt.textContent = '共 ' + shown.length + ' 项';
  if (!shown.length) {
    list.innerHTML = '<div class="cmdk-empty">没有匹配项</div>';
    return;
  }
  list.innerHTML = '';
  let lastGroup = '', idx = 0;
  shown.forEach(it => {
    if (it.group !== lastGroup) {
      lastGroup = it.group;
      const h = document.createElement('div');
      h.className = 'cmdk-group';
      h.textContent = it.group;
      list.appendChild(h);
    }
    const row = document.createElement('button');
    row.type = 'button';
    row.className = 'cmdk-item' + (idx === 0 ? ' on' : '');
    row.dataset.idx = idx;
    const name = document.createElement('span');
    if (query) name.innerHTML = _cmdkHighlight(it.label, query);
    else name.textContent = it.label;
    // 第十一轮 P2：快捷筛选条目带的 chevron 图标（label 走 textContent，图标只能后插；
    // ic 值仅本文件内部固定值，非用户输入）
    if (it.ic) name.insertAdjacentHTML('afterbegin', '<svg class="ic ic-in"><use href="#' + it.ic + '"/></svg> ');
    row.appendChild(name);
    if (it.sub) {
      const s = document.createElement('span');
      s.className = 'cmdk-sub';
      s.textContent = it.sub;
      row.appendChild(s);
    }
    row.addEventListener('click', () => { cmdkClose(); it.run(); });
    list.appendChild(row);
    idx++;
  });
  list._items = shown;
}

function cmdkMove(dir) {
  const list = $('#cmdkList');
  if (!list || !list._items || !list._items.length) return;
  const rows = [...list.querySelectorAll('.cmdk-item')];
  let cur = rows.findIndex(r => r.classList.contains('on'));
  cur = (cur + dir + rows.length) % rows.length;
  rows.forEach((r, i) => r.classList.toggle('on', i === cur));
  rows[cur].scrollIntoView({ block: 'nearest' });
}

function cmdkRunActive() {
  const list = $('#cmdkList');
  const row = list && list.querySelector('.cmdk-item.on');
  if (row) row.click();
}

/* ==================== ④ SSE 跨设备实时刷新 ==================== */

let liveSrc = null;      // EventSource（null = 未连接）
let liveLastV = 0;       // 服务端最近告知的数据版本
let liveTimer = null;    // 刷新防抖
let liveLastRefreshAt = 0;  // 第四轮：上次全量刷新时刻（最小间隔节流）
let livePending = false;    // 第四轮：标签页不可见时挂起的刷新
let liveSyncError = false;  // liveRefresh 拉全量失败标记 → 同步指示器 error 态（connUpdate 消费）

function liveStart() {
  if (liveSrc || !currentUser) return;
  try {
    // M1：同源后 EventSource 自动携带 HttpOnly cookie——令牌不再进 URL（审计债清账）
    liveSrc = new EventSource(API_BASE + '/api/events');
  } catch (e) { return; }
  liveSrc.onmessage = (ev) => {
    try {
      const d = JSON.parse(ev.data);
      liveOnVersion(d.v);
    } catch (e) { /* 忽略坏帧 */ }
  };
  liveSrc.onopen = () => {
    liveSyncError = false; // 通道恢复：旧的拉取失败不再成立，等下次事件自然刷新
    connUpdate();
    if (hasPendingChanges()) save();
  };
  liveSrc.onerror = () => {
    connUpdate();
    if (!currentUser) { liveStop(); return; } // 已登出就别让浏览器自动重连打 401
    // readyState=2(CLOSED)：服务端 503（连接超上限）等导致永久失败——EventSource
    // 不会再自动重连，释放引用让 15s 看门狗重新发起
    if (liveSrc && liveSrc.readyState === 2) liveStop();
  };
}

function liveStop() {
  if (liveSrc) { liveSrc.close(); liveSrc = null; }
}

function liveOnVersion(v) {
  if (!liveLastV) { liveLastV = v; return; } // 首包：对齐基线，不触发刷新
  if (v === liveLastV) return;
  liveLastV = v;
  clearTimeout(liveTimer);
  liveTimer = setTimeout(liveRefresh, 1200); // 连续变更合并成一次刷新
}

// 自回声静音：本机保存成功后，sync 响应带回「这次保存造成的版本」，直接对齐基线——
// SSE 随后广播的同一版本不再触发 liveRefresh。iPhone PWA 上回声引发的全量刷新会重建
// 编辑器挤掉输入焦点，而 iOS 禁止非手势 focus 唤起键盘，键盘收了必须手动再点输入框。
function liveAlignVersion(v) {
  if (typeof v !== 'number' || !(v > 0)) return;
  if (v > liveLastV) liveLastV = v; // 只前进不回退：并发下旧响应不得倒转基线
}

function _liveFp(notes, notebooks) {
  // 数据指纹：条数 + 最新更新时间。用于判断这次刷新是否真带来了本地不知道的内容变化
  let mx = 0;
  for (const n of (notes || [])) { if ((n.updatedAt || 0) > mx) mx = n.updatedAt; }
  return (notes || []).length + ':' + (notebooks || []).length + ':' + mx;
}

async function liveRefresh() {
  // 在途保存批次已被乐观清脏（hasPendingChanges() 为 false），必须先看 saving 态，
  // 否则会拉旧快照 renderAll 把编辑器闪回旧文（2026-09-21 审计 #14）
  if (saveStatus === 'saving') { setTimeout(liveRefresh, 5000); return; }
  // 本地有未保存改动：绝不覆盖，推迟到保存完再刷
  if (hasPendingChanges()) { setTimeout(liveRefresh, 5000); return; }
  // 第四轮：标签页不可见时暂不拉取，回到前台再刷
  if (document.hidden) { livePending = true; return; }
  // 第四轮：最小间隔 20s——连续保存时其他设备不必跟着每次敲键整库拉取
  const gap = Date.now() - liveLastRefreshAt;
  if (gap < 20000) {
    clearTimeout(liveTimer);
    liveTimer = setTimeout(liveRefresh, 20000 - gap);
    return;
  }
  liveLastRefreshAt = Date.now();
  const refreshUserId = currentUser && currentUser.id;
  const view = {
    noteId: currentNoteId,
    editorFrac: JJEd.has() ? JJEd.scrollFrac() : 0,
    editorCaret: JJEd.has() ? JJEd.getSel().start : 0,
    listTop: $('#noteList') ? $('#noteList').scrollTop : 0,
    previewTop: $('#editorBody .preview') ? $('#editorBody .preview').scrollTop : 0,
  };
  try {
    const before = _liveFp(state.notes, state.notebooks);
    const snapshot = await fetchNoteSnapshot();
    if (!snapshot || !currentUser || currentUser.id !== refreshUserId) return;
    // R6 审计 P1：守卫必须与入口对称地复检——旧实现只查用户身份，await 的网络窗口内
    // 落下的键入（markNote 只改内存+置 dirty）会被旧服务端快照 renderAll 静默覆盖丢字。
    // 命中时退回本次节流时间戳：被放弃的刷新不该白耗 20s 额度。
    if (saveStatus === 'saving' || hasPendingChanges()) {
      liveLastRefreshAt = 0;
      setTimeout(liveRefresh, 5000);
      return;
    }
    // 当前笔记有未保存改动（正打字/防抖滞留）时只刷列表侧栏，绝不动编辑器——
    // renderEditor 重建 CM6 会挤掉焦点收起 iOS 键盘。注意闸门是「有脏」而非「聚焦」：
    // 光标停在编辑区但没打字时应照常全量刷新（重建后 rAF 恢复滚动位与光标，用户无感），
    // 否则安卓/他机改了这篇，PC 停在编辑区永远看不到（用户实测 2026-10-13）。
    const noteDirty = !!(currentNoteId && dirty.notes.has(currentNoteId));
    if (!applyNoteSnapshot(snapshot)) return;
    if (noteDirty) {
      renderNotebooks();
      renderTags();
      renderNotes();
      updateStorageHint();
      const list = $('#noteList');
      if (list) list.scrollTop = view.listTop; // 列表内容重建后锚回原滚动位
    } else {
      renderAll();
      requestAnimationFrame(() => {
        if (!currentUser || currentUser.id !== refreshUserId || currentNoteId !== view.noteId) return;
        if (JJEd.has()) {
          JJEd.setScrollFrac(view.editorFrac);
          JJEd.setSel(view.editorCaret, view.editorCaret);
        }
        const list = $('#noteList');
        if (list) list.scrollTop = view.listTop;
        const preview = $('#editorBody .preview');
        if (preview) preview.scrollTop = view.previewTop;
      });
    }
    // 版本号变化≠别人改了内容：自己的保存回声、同机另一标签页、后台自动摘要/OCR 落库
    // 都会 bump（2026-09-24 用户「没有其他设备也弹」）。只有指纹真的不同——本地
    // 不知道的内容变化——才提示，其余静默刷新。
    if (liveSyncError) { liveSyncError = false; connUpdate(); } // 拉到了：退出 error 态
    if (_liveFp(state.notes, state.notebooks) !== before) toastBackground('已同步其他设备的更新');
  } catch (e) {
    // 拉全量失败不能静默（红线⑩）：同步指示器进 error 态，下一个事件/手动重试再拉
    liveSyncError = true;
    connUpdate();
  }
}

let lightboxEl = null;   // 灯箱浮层（动态建，body 直挂）
let lightboxImgs = [];   // 当前笔记预览内的全部图片 src
let lightboxIdx = 0;

function lightboxOpen(srcs, idx) {
  lightboxImgs = srcs;
  lightboxIdx = idx;
  if (!lightboxEl) {
    lightboxEl = document.createElement('div');
    lightboxEl.className = 'lightbox';
    lightboxEl.innerHTML =
      '<button class="lb-btn lb-close" title="关闭 (Esc)"><svg class="ic ic-lg"><use href="#i-x"/></svg></button>' +
      '<button class="lb-btn lb-prev" title="上一张 (←)"><svg class="ic ic-lg"><use href="#i-chevron-left"/></svg></button>' +
      '<img class="lb-img" alt="图片预览">' +
      '<button class="lb-btn lb-next" title="下一张 (→)"><svg class="ic ic-lg"><use href="#i-chevron-right"/></svg></button>' +
      '<div class="lb-count"></div>';
    lightboxEl.addEventListener('click', (e) => {
      if (e.target === lightboxEl || e.target.classList.contains('lb-close')) lightboxClose();
      else if (e.target.classList.contains('lb-prev')) lightboxMove(-1);
      else if (e.target.classList.contains('lb-next')) lightboxMove(1);
    });
    document.body.appendChild(lightboxEl);
  }
  lightboxEl.hidden = false;
  lightboxShow();
}

function lightboxShow() {
  const img = lightboxEl.querySelector('.lb-img');
  img.src = lightboxImgs[lightboxIdx];
  lightboxEl.querySelector('.lb-count').textContent = (lightboxIdx + 1) + ' / ' + lightboxImgs.length;
  const many = lightboxImgs.length > 1;
  lightboxEl.querySelector('.lb-prev').style.visibility = many ? 'visible' : 'hidden';
  lightboxEl.querySelector('.lb-next').style.visibility = many ? 'visible' : 'hidden';
}

function lightboxMove(d) {
  lightboxIdx = (lightboxIdx + d + lightboxImgs.length) % lightboxImgs.length;
  lightboxShow();
}

function lightboxClose() {
  if (lightboxEl) lightboxEl.hidden = true;
  lightboxImgs = [];
}

/* ==================== 装配 ==================== */

document.addEventListener('DOMContentLoaded', () => {
  // —— 标签补全：编辑器触发在 handleEditorDocChange 里走 JJEd 门面（Round35 B1）；
  //     快速捕获 textarea 仍是 DOM input 直触
  const qc = $('#qcText');
  if (qc) qc.addEventListener('input', () => tagAcOpenFor(qc));

  // 补全键盘导航用捕获段：抢在编辑器/全局快捷键之前消费 ↑↓ Enter Tab Esc
  document.addEventListener('keydown', (e) => {
    if (lightboxEl && !lightboxEl.hidden) {
      // 灯箱打开：←/→ 翻页、Esc 关闭
      if (e.key === 'ArrowLeft') { e.preventDefault(); e.stopPropagation(); lightboxMove(-1); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); e.stopPropagation(); lightboxMove(1); }
      else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); lightboxClose(); }
      return;
    }
    if (!tagAcBox) return;
    if (e.key === 'ArrowDown') { e.preventDefault(); e.stopPropagation(); tagAcMove(1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); e.stopPropagation(); tagAcMove(-1); }
    else if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); e.stopPropagation(); tagAcApply(); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); tagAcClose(); }
  }, true);
  document.addEventListener('click', (e) => {
    if (tagAcBox && e.target !== tagAcBox && !tagAcBox.contains(e.target) && e.target !== tagAcHostEl) tagAcClose();
  });

  // —— 第四轮：预览图点击打开灯箱（同一笔记内的图片左右导航）
  document.addEventListener('click', (e) => {
    const img = e.target.closest ? e.target.closest('.preview-inner img') : null;
    if (!img) return;
    const box = img.closest('.preview-inner');
    if (!box) return;
    const srcs = [...box.querySelectorAll('img')].map(i => i.currentSrc || i.src);
    lightboxOpen(srcs, srcs.indexOf(img.currentSrc || img.src));
  });

  // —— 保存的筛选
  const saveBtn = $('#btnSaveFilter');
  if (saveBtn) saveBtn.addEventListener('click', savedFilterSaveCurrent);
  savedFilterRender();
  // 包一层 renderNotes：搜索、标签筛选都走它，让「+ 保存筛选」按钮与快捷筛选
  // 列表实时跟上筛选状态。（不包 renderAll——renderAll 内部会调 renderNotes，
  // 两层都包会让 savedFilterRender 每轮双跑）
  const _origRenderNotes = renderNotes;
  renderNotes = function () {
    _origRenderNotes();
    savedFilterRender();
  };

  // —— 命令面板
  const cmdkInput = $('#cmdkInput');
  if (cmdkInput) {
    cmdkInput.addEventListener('input', () => cmdkRender(cmdkInput.value));
    cmdkInput.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown') { e.preventDefault(); cmdkMove(1); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); cmdkMove(-1); }
      else if (e.key === 'Enter') { e.preventDefault(); cmdkRunActive(); }
      else if (e.key === 'Escape') { e.preventDefault(); cmdkClose(); }
    });
  }
  const cmdkModal = $('#cmdkModal');
  if (cmdkModal) {
    cmdkModal.addEventListener('click', (e) => { if (e.target === cmdkModal) cmdkClose(); });
  }

  // —— SSE 实时刷新：已登录立即连；未登录时由看门狗在登录后补连
  liveStart();
  setInterval(() => {
    if (currentUser && !liveSrc) liveStart();
  }, 15000);
  // —— 第六轮 I 包绑定
  bindR6Interactions();
  // 第四轮：回到前台的瞬间补做挂起的刷新
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && livePending) {
      livePending = false;
      liveRefresh();
    }
  });
});
