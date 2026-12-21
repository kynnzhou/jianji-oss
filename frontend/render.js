/* =========================================================================
 * 简记 · render.js
 * 三栏渲染 + 笔记/笔记本/标签的增删改操作
 *
 * 2026-08-22 审计后由单文件 app.js（2488 行）按域拆分而来。
 * ⚠️ 这些文件是普通 <script>（非 ES module），共享同一个全局作用域，
 *    **加载顺序有依赖**，唯一权威顺序见 index.html 的 <script> 序列。
 *    前端 node 测试也从 index.html 解析该顺序，避免两处走偏。
 * ========================================================================= */
'use strict';

/* ------------------------- 渲染 ------------------------- */
function renderAll() {
  renderNotebooks();
  renderTags();
  renderNotes();
  renderEditor();
  renderQuickCapture(); // 阶段3：快速捕获框的笔记本下拉
  updateStorageHint();
  renderUserRow();
  refreshTrashCount(); // 阶段一：左栏回收站角标
  if (typeof urlSyncAfterRender === 'function') urlSyncAfterRender();
}

// ==================== 阶段3：快速捕获 / 时间轴 / 日历 ====================

// 快速捕获框：填充笔记本下拉（记忆最近选择，无效则跟随当前笔记本）
function renderQuickCapture() {
  const sel = $('#qcNotebook');
  if (!sel) return;
  const opts = state.notebooks.map(nb =>
    '<option value="' + esc(nb.id) + '">' + esc(nb.name) + '</option>').join('');
  if (!opts) return;
  sel.innerHTML = opts;
  const prefer = notebookById(qcNotebookId) ? qcNotebookId : currentNotebookId;
  if (prefer) sel.value = prefer;
}

// 时间轴视图：按创建日分组（今天在前），组内按时间正序
function renderTimeline(list, notes) {
  const groups = new Map(); // dayKey -> [{note, hhmm}]
  for (const n of notes) {
    const d = new Date(n.createdAt || n.updatedAt);
    const key = fmtDate(d);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push({ note: n, hhmm: fmtTime(d) });
  }
  const dayLabel = (key) => {
    const today = new Date();
    const t0 = fmtDate(today);
    if (key === t0) return '今天';
    const y = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
    const yk = fmtDate(new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1));
    if (key === yk) return '昨天';
    return key;
  };
  list.innerHTML = '';
  const keys = Array.from(groups.keys()).sort().reverse();
  for (const k of keys) {
    const items = groups.get(k).sort((a, b) => (a.note.createdAt || 0) - (b.note.createdAt || 0));
    const head = document.createElement('div');
    head.className = 'tl-day';
    head.innerHTML = dayLabel(k) + ' <span class="cnt">' + items.length + ' 篇</span>';
    list.appendChild(head);
    for (const it of items) {
      const firstLine = String(it.note.content || '').split('\n').find(l => l.trim()) || '';
      const el = document.createElement('button');
      el.className = 'tl-item' + (it.note.id === currentNoteId ? ' active' : '');
      el.dataset.id = it.note.id;
      el.innerHTML =
        '<span class="tl-time">' + it.hhmm + '</span>' +
        '<div class="tl-card"><div class="t">' + esc(it.note.title) + '</div>' +
        (firstLine ? '<div class="s">' + esc(firstLine.slice(0, 60)) + '</div>' : '') +
        '</div>';
      list.appendChild(el);
    }
  }
  if (!keys.length) {
    list.innerHTML = '<div class="empty-note"><div class="big"><svg class="ic" style="width:30px;height:30px"><use href="#i-clock"/></svg></div><p>还没有笔记，用上方输入框记一条</p></div>';
  }
}

// 日历视图：月网格（圆点=当天新建篇数，来自 /api/stats/daily）+ 选中日的笔记列表
function renderCalendar(list) {
  const today = new Date();
  if (!calYear) { calYear = today.getFullYear(); calMonth = today.getMonth(); }
  const first = new Date(calYear, calMonth, 1);
  const daysInMonth = new Date(calYear, calMonth + 1, 0).getDate();
  const lead = (first.getDay() + 6) % 7; // 周一为每列首行
  const key2 = (y, m, d) => y + '-' + String(m + 1).padStart(2, '0') + '-' + String(d).padStart(2, '0');
  const todayKey = key2(today.getFullYear(), today.getMonth(), today.getDate());

  let html =
    '<div class="cal-head">' +
      '<button class="cal-nav" id="calPrev" title="上个月"><svg class="ic ic-in"><use href="#i-chevron-left"/></svg></button>' +
      '<span class="cal-title">' + calYear + ' 年 ' + (calMonth + 1) + ' 月</span>' +
      '<button class="cal-nav" id="calNext" title="下个月"><svg class="ic ic-in"><use href="#i-chevron-right"/></svg></button>' +
    '</div><div class="cal">';
  for (const wd of ['一', '二', '三', '四', '五', '六', '日']) html += '<span class="wd">' + wd + '</span>';
  for (let i = 0; i < lead; i++) html += '<span class="d dim"></span>';
  const counts = calDataCache || {};
  for (let d = 1; d <= daysInMonth; d++) {
    const k = key2(calYear, calMonth, d);
    const c = counts[k] || 0;
    const dots = c ? '<span class="dots">' + '<span class="dot"></span>'.repeat(Math.min(c, 3)) + '</span>' : '';
    html += '<button class="d' + (k === todayKey ? ' today' : '') + (k === calSelected ? ' sel' : '') +
      '" data-day="' + k + '" title="' + k + ' · ' + c + ' 篇">' + d + dots + '</button>';
  }
  html += '</div>';
  html += '<div class="cal-hint">' + (calSelected ? calSelected + ' 的笔记（再点一下取消）' : '点选某天查看当天笔记 · 圆点 = 当天新建') + '</div>';
  list.innerHTML = html;

  // 选中日的笔记（按创建时刻倒序），复用列表行组件
  if (calSelected) {
    const dayNotes = state.notes
      .filter(n => {
        const d = new Date(n.createdAt || 0);
        return key2(d.getFullYear(), d.getMonth(), d.getDate()) === calSelected;
      })
      .sort((a, b) => (b.createdAt || 0) - (a.createdAt || 0));
    if (dayNotes.length) {
      for (const n of dayNotes) {
        const el = document.createElement('button');
        el.className = 'note-item' + (n.id === currentNoteId ? ' active' : '');
        el.setAttribute('data-id', n.id);
        el.innerHTML = noteRowInnerHtml(n, !!activeTag || showAllNotes);
        list.appendChild(el);
      }
    } else {
      const empty = document.createElement('div');
      empty.className = 'empty-note';
      empty.innerHTML = '<p>' + calSelected + ' 没有新建笔记</p>';
      list.appendChild(empty);
    }
  }

  // 缓存过期则后台拉取按日计数，到达后重渲染（首帧先画空格子不阻塞）
  if (!calDataCache || Date.now() - calDataAt > 60000) {
    apiFetch('/api/stats/daily').then(d => {
      const m = {};
      for (const x of (d.days || [])) m[x.day] = x.count;
      calDataCache = m;
      calDataAt = Date.now();
      if (midView === 'calendar') renderNotes();
    }).catch(() => { /* 拉不到就只显示无圆点的网格 */ });
  }
}

