/* =========================================================================
 * 简记 · events-list.js —— 中栏列表域：导航/视图切换/搜索/相关笔记检索/
 * 搜索框键盘导航（Round28 W1 自 events.js 按域拆分，逐字搬移不改逻辑；
 * 多选/拖拽/右键在 events-selection.js）
 * ========================================================================= */
'use strict';

/* ------------------------- 相关笔记（阶段2） ------------------------- */
// 按当前笔记标题做服务端全文检索（复用 /api/notes/<id>/related）
async function loadRelatedNotes(panel) {
  const note = currentNote();
  if (!note || !panel) return;
  panel.innerHTML = '<div class="backlink-empty">检索中…</div>';
  try {
    const d = await apiFetch('/api/notes/' + note.id + '/related');
    // 切换笔记后，旧请求的迟到响应不能覆盖当前上下文面板。
    if (note.id !== currentNote()?.id) return;
    const items = d.items || [];
    // Round31 W2：相关 tab 徽标 + 图谱统计卡
    if (typeof setCtxBadge === 'function') setCtxBadge('related', items.length);
    const gr = $('#gsRelated');
    if (gr) gr.textContent = String(items.length);
    panel.innerHTML = items.length
      ? items.map(it =>
          '<div class="backlink-item related-item" data-id="' + esc(it.id) + '" title="点击打开">' +
          '<div class="t"><svg class="ic ic-in"><use href="#i-file"/></svg> ' + esc(it.title) + '</div>' +
          (it.snippet ? '<div class="s">' + esc(String(it.snippet).slice(0, 80)) + '</div>' : '') + '</div>').join('')
      : '<div class="backlink-empty">没有找到相关笔记（按标题检索）</div>';
  } catch (e) {
    if (note.id !== currentNote()?.id) return;
    panel.innerHTML = '<div class="backlink-empty">检索失败：' + esc(e.message || '') + '</div>';
  }
}

/* ---- I4：搜索框键盘导航（Esc 清空 / ↑↓ 导航 / Enter 打开） ---- */
let searchSelIdx = -1;

function bindSearchKeys() {
  const input = document.getElementById('searchInput');
  if (!input) return;
  const rows = visibleNoteRows;
  const paint = () => rows().forEach((r, i) => r.classList.toggle('search-sel', i === searchSelIdx));
  input.addEventListener('keydown', (e) => {
    if (e.isComposing || !searchQuery.trim()) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      input.value = '';
      searchSelIdx = -1;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.blur();
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const r = rows();
      if (!r.length) return;
      searchSelIdx = e.key === 'ArrowDown' ? Math.min(searchSelIdx + 1, r.length - 1) : Math.max(searchSelIdx - 1, 0);
      paint();
      r[searchSelIdx].scrollIntoView({ block: 'nearest' });
    } else if (e.key === 'Enter') {
      const r = rows();
      const target = r[Math.max(0, Math.min(searchSelIdx, r.length - 1))] || r[0];
      if (target) {
        e.preventDefault();
        openListNote(target.dataset.id);
        input.blur();
      }
    }
  });
  input.addEventListener('input', () => { searchSelIdx = -1; });
}

