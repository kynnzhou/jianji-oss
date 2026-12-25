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
    return {rows:searchHits.map(h => noteRowData(h, true, true)), empty:searchHits.length ? '' : '没有匹配的笔记'};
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
  if (effView === 'timeline') { return renderTimeline(list, notes); }
  if (effView === 'calendar') { return renderCalendar(list); }

  if (!notes.length) {
    const empty = q ? '没有匹配的笔记'
      : activeTag ? '没有带 #' + activeTag + ' 标签的笔记'
      : showAllNotes ? (state.notes.length ? '所有笔记本均已隐藏，可在笔记本旁点击「恢复」。' : '还没有任何笔记，点击「＋」新建')
      : '这个笔记本还是空的';
    return {rows:[], empty};
  }
  list.classList.toggle('stagger', staggerNext);
  staggerNext = false;
  return {rows:notes.map(n => noteRowData(n, !!activeTag || showAllNotes))};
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
      ctxOpen(state.notebooks.map(nb => ({ icon: 'books', label: nb.name, fn: () => moveNotesTo(ids, nb.id) })), r.left, r.bottom + 4);
    }
  });
  return bar;
}

// 单行列表项（列表、局部刷新、日历和搜索共用）。只有 hl 产生的转义高亮允许渲染成 HTML。
function noteRowData(n, showNbName, search = false) {
  const tags = n.tags || [];
  const row = {
    id:n.id, title:n.title, book:showNbName ? notebookById(n.notebookId)?.name : '',
    time:relativeTime(n.updatedAt), tags:tags.slice(0,2).map(name => ({name,hue:tagHue(name)})),
  };
  if (search) {
    const q = searchQuery.trim();
    row.label = n.title || '无标题笔记';
    row.title = hl(q, row.label);
    row.snippet = n.snippet ? hl(q,n.snippet) : '';
    row.hit = (n.hitType || (n.titleHit ? '标题' : '正文')) + '命中';
  } else {
    row.snippet = noteSnippet(n);
    row.pinned = !!n.pinned;
    row.extra = Math.max(0,tags.length-2);
    row.mark = aiExcludedMark(n);
  }
  return row;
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
  if (midView !== 'list' && !activeTag) { renderNotes(); return; }
  const byId = new Map(state.notes.map(n => [n.id,n]));
  const first = visibleNoteRows().find(other => {
    const sibling = byId.get(other.dataset.id);
    return sibling && sibling !== note && sortNotes([sibling,note])[0] === note;
  });
  const data = noteRowData(note, !!activeTag || showAllNotes);
  if (!JianjiWorkspace.refresh($('#noteList'), data, first?.dataset.id || null)) renderNotes();
}

function renderTagChips(note) {
  const wrap = $('#tagChips');
  if (note && wrap) JianjiWorkspace.chips(wrap, {tags:[...(note.tags || [])], hue:tagHue});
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
    JianjiWorkspace.editor(body, {empty:true, create:() => addNote()});
    return;
  }
  JianjiWorkspace.editor(body, {
    title:note.title, time:relativeTime(note.updatedAt), count:charCount(note.content),
    summary:note.aiSummary ? String(note.aiSummary) : '', create:() => addNote(),
    preview:viewMode === 'edit' ? '' : renderMarkdown(note.content),
  });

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