// 左栏回收站角标（fire-and-forget）：失败保持不打扰，但留可见痕迹 '!' + console.warn（红线⑩）
function refreshTrashCount() {
  if (!currentUser) return;
  apiFetch('/api/trash').then(d => {
    const el = $('#trashCount');
    if (el) el.textContent = (d.items || []).length;
  }).catch((e) => {
    console.warn('回收站计数加载失败', e);
    const el = $('#trashCount');
    if (el) el.textContent = '!';
  });
}

// 全文搜索高亮：先转义再包 <mark>，避免把用户内容当 HTML 执行
// 搜索词高亮：查询串按空白拆成词，每个词各亮各的（Round52 起多个词分开亮；此前整串当一个词）
// 先在原文上匹配、再逐段转义：转义后的实体名（&amp; 的 amp）不能被当成命中，否则 <mark> 会插进实体里
function hl(q, s) {
  const raw = String(s == null ? '' : s);
  const re = searchTermsRegExp(searchTerms(q));
  if (!re) return esc(raw);
  let out = '', last = 0, m;
  re.lastIndex = 0;
  while ((m = re.exec(raw))) {
    out += esc(raw.slice(last, m.index)) + '<mark>' + esc(m[0]) + '</mark>';
    last = m.index + m[0].length;
  }
  return out + esc(raw.slice(last));
}

// ---- 第十轮 A2/A3：搜索命中在正文内的高亮 + 跳转 ----
// 从搜索结果点开笔记时带上查询串；预览渲染后把命中词标出来（下划线式），
// 首个命中黄底居中定位，Enter/Shift+Enter 在命中间跳转（监听在 events.js）。
let searchHLQuery = null;
let searchHLMarks = [];
let searchHLIdx = 0;

function applySearchHighlights() {
  const previousIdx = searchHLIdx;
  searchHLMarks = [];
  const bar = document.getElementById('pvJump');
  const p = document.querySelector('#editorBody .preview-inner');
  // Round52：查询串按空白拆成词，每个出现的地方都标出来（带 g 的正则有 lastIndex 状态，每次用前归零）
  const re = searchTermsRegExp(searchTerms(searchHLQuery));
  if (!p || !re) {
    if (bar) bar.hidden = true;
    return;
  }
  const walker = document.createTreeWalker(p, NodeFilter.SHOW_TEXT, null);
  const targets = [];
  while (walker.nextNode()) {
    const n = walker.currentNode;
    if (!n.nodeValue.trim()) continue;
    if (n.parentElement.closest('code, pre')) continue; // 代码块不标，保纯文本观感
    re.lastIndex = 0;
    if (re.test(n.nodeValue)) targets.push(n);
  }
  for (const n of targets) {
    const frag = document.createDocumentFragment();
    const s = n.nodeValue;
    let last = 0, m;
    re.lastIndex = 0;
    while ((m = re.exec(s))) {
      if (m.index > last) frag.appendChild(document.createTextNode(s.slice(last, m.index)));
      const mk = document.createElement('mark');
      mk.className = 'body-hit';
      mk.textContent = m[0];
      frag.appendChild(mk);
      searchHLMarks.push(mk);
      last = m.index + m[0].length;
    }
    if (last < s.length) frag.appendChild(document.createTextNode(s.slice(last)));
    n.parentNode.replaceChild(frag, n);
  }
  if (bar) {
    bar.hidden = !searchHLMarks.length;
    if (searchHLMarks.length) bar.querySelector('.pv-jump-count').textContent = '1/' + searchHLMarks.length;
  }
  if (searchHLMarks.length) {
    // 预览会在切换视图或编辑停顿后重绘；保留用户正在查看的命中位置，
    // 避免 150ms 的补渲染把刚点到“下一处”的位置又重置为第一处。
    searchHLIdx = Math.min(previousIdx, searchHLMarks.length - 1);
    focusSearchHL(searchHLIdx, true);
  }
}

function focusSearchHL(i, scroll) {
  for (const m of searchHLMarks) m.classList.remove('cur');
  const m = searchHLMarks[i];
  if (!m) return;
  m.classList.add('cur');
  if (scroll) m.scrollIntoView({ block: 'center' });
  const bar = document.getElementById('pvJump');
  if (bar) bar.querySelector('.pv-jump-count').textContent = (i + 1) + '/' + searchHLMarks.length;
}

function clearSearchHL() {
  searchHLQuery = null;
  searchHLIdx = 0;
  for (const m of searchHLMarks.splice(0)) {
    if (m.parentNode) m.parentNode.replaceChild(document.createTextNode(m.textContent), m);
  }
  const bar = document.getElementById('pvJump');
  if (bar) bar.hidden = true;
}

// 中栏渲染服务端全文搜索命中（searchHits 非空时由 renderNotes 转入）
function renderSearchHits(list) {
  const q = searchQuery.trim();
  if (!searchHits.length) {
    list.innerHTML = '<div class="empty-note"><div class="big"><svg class="ic" style="width:30px;height:30px"><use href="#i-file"/></svg></div><p>没有匹配的笔记</p></div>';
    return;
  }
  list.innerHTML = '';
  for (const h of searchHits) {
    const nbRef = notebookById(h.notebookId);
    const hitTags = (h.tags || []).slice(0, 2).map(t => '<span class="note-tag" style="--th:' + tagHue(t) + '">#' + esc(t) + '</span>').join('');
    const el = document.createElement('button');
    el.className = 'note-item' + (h.id === currentNoteId ? ' active' : '');
    el.setAttribute('data-id', h.id); // 第六轮 I4：搜索键盘导航按此定位
    el.innerHTML =
      '<span class="note-title">' + hl(q, h.title || '无标题笔记') + '</span>' +
      (h.snippet ? '<span class="note-snippet">' + hl(q, h.snippet) + '</span>' : '') +
      (hitTags ? '<span class="note-tags">' + hitTags + '</span>' : '') +
      '<span class="note-foot">' +
        '<span class="note-meta">' +
          '<span class="hit-badge">' + esc((h.hitType || (h.titleHit ? '标题' : '正文')) + '命中') + '</span>' +
          (nbRef ? '<span class="note-nb"><svg class="ic ic-in"><use href="#i-folder"/></svg> ' + esc(nbRef.name) + '</span>' : '') +
          '<span class="note-time">' + relativeTime(h.updatedAt) + '</span>' +
        '</span>' +
      '</span>';
    list.appendChild(el);
  }
}

