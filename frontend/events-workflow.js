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

function noteMoreButton(row) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'note-more icon-btn';
  button.dataset.id = row.dataset.id;
  button.title = '更多操作';
  button.setAttribute('aria-label', '更多操作：' + (row.querySelector('.note-title, .t')?.textContent || '无标题笔记'));
  button.setAttribute('aria-expanded', 'false');
  button.innerHTML = '<svg class="ic" aria-hidden="true"><use href="#i-more"/></svg>';
  return button;
}

// 保持原有原生行按钮，更多操作作为同级按钮，避免嵌套可交互元素。
function renderNoteWorkflow(renderContent) {
  const list = $('#noteList');
  const select = $('#btnSelectNotes');
  const active = document.activeElement;
  const focused = list.contains(active) ? active : null;
  const scroll = list.scrollTop;
  renderContent();
  const heading = $('#noteListTitle');
  if (heading) {
    const scope = activeTag ? '标签筛选' : showAllNotes ? '全部笔记' : currentNotebook()?.name;
    heading.textContent = searchQuery.trim() ? '搜索结果' : scope || '笔记';
    heading.title = heading.textContent;
  }
  const rows = visibleNoteRows();
  const ids = new Set(rows.map(r => r.dataset.id));
  for (const id of selIds) if (!ids.has(id)) selIds.delete(id);
  if (!ids.has(selAnchorId)) selAnchorId = null;
  if (!rows.length) clearNoteSelection();
  const selecting = isSelectingNotes();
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
  for (const row of rows) {
    const wrapper = document.createElement('div');
    wrapper.className = 'note-row';
    wrapper.setAttribute('role', 'listitem');
    row.replaceWith(wrapper);
    wrapper.appendChild(row);
    if (selecting) {
      row.draggable = false;
      row.classList.add('with-cb');
      row.setAttribute('aria-pressed', String(selIds.has(row.dataset.id)));
    } else wrapper.appendChild(noteMoreButton(row));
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

function moveRefreshedNoteRow(row, list) {
  if (midView !== 'list' && !activeTag) { renderNotes(); return; }
  const wrapper = row.closest('.note-row');
  if (!wrapper) { renderNotes(); return; }
  const more = wrapper.querySelector('.note-more');
  if (more) more.setAttribute('aria-label', '更多操作：' + row.querySelector('.note-title').textContent);
  // 置顶与更新时间由 store.sortNotes 统一决定。移动整个包装，保留操作按钮和选择栏。
  const note = noteById(row.dataset.id);
  const rows = visibleNoteRows();
  const first = rows.find(other => {
    if (other === row) return false;
    const sibling = noteById(other.dataset.id);
    return sibling && sortNotes([sibling, note])[0] === note;
  });
  const next = first?.closest('.note-row') || null;
  if (wrapper.nextElementSibling !== next) list.insertBefore(wrapper, next);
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
