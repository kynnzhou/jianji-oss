'use strict';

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