function renderNotebooks() {
  const list = $('#notebookList');
  list.innerHTML = '';

  // 「全部笔记」入口：计数（按本机隐藏偏好过滤）+ 高亮状态 + 全部恢复按钮
  const allBtn = $('#btnAllNotes');
  if (allBtn) {
    const cnt = $('#allNotesCount');
    if (cnt) cnt.textContent = typeof readingCountAllNotes === 'function' ? readingCountAllNotes(state.notes) : state.notes.length;
    allBtn.classList.toggle('active', showAllNotes && !activeTag);
  }
  const restoreBtn = $('#btnRestoreHiddenBooks');
  if (restoreBtn) restoreBtn.hidden = !(typeof readingHasHiddenNotebooks === 'function' && readingHasHiddenNotebooks());

  for (const item of state.notebooks) {
    const count = state.notes.filter(n => n.notebookId === item.id).length;
    const hidden = typeof readingIsNotebookHidden === 'function' && readingIsNotebookHidden(item.id);
    const hideLabel = hidden ? '恢复到全部笔记' : '从全部笔记隐藏';
    const wrap = document.createElement('div');
    wrap.className = 'book';
    const el = document.createElement('button');
    el.className = 'notebook-item' + (item.id === currentNotebookId ? ' active' : '');
    el.innerHTML =
      '<span class="nb-icon"><svg class="ic" aria-hidden="true"><use href="#i-folder"/></svg></span>' +
      '<span class="nb-name">' + esc(item.name) + '</span>' +
      (typeof notebookAiExcludedMarkHtml === 'function' ? notebookAiExcludedMarkHtml(item) : '') +
      '<span class="nb-count">' + count + '</span>' +
      '<span class="nb-edit" title="重命名笔记本"><svg class="ic ic-ctl"><use href="#i-edit"/></svg></span>' +
      '<span class="nb-del" title="删除笔记本"><svg class="ic ic-ctl"><use href="#i-x"/></svg></span>';
    el.addEventListener('click', () => {
      sweepEmptyDraft();
      currentNotebookId = item.id;
      currentNoteId = null;
      resetSearch(); // 阶段一：同时清服务端搜索结果
      activeTag = null;
      showAllNotes = false; // 切换到指定笔记本视图
      staggerNext = true; // 丙-2：切笔记本重播入场
      if (typeof urlSyncMarkPush === 'function') urlSyncMarkPush();
      renderAll();
      showMobilePane('mid');
    });
    el.querySelector('.nb-edit').addEventListener('click', async (e) => {
      e.stopPropagation();
      const name = await uiPrompt({
        title: '重命名笔记本',
        label: '新名称（原「' + item.name + '」）',
        value: item.name, confirmText: '重命名',
      });
      if (name === null) return;
      renameNotebook(item.id, name);
    });
    el.querySelector('.nb-del').addEventListener('click', (e) => {
      e.stopPropagation();
      deleteNotebook(item.id);
    });
    wrap.appendChild(el);
    if (typeof readingToggleNotebook === 'function') {
      const hBtn = document.createElement('button');
      hBtn.type = 'button';
      hBtn.className = 'ghost-btn nb-hide';
      hBtn.dataset.hide = item.id;
      hBtn.title = hideLabel;
      hBtn.setAttribute('aria-label', item.name + '，' + hideLabel);
      hBtn.setAttribute('aria-pressed', String(hidden));
      hBtn.textContent = hidden ? '恢复' : '隐藏';
      hBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        readingToggleNotebook(item.id, item.name);
      });
      wrap.appendChild(hBtn);
    }
    list.appendChild(wrap);
  }
}

function renderTags() {
  const list = $('#tagList');
  if (!list) return;
  const tags = allTags();
  if (!tags.length) {
    list.innerHTML = '<div class="tags-empty">暂无标签，在笔记中添加</div>';
    return;
  }
  // 阶段二：按 / 分层显示标签树（名称排序保证父在前）；点父行按前缀筛选（含全部子标签）
  const sorted = tags.slice().sort((a, b) => a[0].localeCompare(b[0], 'zh'));
  const rows = [];
  const rowIndex = new Map();
  for (const [tag, count] of sorted) {
    const parts = tag.split('/');
    for (let d = 1; d < parts.length; d++) {
      const prefix = parts.slice(0, d).join('/');
      if (!rowIndex.has(prefix)) {
        rowIndex.set(prefix, rows.length);
        rows.push({ tag: prefix, count: 0, depth: d - 1, virtual: true });
      }
      rows[rowIndex.get(prefix)].count += count;
    }
    if (rowIndex.has(tag)) {
      rows[rowIndex.get(tag)].virtual = false;
      rows[rowIndex.get(tag)].count = count;
    } else {
      rowIndex.set(tag, rows.length);
      rows.push({ tag, count, depth: parts.length - 1, virtual: false });
    }
  }
  list.innerHTML = '';
  for (const r of rows) {
    const el = document.createElement('button');
    el.className = 'tag-item' + (r.tag === activeTag ? ' active' : '');
    el.dataset.tag = r.tag; // 右键菜单（重命名/删除标签）靠它取标签名；缺失会让菜单静默失效
    el.style.paddingLeft = (10 + r.depth * 14) + 'px';
    el.title = r.virtual ? '点击筛选该组（含子标签）' : '点击按标签筛选';
    el.innerHTML =
      '<span class="tag-dot" style="--th:' + tagHue(r.tag) + '"></span>' +
      '<span class="tag-name">#' + esc(r.tag) + '</span>' +
      '<span class="tag-count">' + r.count + '</span>' +
      (r.virtual ? '' : '<span class="tag-edit" title="重命名标签"><svg class="ic ic-in"><use href="#i-edit"/></svg></span>');
    el.addEventListener('click', () => setActiveTag(r.tag));
    const edit = el.querySelector('.tag-edit');
    if (edit) edit.addEventListener('click', (e) => { e.stopPropagation(); startRenameTag(r.tag, el); });
    list.appendChild(el);
  }
}

/* 丙-2：stagger 一次性开关——视图切换/首屏 arm，下一次全量重建消费（打字保存等局部刷新不重播） */
let staggerNext = true;
function renderNotes() { renderNoteWorkflow(renderNotesContent); }

