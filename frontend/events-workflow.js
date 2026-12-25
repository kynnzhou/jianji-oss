'use strict';

// 所有列表（含服务端命中、时间轴和日历）共享打开、选择与更多操作。
const noteListRowSelector = '.note-item[data-id], .tl-item[data-id]';
function visibleNoteRows() {
  return Array.from($('#noteList').querySelectorAll(noteListRowSelector));
}

function openListNote(id) {
  clearNoteSelection();
  openNote(id, searchQuery.trim() || null);
}

function handleNoteListClick(e) {
  const more = e.target.closest('.note-more');
  if (more) {
    const rect = more.getBoundingClientRect();
    openNoteActions(more.dataset.id, rect.left, rect.bottom + 3, more);
    return;
  }
  const row = e.target.closest(noteListRowSelector);
  if (!row) return;
  const id = row.dataset.id;
  if (e.shiftKey && selAnchorId) rangeSelectTo(id);
  else if (isSelectingNotes() || e.ctrlKey || e.metaKey) toggleSelId(id);
  else openListNote(id);
}

// Vue 负责行、选择标记与更多按钮；这里维护焦点、滚动和批量动作。
function renderNoteWorkflow(renderContent) {
  const list = $('#noteList');
  const select = $('#btnSelectNotes');
  const active = document.activeElement;
  const focused = list.contains(active) ? active : null;
  const scroll = list.scrollTop;
  const model = renderContent();
  list.querySelector('.selbar')?.remove();
  const heading = $('#noteListTitle');
  if (heading) {
    const scope = activeTag ? '标签筛选' : showAllNotes ? '全部笔记' : currentNotebook()?.name;
    heading.textContent = searchQuery.trim() ? '搜索结果' : scope || '笔记';
    heading.title = heading.textContent;
  }
  const ids = new Set(model.rows.map(r => r.id));
  for (const id of selIds) if (!ids.has(id)) selIds.delete(id);
  if (!ids.has(selAnchorId)) selAnchorId = null;
  if (!ids.size) clearNoteSelection();
  const selecting = isSelectingNotes();
  JianjiWorkspace.notes(list, {...model, current:currentNoteId, selecting, selected:new Set(selIds)});
  const rows = visibleNoteRows();
  select.disabled = !rows.length;
  select.setAttribute('aria-pressed', String(selecting));
  select.textContent = selecting ? '退出选择' : '选择';
  select.title = selecting ? '退出选择（Esc）' : '批量选择笔记（空格勾选，Esc 退出）';
  if (selecting) {
    const bar = buildSelBar();
    bar.querySelector('.cnt').setAttribute('role', 'status');
    if (!selIds.size) bar.querySelectorAll('[data-a]:not([data-a="all"]):not([data-a="cancel"])').forEach(b => b.disabled = true);
    list.prepend(bar);
  }
  // 鼠标、Space 和服务端异步替换都会重建列表；按 ID 还原焦点而非按下标。
  if (focused) {
    const row = rows.find(el => el.dataset.id === focused.dataset.id);
    const target = focused.classList.contains('note-more') ? row?.nextElementSibling : row;
    const action = focused.dataset.a && list.querySelector(`[data-a="${focused.dataset.a}"]`);
    list.scrollTop = scroll;
    (target || action || select).focus({ preventScroll: true });
    if (row) row.scrollIntoView({ block: 'nearest' });
  }
}

function bindNoteWorkflow() {
  $('#btnSelectNotes').addEventListener('click', () => {
    if (isSelectingNotes()) { exitSelection(); return; }
    selectionMode = true;
    renderNotes();
    visibleNoteRows()[0]?.focus();
  });
  $('#noteList').addEventListener('keydown', e => {
    const row = e.target.closest(noteListRowSelector);
    if (!row || e.isComposing) return;
    if (e.key === ' ') {
      e.preventDefault();
      if (!e.repeat) toggleSelId(row.dataset.id);
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const rows = visibleNoteRows();
      rows[rows.indexOf(row) + (e.key === 'ArrowDown' ? 1 : -1)]?.focus();
    }
  });
}