/* ------------------------- 绑定（由 events.js init() 调用） ------------------------- */
function initListBindings() {
  $('#btnAllNotes').addEventListener('click', () => {
    sweepEmptyDraft();
    showAllNotes = true;
    activeTag = null;
    currentNoteId = null;
    staggerNext = true; // 丙-2：「全部笔记」也是换视图
    resetSearch(); // 阶段一：同时清服务端搜索结果
    if (typeof urlSyncMarkPush === 'function') urlSyncMarkPush();
    renderAll();
    showMobilePane('mid');
  });
  $('#btnAddNotebook').addEventListener('click', addNotebook);
  $('#btnAddNote').addEventListener('click', addNote);
  $('#btnDeleteNote').addEventListener('click', () => {
    const note = currentNote();
    if (note) deleteNote(note.id);
  });
  $('#tagChipClear').addEventListener('click', clearTagFilter);
  // 阶段3：中栏三视图切换（切换视图时清搜索/筛选，回到浏览态）
  $('#viewSwitch').addEventListener('click', (e) => {
    const btn = e.target.closest ? e.target.closest('button[data-view]') : null;
    if (!btn) return;
    midView = btn.dataset.view;
    try { localStorage.setItem('jianji.midView', midView); } catch (err) { /* 忽略 */ }
    if (searchQuery || searchHits || activeTag) {
      activeTag = null;
      resetSearch();
    }
    calSelected = '';
    renderTags();
    renderNotebooks();
    renderNotes();
  });
  // 阶段3：日历视图交互（事件委托：切月 / 选日）
  $('#noteList').addEventListener('click', (e) => {
    if (midView !== 'calendar') return;
    if (e.target.id === 'calPrev' || (e.target.closest && e.target.closest('#calPrev'))) {
      calMonth--; if (calMonth < 0) { calMonth = 11; calYear--; }
      calSelected = '';
      renderNotes();
      return;
    }
    if (e.target.id === 'calNext' || (e.target.closest && e.target.closest('#calNext'))) {
      calMonth++; if (calMonth > 11) { calMonth = 0; calYear++; }
      calSelected = '';
      renderNotes();
      return;
    }
    const day = e.target.closest ? e.target.closest('button[data-day]') : null;
    if (day) {
      calSelected = (calSelected === day.dataset.day) ? '' : day.dataset.day;
      renderNotes();
    }
  });
  // 搜索（阶段一：250ms 防抖走服务端全文检索；失败降级原内存过滤）
  const searchInput = $('#searchInput');
  searchInput.addEventListener('input', (e) => {
    searchQuery = e.target.value;
    const q = searchQuery.trim();
    $('#searchScopes').hidden = !q && document.activeElement !== searchInput;
    if (!q) {
      searchHits = null;
      searchDegradeWarned = false; // 清空即退出降级态：下一次真降级要重新提醒
      serverSearchSeq++; // 使在途的旧搜索作废：迟到的响应不得把已清空的结果「复活」
      renderNotes();
      return;
    }
    // 输入立刻切换到本地命中，防抖期间按 Enter 也不能打开上一次查询的结果。
    searchHits = null;
    searchSelIdx = -1;
    renderNotes();
    clearTimeout(searchTimer);
    const seq = ++serverSearchSeq; // 序号防乱序：慢请求的旧结果不得覆盖新结果
    searchTimer = setTimeout(async () => {
      try {
        let url = '/api/search?q=' + encodeURIComponent(q);
        if (activeTag) url += '&tag=' + encodeURIComponent(activeTag);
        url += '&scope=' + encodeURIComponent(searchScope);
        const d = await apiFetch(url);
        if (seq !== serverSearchSeq) return;
        searchHits = d.hits;
        searchDegradeWarned = false;
      } catch (err) {
        if (seq !== serverSearchSeq) return;
        searchHits = null; // 服务端不可用 → 降级为原「标题/内容内存过滤」
        // 2026-09-30 审计 F3（红线⑩）：降级后的结果看着和「正文里就是没有」一模一样，
        // 用户会以为笔记丢了。按「进入降级态」计一次提示，不随击键刷屏。
        if (!searchDegradeWarned) {
          searchDegradeWarned = true;
          toast('服务端全文搜索暂不可用，下面只是本地标题/正文匹配，结果可能不全');
        }
      }
      renderNotes();
    }, 250);
  });
  searchInput.addEventListener('focus', () => { $('#searchScopes').hidden = false; });
  searchInput.addEventListener('blur', () => setTimeout(() => {
    if (!searchQuery.trim() && !$('#searchScopes').contains(document.activeElement)) $('#searchScopes').hidden = true;
  }, 100));
  $('#searchScopes').addEventListener('click', (e) => {
    const button = e.target.closest('[data-search-scope]');
    if (!button) return;
    searchScope = button.dataset.searchScope || 'all';
    $('#searchScopes').querySelectorAll('[data-search-scope]').forEach(b => {
      b.classList.toggle('on', b === button);
      b.setAttribute('aria-pressed', b === button ? 'true' : 'false'); // 审计 R4
    });
    if (searchQuery.trim()) searchInput.dispatchEvent(new Event('input'));
    else searchInput.focus();
  });
}