function renderNotesContent() {
  const list = $('#noteList');
  bindNoteListDelegation(); // 事件委托一次性挂载（行节点不再各自绑监听）
  const q = searchQuery.trim().toLowerCase();

  // 阶段3：视图高亮同步要放在最前（服务端搜索路径下方会提前 return，否则高亮不更新）
  const effView = (searchQuery.trim() || activeTag) ? 'list' : midView;
  const vs = $('#viewSwitch');
  if (vs) vs.querySelectorAll('button').forEach(b => {
    b.classList.toggle('on', b.dataset.view === effView);
    b.setAttribute('aria-pressed', b.dataset.view === effView ? 'true' : 'false'); // 读屏可达（审计 R4）
  });

  // 阶段一：服务端全文搜索结果优先（输入非空且服务端搜索已返回时）
  if (searchHits) {
    renderSearchHits(list);
    return;
  }

  let notes;
  if (activeTag) {
    // 标签筛选：跨全部笔记本（阶段二：含行内标签与子标签前缀语义）
    notes = sortNotes(state.notes.filter(n => noteTags(n).some(t => tagMatches(t, activeTag))));
  } else if (showAllNotes) {
    notes = typeof readingFilterAllNotes === 'function'
      ? readingFilterAllNotes(allNotesSorted(), { showAllNotes, searchQuery: q, activeTag })
      : allNotesSorted();
  } else {
    notes = notesOf(currentNotebookId);
  }
  // 本地即时过滤：按词匹配（core.js noteMatchesTerms），与服务端同口径
  const terms = searchTerms(searchQuery);
  if (terms.length) notes = notes.filter(n => noteMatchesTerms(n, terms, searchScope));

  // 2026-09-23 方案A：中栏头部标题/计数整行删除——笔记本名+计数侧栏已有、标签名与筛选条重复，
  // 视图位置由侧栏高亮指示。标签筛选条（#tagChip）保留，是全应用唯一的清除入口。
  const chip = $('#tagChip');
  if (chip) {
    if (activeTag) {
      chip.hidden = false;
      chip.querySelector('.tag-dot').style.setProperty('--th', tagHue(activeTag));
      const nameEl = chip.querySelector('.tc-name');
      nameEl.textContent = '#' + activeTag;
      nameEl.title = '#' + activeTag; // 超长嵌套标签 ellipsis 时悬停可见
    } else {
      chip.hidden = true;
    }
  }

  // 阶段3：中栏三视图分派（搜索/标签筛选时上面已回列表；时间轴与日历是「浏览」视图）
  if (effView === 'timeline') { renderTimeline(list, notes); return; }
  if (effView === 'calendar') { renderCalendar(list); return; }

  if (!notes.length) {
    list.innerHTML =
      '<div class="empty-note"><div class="big"><svg class="ic" style="width:30px;height:30px"><use href="#i-file"/></svg></div><p>' +
      (q ? '没有匹配的笔记'
        : activeTag ? '没有带 #' + esc(activeTag) + ' 标签的笔记'
        : showAllNotes ? (state.notes.length ? '所有笔记本均已隐藏，可在笔记本旁点击「恢复」。' : '还没有任何笔记，点击「＋」新建')
        : '这个笔记本还是空的') + '</p></div>';
    return;
  }
  list.innerHTML = '';
  if (staggerNext) { list.classList.add('stagger'); staggerNext = false; }
  else list.classList.remove('stagger');
  // 跨笔记本视图（全部 / 标签筛选）时，标注笔记所属笔记本
  const showNbName = !!activeTag || showAllNotes;
  for (const [i, n] of notes.entries()) {
    const el = document.createElement('button');
    el.style.setProperty('--i', i); // 丙-2：行索引 → stagger 延迟
    el.className = 'note-item' + (n.id === currentNoteId ? ' active' : '');
    el.setAttribute('data-id', n.id); // 局部更新（refreshNoteRow）按此定位行
    el.draggable = true;
    el.innerHTML = noteRowInnerHtml(n, showNbName);
    list.appendChild(el);
  }
}

// 第六轮 I3：多选工具条（动作复用 events.js 的批量函数与 ctxOpen 下拉）
function buildSelBar() {
  const bar = document.createElement('div');
  bar.className = 'selbar';
  bar.innerHTML =
    '<span class="cnt">' + selIds.size + ' 篇已选</span>' +
    '<button class="act" data-a="move">移动到 ▾</button>' +
    '<button class="act" data-a="tag">添加标签</button>' +
    '<button class="act" data-a="ai" title="设为「不参与 AI」后，这些笔记不会再发给 AI，外部应用也读不到">' + selAiExcludeLabel([...selIds]) + '</button>' +
    '<button class="act danger" data-a="del">删除</button>' +
    '<span class="sp"></span>' +
    '<button class="act" data-a="all">全选</button>' +
    '<button class="act" data-a="cancel">取消</button>';
  bar.addEventListener('click', (e) => {
    const b = e.target.closest('[data-a]');
    if (!b) return;
    const ids = [...selIds];
    if (b.dataset.a === 'cancel') exitSelection();
    else if (b.dataset.a === 'all') selectAllVisible();
    else if (b.dataset.a === 'del') deleteNotesBatch(ids);
    else if (b.dataset.a === 'tag') addTagToNotes(ids);
    else if (b.dataset.a === 'ai') setAiExcluded(ids, !allAiExcluded(ids)); // Round51：全部已设 = 恢复参与
    else if (b.dataset.a === 'move') {
      const r = b.getBoundingClientRect();
      ctxOpen(state.notebooks.map(nb => ({ label: nb.name, fn: () => moveNotesTo(ids, nb.id) })), r.left, r.bottom + 4);
    }
  });
  return bar;
}

// 单行列表项的内层 HTML（renderNotes 与 refreshNoteRow 共用的单一数据源）
function noteRowInnerHtml(n, showNbName) {
  const snip = noteSnippet(n);
  const tags = n.tags || [];
  let tagHtml = '';
  if (tags.length) {
    const shown = tags.slice(0, 2).map(t =>
      '<span class="note-tag" style="--th:' + tagHue(t) + '">#' + esc(t) + '</span>').join('');
    const more = tags.length > 2 ? '<span class="note-tag">+' + (tags.length - 2) + '</span>' : '';
    tagHtml = '<span class="note-tags">' + shown + more + '</span>';
  }
  const nbRef = showNbName ? notebookById(n.notebookId) : null;
  const nbHtml = nbRef ? '<span class="note-nb"><svg class="ic ic-in"><use href="#i-folder"/></svg> ' + esc(nbRef.name) + '</span>' : '';
  const pinHtml = n.pinned ? '<svg class="ic pin-mark" viewBox="0 0 24 24" title="已置顶"><use href="#i-pin"/></svg>' : '';
  return (
    '<span class="note-title">' + pinHtml + esc(n.title) + '</span>' +
    (snip ? '<span class="note-snippet">' + esc(snip) + '</span>' : '') +
    tagHtml +
    '<span class="note-foot">' +
      '<span class="note-meta">' + nbHtml + aiExcludedMarkHtml(n) + '<span class="note-time">' + relativeTime(n.updatedAt) + '</span></span>' +
    '</span>');
}

// 列表行事件改委托，所有视图共享搜索高亮、选择和更多操作。
let _noteListDelegated = false;
function bindNoteListDelegation() {
  if (_noteListDelegated) return;
  _noteListDelegated = true;
  $('#noteList').addEventListener('click', handleNoteListClick);
}

