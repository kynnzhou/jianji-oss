/* =========================================================================
 * 简记 · events-selection.js —— 多选/拖拽/右键菜单域
 * （Round28 W1 自 events-list 拆出，函数体逐字搬移不改逻辑）
 * ========================================================================= */
'use strict';

/* ---- I3：多选批量 ---- */
const selIds = new Set();
let selAnchorId = null;
let selectionMode = false;

function isSelectingNotes() { return selectionMode || selIds.size > 0; }

function toggleSelId(id, force) {
  if (force === true) selIds.add(id);
  else if (force === false) selIds.delete(id);
  else if (selIds.has(id)) selIds.delete(id);
  else selIds.add(id);
  selAnchorId = id;
  renderNotes();
}

function rangeSelectTo(id) {
  const ids = visibleNoteRows().map(r => r.dataset.id);
  const a = ids.indexOf(selAnchorId), b = ids.indexOf(id);
  if (a < 0 || b < 0) { selIds.add(id); renderNotes(); return; }
  for (let k = Math.min(a, b); k <= Math.max(a, b); k++) selIds.add(ids[k]);
  renderNotes();
}

function clearNoteSelection() {
  selectionMode = false;
  selIds.clear();
  selAnchorId = null;
}

function exitSelection() {
  const restore = document.activeElement?.closest('#noteList, #btnSelectNotes');
  clearNoteSelection();
  renderNotes();
  if (restore) $('#btnSelectNotes').focus();
}

function moveNotesTo(ids, nbId) {
  let moved = 0;
  for (const id of ids) {
    const n = noteById(id);
    if (n && n.notebookId !== nbId) { n.notebookId = nbId; markNote(id); moved++; }
  }
  if (moved) { save(); exitSelection(); renderAll(); toast('已移动 ' + moved + ' 篇笔记'); }
  else { exitSelection(); toast('所选笔记已在该笔记本'); } // 零变更也要退出多选并给反馈（审计 Low）
}

