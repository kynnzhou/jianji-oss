'use strict';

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

function renderNotebooks() {
  const list = $('#notebookList');

  // 「全部笔记」入口：计数（按本机隐藏偏好过滤）+ 高亮状态 + 全部恢复按钮
  const allBtn = $('#btnAllNotes');
  if (allBtn) {
    const cnt = $('#allNotesCount');
    if (cnt) cnt.textContent = typeof readingCountAllNotes === 'function' ? readingCountAllNotes(state.notes) : state.notes.length;
    allBtn.classList.toggle('active', showAllNotes && !activeTag);
  }
  const restoreBtn = $('#btnRestoreHiddenBooks');
  if (restoreBtn) restoreBtn.hidden = !(typeof readingHasHiddenNotebooks === 'function' && readingHasHiddenNotebooks());
  const counts = new Map();
  for (const n of state.notes) counts.set(n.notebookId, (counts.get(n.notebookId) || 0) + 1);
  JianjiWorkspace.books(list, {
    current: currentNotebookId,
    books: state.notebooks.map(item => ({
      id: item.id, name: item.name, count: counts.get(item.id) || 0,
      hidden: typeof readingIsNotebookHidden === 'function' && readingIsNotebookHidden(item.id),
      mark: typeof notebookAiExcludedMark === 'function' ? notebookAiExcludedMark(item) : '',
    })),
    toggle: typeof readingToggleNotebook === 'function' ? readingToggleNotebook : undefined,
    remove: deleteNotebook, rename: promptRenameNotebook,
    open(id) {
      sweepEmptyDraft(); currentNotebookId = id; currentNoteId = null;
      resetSearch(); activeTag = null; showAllNotes = false; staggerNext = true;
      if (typeof urlSyncMarkPush === 'function') urlSyncMarkPush();
      renderAll(); showMobilePane('mid');
    },
  });
}

async function promptRenameNotebook(item) {
  const name = await uiPrompt({ title: '重命名笔记本', label: '新名称（原「' + item.name + '」）', value: item.name, confirmText: '重命名' });
  if (name) renameNotebook(item.id, name);
}

function renderTags() {
  const list = $('#tagList');
  if (!list) return;
  const tags = allTags();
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
  JianjiWorkspace.tags(list, {rows, active:activeTag, hue:tagHue, select:setActiveTag, rename:renameTag});
}