// 局部刷新当前笔记的列表行（2026-09-20 阶段1 性能项）：
// 打字时的标题/摘要/时间只更新这一行并按 updatedAt 置顶（三种视图排序一致），
// 不再整列 innerHTML 重建。列表里没有该行（被筛选/空态/搜索视图）则回退全量渲染。
function refreshNoteRow(note) {
  if (searchHits || searchQuery.trim()) { renderNotes(); return; }
  if (!note) { renderNotes(); return; }
  const row = document.querySelector('#noteList .note-item[data-id="' + String(note.id).replace(/"/g, '\\"') + '"]');
  if (!row) { renderNotes(); return; }
  const showNbName = !!activeTag || showAllNotes;
  row.innerHTML = noteRowInnerHtml(note, showNbName);
  moveRefreshedNoteRow(row, $('#noteList'));
}

function renderTagChips(note) {
  const wrap = $('#tagChips');
  if (!note || !wrap) return;
  const tags = note.tags || [];
  wrap.innerHTML = tags.map(t =>
    '<span class="chip" data-tag="' + esc(t) + '" style="--th:' + tagHue(t) + '" title="点击按此标签筛选">' +
      '<span class="chip-name">#' + esc(t) + '</span>' +
      '<span class="chip-x" title="移除标签"><svg class="ic ic-in"><use href="#i-x"/></svg></span>' +
    '</span>'
  ).join('');
}

// 链接预览卡片富化（第三批）：.link-card[data-lurl] 未加载的异步补 OG 元数据（内存缓存）
const lpCache = {};

function enrichLinkCards() {
  if (!document.querySelectorAll) return; // 测试环境（node vm）DOM mock 兜底
  document.querySelectorAll('#editorBody .link-card[data-lurl]:not([data-loaded])').forEach((card) => {
    const url = card.dataset.lurl;
    card.setAttribute('data-loaded', '1');
    const fill = (d) => {
      if (!d) return;
      if (d.title) {
        const t = card.querySelector('.lc-title');
        if (t) t.textContent = d.title;
      }
      if (d.description) {
        const s = card.querySelector('.lc-desc');
        if (s) { s.textContent = d.description; s.hidden = false; }
      }
      if (d.image) {
        // 服务端来源的 URL 写入 backgroundImage 前过协议白名单（审计安全纵深）；
        // 协议相对 //host 会沿用本页协议跳外站，一并拒（对齐 core.js safeUrl）
        const img = String(d.image);
        if (/^(https?:|\/)/i.test(img) && !img.startsWith('//')) {
          const im = card.querySelector('.lc-img');
          if (im) {
            im.hidden = false;
            im.style.backgroundImage = 'url("' + img.replace(/"/g, '%22') + '")';
          }
        }
      }
    };
    if (lpCache[url] !== undefined) { fill(lpCache[url]); return; }
    apiFetch('/api/linkpreview', { method: 'POST', body: { url: url } })
      .then(d => { lpCache[url] = d; fill(d); })
      .catch(() => { lpCache[url] = null; }); // 失败静默：卡片保持纯链接形态仍可点
  });
}

// Round51：当前笔记换了或编辑器重画，「不参与 AI」的界面联动都要跟着走——openNote 只重画列表与编辑器、
// 不经 renderAll，所以驱动点挂在这里（renderAll 也会走到）。renderAiExclusion 是唯一驱动点（ai-exclusion.js）。
function renderEditor() {
  renderEditorBody();
  if (typeof renderAiExclusion === 'function') renderAiExclusion();
  renderSaveBadge();
}

function renderEditorBody() {
  const body = $('#editorBody');
  body.className = 'editor-body mode-' + viewMode;
  const note = currentNote();

  if (!note) {
    JJEd.detach(); // 空态：收掉上一实例（Round35 CM6 门面）
    if (typeof tagAcClose === 'function') tagAcClose();
    body.innerHTML =
      '<div class="editor-empty"><div class="big"><svg class="ic" style="width:30px;height:30px"><use href="#i-file"/></svg></div>' +
      '<p>选择或新建一篇笔记开始书写</p>' +
      '<button class="ghost-btn" id="emptyNewNote"><svg class="ic ic-ctl"><use href="#i-plus"/></svg>新建笔记</button></div>';
    const btn = $('#emptyNewNote');
    if (btn) btn.addEventListener('click', addNote);
    return;
  }

  body.innerHTML =
    '<div class="editor-top">' +
      '<input class="title-input" id="titleInput" placeholder="笔记标题" value="' + esc(note.title) + '">' +
      '<div class="meta-line">' +
        '<span id="metaTime">更新于 ' + relativeTime(note.updatedAt) + '</span>' +
        '<span>·</span>' +
        '<span id="metaLen">' + charCount(note.content) + ' 字</span>' +
        '<span>·</span>' +
        '<span id="metaLinks"></span>' +
        '<button type="button" class="save-badge" id="saveBadge" hidden></button>' +
        (note.aiSummary ? '<span class="ai-sum-line" title="' + esc(note.aiSummary) + '"><svg class="ic ic-in" style="color:var(--accent)"><use href="#i-sparkles"/></svg> AI 摘要：' + esc(String(note.aiSummary).slice(0, 60)) + (String(note.aiSummary).length > 60 ? '…' : '') + '</span>' : '') +
      '</div>' +
      '<div class="tag-editor">' +
        '<div class="tag-chips" id="tagChips"></div>' +
        '<input id="tagInput" type="text" placeholder="添加标签，回车确认" autocomplete="off">' +
      '</div>' +
    '</div>' +
    '<div class="editor-main">' +
      // Round35 B1：编辑面由 JJEd 门面挂载（CM6 内核 + textarea 兜底），容器只留挂点
      '<div class="text-area-wrap" id="edMount"></div>' +
      // 第四轮优化：纯编辑态跳过预览 HTML 构建（切到分屏/预览时再渲染）
      '<div class="preview">' +
        '<div class="pv-jump" id="pvJump" hidden>' +
          '<span class="pv-jump-copy">命中 <b class="pv-jump-count">0</b> 处</span>' +
          '<span class="pv-jump-actions">' +
            '<button class="pv-jump-btn" data-pv-jump="prev" title="上一处（Shift+Enter）">上一处</button>' +
            '<button class="pv-jump-btn" data-pv-jump="next" title="下一处（Enter）">下一处</button>' +
            '<button class="pv-jump-btn icon-only" data-pv-jump="close" title="退出正文高亮（Esc）" aria-label="退出正文高亮"><svg class="ic"><use href="#i-x"/></svg></button>' +
          '</span>' +
        '</div>' +
        '<div class="preview-inner">' + (viewMode === 'edit' ? '' : renderMarkdown(note.content)) + '</div>' +
      '</div>' +
    '</div>' +
    // Round31 W2：反链/相关折叠条移除——内容与计数迁入第四栏上下文面板的 tab（index.html 静态容器），
    // updateLinkMeta/loadRelatedNotes 的数据管线不变，仅 DOM 目标改为 tab 内面板
    '' ;

  // Round35 B1：JJEd 门面挂载——CM6 内核（Live Preview）或 textarea 兜底；
  // onMounted 每次挂载（含热切换）都会带着滚动元素回来重绑分屏联动
  if (typeof tagAcClose === 'function') tagAcClose();
  JJEd.attach($('#edMount'), {
    doc: note.content,
    placeholder: '开始书写，支持 Markdown 语法…',
    onChange: (text) => handleEditorDocChange(text),
    onMounted: (scrollerEl) => bindScrollSync(scrollerEl, document.querySelector('#editorBody .preview')),
  });
  renderTagChips(note);
  updateLinkMeta(note);       // 阶段二：链接统计 + 反链条
  markMissingWikiLinks(note); // 阶段二：不存在的 [[]] 目标标为金色虚线
  enrichLinkCards();         // 第三批：链接卡片富化
  // Round28 W1：预览非空时做公式渲染（shared.js 单源；KaTeX 未加载时内部自行跳过）
  if (viewMode !== 'edit') katexEnhance(document.querySelector('#editorBody .preview-inner'));
  if (viewMode !== 'edit') mermaidEnhance(document.querySelector('#editorBody .preview-inner')); // Round46：mermaid 图表（懒加载）
  if (viewMode !== 'edit' && typeof readingEnhancePreview === 'function') readingEnhancePreview(document.querySelector('#editorBody .preview'), note.id); // Round60：代码块折叠 + Mermaid 全屏
  if (viewMode !== 'edit') applySearchHighlights(); // 第十轮 A2：从搜索结果进来的，正文标命中
  // 第二批：置顶按钮状态
  const pinBtn = $('#btnPin');
  if (pinBtn) {
    pinBtn.classList.toggle('on', !!note.pinned);
    pinBtn.innerHTML = '<svg class="ic"><use href="#i-pin"/></svg>' + (note.pinned ? '取消置顶' : '置顶');
    pinBtn.title = note.pinned ? '取消置顶（当前在列表最前）' : '置顶（列表中排在最前，不影响时间轴/日历）';
  }
}

/* ------------------------- 滚动同步（甲，2026-09-23；回声抵消修漂 2026-09-24） -------------------------
 * 比例式联动：编辑↔预览按「滚到全文百分之几」互相跟随。
 * ⚠️ 程序化 scrollTop 写入会再触发该元素的 scroll 事件——两侧总高度不同，
 * 回弹一次百分比就变一点，表现为「没人动它，内容自己上下漂」。
 * 对策：写入后把落点值记在目标元素上（_syncEcho），下一个自身 scroll 事件
 * 若正好落在该值即判定为回声吞掉；联动源头永远是用户真正滚的那一侧。 */
let _syncPauseUntil = 0;
function syncPause(ms) { _syncPauseUntil = Math.max(_syncPauseUntil, Date.now() + ms); }
function _spct(el) {
  const m = el.scrollHeight - el.clientHeight;
  return m > 0 ? el.scrollTop / m : 0;
}
function _sset(el, p) {
  const m = el.scrollHeight - el.clientHeight;
  el.scrollTop = m > 0 ? p * m : 0;
}
function _syncTo(dst, p) {
  _sset(dst, p);
  dst._syncEcho = dst.scrollTop; // 记录真实落点（浏览器会 clamp）
}
function bindScrollSync(ta, pv) {
  if (!ta || !pv) return;
  ta.addEventListener('scroll', () => {
    if (ta._syncEcho === ta.scrollTop) { ta._syncEcho = -1; return; }
    if (Date.now() < _syncPauseUntil) return;
    _syncTo(pv, _spct(ta));
  });
  pv.addEventListener('scroll', () => {
    if (pv._syncEcho === pv.scrollTop) { pv._syncEcho = -1; return; }
    if (Date.now() < _syncPauseUntil) return;
    _syncTo(ta, _spct(pv));
  });
}

/* ------------------------- 操作 ------------------------- */
// 空新草稿清场（空笔记守卫的 UX 收尾）：切走时把「仍无内容且从未落库」的当前
// 草稿直接从内存丢掉——否则列表会挂着「无标题笔记」直到刷新才消失。
// 调用点 = 离开当前笔记的全部出口：openNote/切笔记本/全部笔记/连点 +。
function sweepEmptyDraft() {
  const n = noteById(currentNoteId);
  if (!n) return;
  if (n.titleEdited || (n.content || '').trim() || (n.tags || []).length) return;
  if (dirty.notes.has(n.id)) return; // 已入保存队列/已落库的不动
  state.notes = state.notes.filter(x => x.id !== n.id);
  currentNoteId = null;
}

function openNote(id, hlQuery) {
  const note = noteById(id);
  if (!note) return;
  sweepEmptyDraft();
  recordRecentNote(id); // Round28 W1：命令面板「最近打开」数据源（efficiency.js，幂等）
  currentNoteId = id;
  searchHLQuery = hlQuery || null; // 第十轮 A2：只有从搜索命中点开才带高亮；其他入口一律清掉
  searchHLIdx = 0;
  if (!searchHLQuery) clearSearchHL();
  // 同步左侧笔记本高亮（跨笔记本视图可能点开其他笔记本的笔记）
  if (currentNotebookId !== note.notebookId) {
    currentNotebookId = note.notebookId;
    renderNotebooks();
  }
  renderNotes();
  renderEditor();
  showMobilePane('editor');
  if (typeof urlSyncPush === 'function') urlSyncPush();
}

function addNote() {
  const nb = currentNotebook();
  if (!nb) return;
  sweepEmptyDraft(); // 连点 +：先清掉上一条还没写的空草稿
  const note = {
    id: uid(), notebookId: nb.id,
    title: '无标题笔记', content: '', titleEdited: false, tags: [],
    createdAt: Date.now(), updatedAt: Date.now(),
  };
  state.notes.push(note);
  currentNoteId = note.id;
  if (activeTag) activeTag = null; // 新建笔记时退出标签筛选，确保新笔记可见
  // 空新笔记不立即落库（对齐安卓 editor_draft 守卫）：误点 + 后直接离开，
  // 不产生「无标题笔记」垃圾行。首次产生真实内容（标题/正文/标签）时
  // 由编辑事件 markNote+save 正常入脏集落库。
  if (typeof urlSyncMarkPush === 'function') urlSyncMarkPush();
  renderAll();
  showMobilePane('editor');
  if (JJEd.has()) JJEd.focus();
}

async function deleteNote(id) {
  const note = noteById(id);
  if (!note) return;
  // 空新笔记未入过脏集（从未落库）：直接本地丢弃，不发墓碑（服务端无此行可删）
  const neverPersisted = !dirty.notes.has(id) && !dirty.delNotes.has(id);
  if (neverPersisted && !note.titleEdited && !note.content.trim() && !(note.tags || []).length) {
    state.notes = state.notes.filter(n => n.id !== id);
    if (currentNoteId === id) {
      const rest = showAllNotes ? allNotesSorted() : notesOf(currentNotebookId);
      currentNoteId = rest.length ? rest[0].id : null;
    }
    normalizeActiveTag();
    renderAll();
    return;
  }
  // 阶段一：删除改为移入回收站（服务端软删），30 天内可恢复
  const ok = await uiConfirm({
    title: '删除这篇笔记？',
    message: '「' + note.title + '」将移入回收站，30 天内可恢复。',
    danger: true, confirmText: '删除',
  });
  if (!ok) return;
  state.notes = state.notes.filter(n => n.id !== id);
  if (currentNoteId === id) {
    const rest = showAllNotes ? allNotesSorted() : notesOf(currentNotebookId);
    currentNoteId = rest.length ? rest[0].id : null;
  }
  normalizeActiveTag();
  markNoteDeleted(id, note.updatedAt);
  save();
  renderNotebooks(); // 更新「全部笔记」计数
  renderNotes();
  renderEditor();
  renderTags();
  refreshTrashCount();
  // 第六轮 I1：toast 内嵌「撤销」——点一下直接恢复（内部对同步时差做重试）
  const deletedNote = note;
  toastAction('已移入回收站', '撤销', async () => {
    for (let i = 0; i < 4; i++) {
      try {
        await apiFetch('/api/trash/' + id + '/restore', { method: 'POST' });
        await reloadAllFromServer();
        toast('已恢复「' + (deletedNote.title || '无标题笔记') + '」');
        return;
      } catch (e) {
        if (e.status !== 404) { toast('恢复失败：' + (e.message || '')); return; }
        await new Promise(r => setTimeout(r, 700)); // 删除增量可能还在途，稍候重试
      }
    }
    toast('恢复失败：请到左栏「回收站」手动恢复');
  });
}

async function addNotebook() {
  const name = await uiPrompt({
    title: '新建笔记本', label: '笔记本名称', value: '新笔记本', confirmText: '创建',
  });
  if (name === null || !name.trim()) return;
  const nb = { id: uid(), name: name.trim(), createdAt: Date.now() };
  state.notebooks.push(nb);
  currentNotebookId = nb.id;
  currentNoteId = null;
  markNotebook(nb.id);
  save();
  renderAll();
}

async function deleteNotebook(id) {
  const nb = notebookById(id);
  if (!nb) return;
  const count = state.notes.filter(n => n.notebookId === id).length;
  const ok = await uiConfirm({
    title: '删除笔记本「' + nb.name + '」？',
    message: '其中的 ' + count + ' 篇笔记将移入回收站（30 天内可恢复），笔记本本身不可恢复。',
    danger: true, confirmText: '删除',
  });
  if (!ok) return;
  state.notebooks = state.notebooks.filter(n => n.id !== id);
  state.notes = state.notes.filter(n => n.notebookId !== id);
  markNotebookDeleted(id); // 服务端会连带删除该笔记本下的笔记
  if (currentNotebookId === id) {
    currentNotebookId = state.notebooks.length ? state.notebooks[0].id : null;
    currentNoteId = null;
    if (!currentNotebookId) {
      const fresh = { id: uid(), name: '默认笔记本', createdAt: Date.now() };
      state.notebooks.push(fresh);
      currentNotebookId = fresh.id;
      markNotebook(fresh.id);
    }
  }
  normalizeActiveTag();
  save();
  renderAll();
}

// 重命名笔记本：改名并把该笔记本下所有笔记 updatedAt 置为现在
function renameNotebook(id, newName) {
  const nb = notebookById(id);
  if (!nb) return;
  newName = (newName || '').trim();
  if (!newName) { toast('笔记本名不能为空'); return; }
  if (newName === nb.name) return;
  nb.name = newName;
  markNotebook(id);
  for (const n of state.notes) {
    if (n.notebookId === id) {
      n.updatedAt = Date.now();
      markNote(n.id);
    }
  }
  save();
  renderAll();
  toast('笔记本已重命名为 ' + newName);
}

/* ------------------------- 标签操作 ------------------------- */
// 提交标签输入框内容：回车 / 逗号分隔，可一次添加多个
function commitTagInput() {
  const note = currentNote();
  const input = $('#tagInput');
  if (!note || !input) return;
  const raw = input.value.trim();
  if (raw) {
    const parts = raw.split(/[,，]/).map(s => s.trim().replace(/^#+/, '')).filter(Boolean);
    let added = false;
    for (const p of parts) {
      const tag = p.replace(/\s+/g, ' ');
      if (!tag) continue;
      if ((note.tags || []).includes(tag)) continue;
      note.tags = note.tags || [];
      note.tags.push(tag);
      added = true;
    }
    if (added) {
      note.updatedAt = Date.now();
      markNote(note.id);
      save();
      renderTagChips(note);
      renderTags();
      scheduleListRefresh();
    }
  }
  input.value = '';
}

function removeTagFromNote(tag) {
  const note = currentNote();
  if (!note) return;
  note.tags = (note.tags || []).filter(t => t !== tag);
  note.updatedAt = Date.now();
  normalizeActiveTag();
  markNote(note.id);
  save();
  renderTagChips(note);
  renderTags();
  renderNotes();
}

// 切换标签筛选：点同一个标签再点一次则取消
function setActiveTag(tag) {
  activeTag = (activeTag === tag) ? null : tag;
  showAllNotes = false; // 标签筛选覆盖「全部笔记」视图
  staggerNext = true; // 丙-2：切标签属换视图
  if (activeTag) resetSearch(); // 阶段一：同时清服务端搜索结果
  renderTags();
  renderNotebooks(); // 更新「全部笔记」高亮状态
  renderNotes();
  if (typeof urlSyncPush === 'function') urlSyncPush();
  showMobilePane('mid');
}

// 清除标签筛选：标题行 ✕ 与筛选条 ✕ 共用（单一入口，避免两处逻辑漂移）
function clearTagFilter() {
  if (!activeTag) return;
  activeTag = null;
  staggerNext = true;
  renderTags();
  renderNotebooks();
  renderNotes();
  if (typeof urlSyncPush === 'function') urlSyncPush();
}

// 行内重命名标签：把标签项替换为输入框，回车/失焦确认，Esc 取消
function startRenameTag(oldName, el) {
  el.classList.add('editing');
  el.innerHTML = '<input class="tag-rename-input" value="' + esc(oldName) + '" spellcheck="false">';
  const input = el.querySelector('input');
  input.focus();
  input.select();

  let done = false;
  const finish = (commit) => {
    if (done) return;
    done = true;
    el.classList.remove('editing');
    if (commit) {
      const val = input.value.trim().replace(/^#+/, '').replace(/\s+/g, ' ');
      if (val && val !== oldName) {
        renameTag(oldName, val);
        return;
      }
    }
    renderTags(); // 未改名：恢复列表（保持筛选高亮）
  };
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') finish(true);
    else if (e.key === 'Escape') finish(false);
  });
  input.addEventListener('blur', () => finish(true));
}

// 全局重命名：所有笔记中的旧标签改为新标签（同名则合并）
function renameTag(oldName, newName) {
  newName = (newName || '').trim().replace(/^#+/, '').replace(/\s+/g, ' ');
  if (!newName || newName === oldName) return;
  for (const n of state.notes) {
    if ((n.tags || []).includes(oldName)) {
      n.tags = n.tags.filter(t => t !== oldName);
      if (!n.tags.includes(newName)) n.tags.push(newName);
      n.updatedAt = Date.now(); // 标签变更也算内容变更：让增量保存能看到
      markNote(n.id);
    }
  }
  if (activeTag === oldName) activeTag = newName; // 筛选状态跟随改名
  save();
  renderTags();
  renderNotebooks();
  renderNotes();
  renderTagChips(currentNote());
  toast('标签已重命名为 #' + newName);
}

// 侧栏全局删除标签：元数据标签与正文行内 #标签使用同一语义，确保删除后不会重新出现在侧栏。
// 精确匹配，不连带删除“父标签/子标签”；受影响的每篇笔记都进入既有增量保存与版本历史链路。
async function deleteTagEverywhere(tag) {
  const affected = state.notes.filter(n =>
    (n.tags || []).includes(tag) || inlineTagsOf(n.content).includes(tag));
  if (!affected.length) {
    toast('这是标签分组，未找到完全匹配的 #' + tag + ' 标签');
    return;
  }
  const hasChildren = state.notes.some(n => noteTags(n).some(t => t.startsWith(tag + '/')));
  const childHint = hasChildren ? '\n#' + tag + '/… 子标签将保留。' : '';
  const ok = await uiConfirm({
    title: '删除标签 #' + tag + '？',
    message: '该标签用于 ' + affected.length + ' 篇笔记。\n删除后只会移除标签，不会删除笔记。' + childHint,
    danger: true,
    confirmText: '删除标签',
  });
  if (!ok) return;
  const now = Date.now();
  for (const note of affected) {
    note.tags = (note.tags || []).filter(t => t !== tag);
    note.content = stripInlineTag(note.content, tag);
    note.updatedAt = now;
    markNote(note.id);
  }
  if (activeTag === tag) activeTag = null;
  normalizeActiveTag();
  save();
  renderTags();
  renderNotebooks();
  renderNotes();
  renderEditor();
  toast('已从 ' + affected.length + ' 篇笔记中移除 #' + tag);
}

/* ================= 阶段一：回收站 / 版本历史 / 附件上传（2026-09-11） ================= */

const TRASH_TTL_DAYS = 30; // 与服务端 TRASH_TTL_MS 一致，仅用于「剩余天数」展示

// ---- 回收站 ----
async function refreshTrashList() {
  const box = $('#trashList');
  if (!box) return;
  try {
    const d = await apiFetch('/api/trash');
    const el = $('#trashCount');
    if (el) el.textContent = (d.items || []).length;
    if (!(d.items || []).length) {
      box.innerHTML = '<div class="trash-empty">回收站是空的</div>';
      return;
    }
    box.innerHTML = '';
    // 第六轮 I3：回收站批量工具条
    const bar = document.createElement('div');
    bar.className = 'selbar';
    bar.innerHTML =
      '<span class="cnt">批量操作</span>' +
      '<button class="act" data-act="restore-sel">恢复所选</button>' +
      '<button class="act danger" data-act="purge-sel">彻底删除所选</button>' +
      '<span class="sp"></span>' +
      '<button class="act" data-act="sel-all">全选</button>';
    bar.addEventListener('click', (e) => {
      const act = e.target.closest('[data-act]');
      if (!act) return;
      const ids = [...box.querySelectorAll('.trash-cb:checked')].map(c => c.dataset.id);
      if (act.dataset.act === 'sel-all') {
        box.querySelectorAll('.trash-cb').forEach(c => { c.checked = true; });
        return;
      }
      if (!ids.length) { toast('先勾选要操作的笔记'); return; }
      if (act.dataset.act === 'restore-sel') {
        (async () => {
          let failed = 0;
          for (const id of ids) {
            try { await apiFetch('/api/trash/' + id + '/restore', { method: 'POST' }); } catch (err) { failed++; }
          }
          // R6 审计 P2：失败必须如实回话（红线10）——旧实现逐条吞错后仍按所选数虚报成功；
          // reload 失败也曾是 unhandled rejection，界面停在旧列表毫无提示。
          try {
            await reloadAllFromServer();
            refreshTrashList();
          } catch (err) { toast('操作已完成，但刷新失败：' + (err.message || '') + '，请手动刷新'); return; }
          toast(failed ? ('已恢复 ' + (ids.length - failed) + ' 篇，' + failed + ' 篇失败请重试') : ('已恢复 ' + ids.length + ' 篇'));
        })();
      } else {
        uiConfirm({ title: '彻底删除 ' + ids.length + ' 篇？', message: '不可恢复。', danger: true, confirmText: '彻底删除' }).then(ok => {
          if (!ok) return;
          (async () => {
            let failed = 0;
            for (const id of ids) {
              try { await apiFetch('/api/trash/' + id, { method: 'DELETE' }); } catch (err) { failed++; }
            }
            try {
              await reloadAllFromServer();
              refreshTrashList();
            } catch (err) { toast('操作已完成，但刷新失败：' + (err.message || '') + '，请手动刷新'); return; }
            toast(failed ? ('已彻底删除 ' + (ids.length - failed) + ' 篇，' + failed + ' 篇失败请重试') : ('已彻底删除 ' + ids.length + ' 篇'));
          })();
        });
      }
    });
    box.appendChild(bar);
    for (const it of d.items) {
      const left = Math.max(0, Math.ceil((it.deletedAt + TRASH_TTL_DAYS * 86400e3 - Date.now()) / 86400e3));
      const row = document.createElement('div');
      row.className = 'trash-item';
      row.innerHTML =
        '<input type="checkbox" class="task-cb trash-cb" data-id="' + esc(it.id) + '">' +
        '<div class="trash-item-main">' +
          '<div class="trash-item-title">' + esc(it.title || '无标题笔记') + '</div>' +
          '<div class="trash-item-meta">删除于 ' + relativeTime(it.deletedAt) + ' · ' +
            (left <= 3 ? '<span class="soon">' : '') + left + ' 天后自动清除' + (left <= 3 ? '</span>' : '') + '</div>' +
        '</div>' +
        '<button class="ghost-btn" data-act="restore" data-id="' + esc(it.id) + '">恢复</button>' +
        '<button class="ghost-btn danger" data-act="purge" data-id="' + esc(it.id) + '">彻底删除</button>';
      box.appendChild(row);
    }
  } catch (e) {
    box.innerHTML = '<div class="trash-empty">加载失败：' + esc(e.message || '') + '</div>';
  }
}

function openTrashModal() {
  $('#trashModal').hidden = false;
  refreshTrashList();
}

/* ================= 阶段二：双向链接 / 反链（2026-09-11） ================= */

// meta 行链接统计 + 反链 tab 内容（fire-and-forget；失败按无反链显示，不静默假成功也不阻塞编辑）
function updateLinkMeta(note) {
  if (!note) return;
  const links = (String(note.content || '').match(/\[\[([^\[\]]+?)\]\]/g) || []).length;
  const panel = $('#backlinkPanel');
  if (panel) panel.textContent = '正在查找反链…';
  apiFetch('/api/notes/' + note.id + '/backlinks').then(d => {
    // 迟到响应守卫：快速切笔记后 A 的反链响应不得写进 B 的 meta 行（审计 R4 #16）
    const cur = currentNote();
    if (!cur || cur.id !== note.id) return;
    const items = d.items || [];
    const ml = $('#metaLinks');
    if (ml) ml.textContent = links + ' 链接 · ' + items.length + ' 反链';
    if (!panel) return;
    panel.innerHTML = items.length
      ? items.map(it =>
          '<button type="button" class="backlink-item" data-id="' + esc(it.id) + '"><div class="t"><svg class="ic ic-in"><use href="#i-folder"/></svg> ' + esc(it.title) + '</div>' +
          (it.line ? '<div class="s">' + esc(it.line) + '</div>' : '') + '</button>').join('')
      : '<div class="backlink-empty">还没有笔记引用本文</div>';
    // Round31 W2：反链 tab 徽标 + 图谱统计卡
    if (typeof setCtxBadge === 'function') setCtxBadge('backlinks', items.length);
    const gb = $('#gsBacklinks');
    if (gb) gb.textContent = String(items.length);
    const go = $('#gsOutgoing');
    if (go) go.textContent = String(links);
  }).catch(() => {
    if (currentNote()?.id !== note.id) return;
    if (panel) panel.textContent = '反链加载失败，请重新打开笔记';
    if (typeof setCtxBadge === 'function') setCtxBadge('backlinks', 0);
  });
}