function addTagToNotes(ids) {
  uiPrompt({ title: '批量添加标签', label: '标签名（可用 / 分层）', confirmText: '添加' }).then(name => {
    name = String(name || '').trim().replace(/^#/, '');
    if (!name) return;
    let n = 0;
    for (const id of ids) {
      const note = noteById(id);
      if (note && !note.tags.includes(name)) { note.tags.push(name); markNote(id); n++; }
    }
    if (n) { save(); exitSelection(); renderAll(); toast('已为 ' + n + ' 篇笔记添加 #' + name); }
    else { exitSelection(); toast('所选笔记均已带该标签'); } // 零变更也要退出多选并给反馈（审计 Low）
  }).catch(() => {});
}

function deleteNotesBatch(ids) {
  uiConfirm({ title: '删除 ' + ids.length + ' 篇笔记？', message: '将移入回收站，30 天内可恢复。', danger: true, confirmText: '删除' }).then(ok => {
    if (!ok) return;
    for (const id of ids) {
      if (currentNoteId === id) currentNoteId = null;
      // 同步从本地列表移除（审计 #12）：只标 dirty 的话 renderAll 后被删笔记仍躺在列表里，
      // 要等 SSE 触发整库刷新才消失
      const idx = state.notes.findIndex(n => n.id === id);
      if (idx >= 0) {
        const note = state.notes[idx];
        markNoteDeleted(id, note.updatedAt); // 先记录删除前的版本，再移除本地行
        state.notes.splice(idx, 1);
      }
    }
    save();
    exitSelection();
    normalizeActiveTag();
    renderAll();
    refreshTrashCount();
    toast('已移入回收站 ' + ids.length + ' 篇');
  }).catch(() => {});
}

function selectAllVisible() {
  visibleNoteRows().forEach(r => selIds.add(r.dataset.id));
  renderNotes();
}

/* ---- I5：拖拽（笔记 → 笔记本移动归属；多选时整组移动） ---- */
function bindDragAndDrop() {
  const list = $('#noteList');
  if (!list) return;
  list.addEventListener('dragstart', (e) => {
    const row = e.target.closest && e.target.closest('.note-item');
    if (!row || !row.dataset.id) return;
    const ids = selIds.has(row.dataset.id) ? [...selIds] : [row.dataset.id];
    e.dataTransfer.setData('text/plain', JSON.stringify(ids));
    e.dataTransfer.effectAllowed = 'move';
  });
  const nbList = $('#notebookList');
  if (!nbList) return;
  nbList.addEventListener('dragover', (e) => {
    const nb = e.target.closest && e.target.closest('.notebook-item');
    if (!nb) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    nbList.querySelectorAll('.drop-target').forEach(x => x.classList.remove('drop-target'));
    nb.classList.add('drop-target');
  });
  nbList.addEventListener('dragleave', (e) => {
    const nb = e.target.closest && e.target.closest('.notebook-item');
    if (nb) nb.classList.remove('drop-target');
  });
  nbList.addEventListener('drop', (e) => {
    const nb = e.target.closest && e.target.closest('.notebook-item');
    if (!nb) return;
    e.preventDefault();
    nb.classList.remove('drop-target');
    let ids = [];
    try { ids = JSON.parse(e.dataTransfer.getData('text/plain') || '[]'); } catch (err) { ids = []; }
    if (Array.isArray(ids) && ids.length) moveNotesTo(ids, nb.dataset.id);
  });
}

/* ---- I2：右键上下文菜单 ---- */
let ctxEl = null;

let ctxTrigger = null;
function ctxClose(restore = true) {
  if (!ctxEl) return;
  ctxEl.remove();
  ctxEl = null;
  ctxTrigger?.setAttribute('aria-expanded', 'false');
  if (restore) ctxTrigger?.focus({ preventScroll: true });
  ctxTrigger = null;
}

// 在同一个浮层中进出子列表，触屏和键盘都不依赖悬停或向右的剩余空间。
function ctxOpen(items, x, y, trigger = document.activeElement) {
  ctxClose(false);
  ctxTrigger = trigger?.matches('button') ? trigger : null;
  ctxTrigger?.setAttribute('aria-expanded', 'true');
  const menu = ctxEl = document.createElement('div');
  menu.className = 'ctx-menu';
  menu.setAttribute('role', 'group');
  menu.setAttribute('aria-label', '更多操作');
  document.body.appendChild(menu);
  let back;
  function show(options, parentIndex) {
    menu.replaceChildren();
    back = parentIndex == null ? null : () => show(items);
    if (back) options = [{ icon: 'chevron-left', label: '返回上一级', back }, ...options];
    options.forEach((it, i) => {
      if (it === '-') {
        menu.appendChild(document.createElement('div')).className = 'ctx-sep';
        return;
      }
      const row = document.createElement('button');
      row.type = 'button';
      row.className = 'ctx-it' + (it.danger ? ' danger' : '');
      row.textContent = it.label;
      if (it.icon) row.insertAdjacentHTML('afterbegin', `<svg class="ic" aria-hidden="true"><use href="#i-${esc(it.icon)}"/></svg>`);
      if (it.children) {
        row.disabled = !it.children.length;
        row.insertAdjacentHTML('beforeend', '<svg class="ic ic-in" aria-hidden="true"><use href="#i-chevron-right"/></svg>');
      }
      row.addEventListener('click', () => {
        if (it.back) return it.back();
        if (it.children) return show(it.children, i);
        ctxClose();
        it.fn?.();
      });
      menu.appendChild(row);
    });
    const r = menu.getBoundingClientRect();
    menu.style.left = Math.max(6, Math.min(x, window.innerWidth - r.width - 8)) + 'px';
    menu.style.top = Math.max(6, Math.min(y, window.innerHeight - r.height - 8)) + 'px';
    menu.querySelector('button:enabled')?.focus();
  }
  menu.addEventListener('keydown', e => {
    const buttons = [...menu.querySelectorAll('button:enabled')];
    if (back && ['Escape', 'ArrowLeft'].includes(e.key)) back();
    else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      const i = buttons.indexOf(e.target) + (e.key === 'ArrowDown' ? 1 : -1);
      buttons[(i + buttons.length) % buttons.length].focus();
    } else if (e.key === 'Tab') { ctxClose(); return; }
    else return;
    e.stopPropagation();
    e.preventDefault();
  });
  show(items);
}

async function copyNoteShareLink(id) {
  // 已分享时只读原链接，保留有效期与密码。首次分享先核对目标，再由分享窗口确认公开范围。
  const epoch = saveEpoch;
  let d;
  try {
    d = await apiFetch('/api/notes/' + id + '/share');
    if (epoch !== saveEpoch) return;
    if (!d.shared) {
      if (!noteById(id)) { toast('这篇笔记已不在列表中'); return; }
      if (currentNoteId !== id) openListNote(id);
      if (currentNoteId === id) await openShareModal();
      return;
    }
  } catch (e) { toast(e.message || '获取分享链接失败'); return; }
  const url = location.origin + '/share.html?t=' + d.token;
  const ok = await copyText(url);
  if (!ok) { toast('复制失败，请手动复制'); return; }
  let msg = '分享链接已复制';
  if (d.hasPassword) msg += '（打开时需要访问密码）';
  if (d.expiresAt && d.expiresAt < Date.now()) {
    msg += '。注意：这个分享已过期，打开会显示「已过期」——可在笔记的「分享」里重设有效期';
  }
  toast(msg);
}

function openNoteActions(id, x, y, trigger) {
    const note = noteById(id);
    if (!note) { toast('这篇笔记已不在列表中'); return; }
    ctxOpen([
      { icon: 'note', label: '打开', fn: () => openListNote(note.id) },
      { icon: 'pin', label: note.pinned ? '取消置顶' : '置顶', fn: async () => {
          try {
            await apiFetch('/api/notes/' + note.id + '/pin', { method: 'PUT', body: { pinned: !note.pinned } });
            note.pinned = !note.pinned;
            renderAll();
          } catch (err) { toast(err.message || '操作失败'); }
        } },
      // Round51：不参与 AI（读状态 / 出文字 / 写入全部走 ai-exclusion.js，这里不留分支）
      { icon: 'sparkles', label: selAiExcludeLabel([note.id]), fn: () => setAiExcluded([note.id], !noteAiExcluded(note)) },
      { icon: 'folder', label: '移动到笔记本', children: state.notebooks.filter(nb => nb.id !== note.notebookId)
          .map(nb => ({ icon: 'books', label: nb.name, fn: () => moveNotesTo([note.id], nb.id) })) },
      { icon: 'link', label: '复制分享链接', fn: () => copyNoteShareLink(note.id) },
      '-',
      { icon: 'trash', label: '删除', danger: true, fn: () => deleteNote(note.id) },
    ], x, y, trigger);
}

function bindContextMenus() {
  const list = $('#noteList');
  if (!list) return;
  list.addEventListener('contextmenu', (e) => {
    const row = e.target.closest('.note-item, .tl-item, .note-more');
    if (!row?.dataset.id) return;
    e.preventDefault();
    // 右键唤起时归还原焦点；从「更多」按钮唤起才回到按钮。
    openNoteActions(row.dataset.id, e.clientX, e.clientY, document.activeElement);
  });
  const nbList = $('#notebookList');
  if (nbList) nbList.addEventListener('contextmenu', (e) => {
    const row = e.target.closest('.notebook-item');
    if (!row || !row.dataset.id) return;
    e.preventDefault();
    const nb = state.notebooks.find(x => x.id === row.dataset.id);
    if (!nb) return;
    const nbOff = notebookAiExcluded(nb);
    ctxOpen([
      { icon: 'edit', label: '重命名', fn: () => promptRenameNotebook(nb) },
      { icon: 'sparkles', label: nbOff ? '恢复整本参与 AI' : '整本不参与 AI', fn: () => setNotebookAiExcluded(nb.id, !nbOff) },
      '-',
      { icon: 'trash', label: '删除笔记本', danger: true, fn: () => deleteNotebook(nb.id) },
    ], e.clientX, e.clientY);
  });
  const tagList = $('#tagList');
  if (tagList) tagList.addEventListener('contextmenu', (e) => {
    const row = e.target.closest('.tag-item');
    if (!row || !row.dataset.tag) return;
    e.preventDefault();
    const tag = row.dataset.tag;
    ctxOpen([
      { icon: 'edit', label: '重命名标签', fn: () => {
          uiPrompt({ title: '重命名标签 #' + tag, label: '新标签名', value: tag, confirmText: '重命名' }).then(name => {
            name = String(name || '').trim().replace(/^#/, '');
            if (name && name !== tag) renameTag(tag, name);
          }).catch(() => {});
        } },
      { icon: 'trash', label: '删除标签', danger: true, fn: () => { deleteTagEverywhere(tag); } },
    ], e.clientX, e.clientY);
  });
  document.addEventListener('pointerdown', e => {
    if (ctxEl && !ctxEl.contains(e.target)) ctxClose(false);
  });
  window.addEventListener('resize', () => ctxClose());
}
