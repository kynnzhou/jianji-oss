'use strict';

// 与服务端确认过的版本独立于打字时的本地 updatedAt。只在读到服务端快照或写入回执时更新。
let confirmedNoteVersions = new Map();
let syncRevision = 0;
let refreshSequence = 0;
let _saveQueued = false;
let _activeSavePromise = Promise.resolve();

function rememberServerNotes(notes) {
  confirmedNoteVersions = new Map(notes.map(n => [n.id, n.updatedAt]));
}

function resetSyncSession() {
  saveEpoch++;
  _saveQueued = recoveryWarningShown = false;
  savingBody = null;
  _activeSavePromise = Promise.resolve();
  clearTimeout(recoveryTimer);
  clearDirty();
  rememberServerNotes(currentUser ? state.notes : []);
}

// 恢复、导入和实时刷新共用同一份待写快照。等待期间若有提交完成，旧 GET 无法知道该提交，需要重拉。
async function fetchNoteSnapshot() {
  const epoch = saveEpoch, seq = ++refreshSequence;
  for (;;) {
    const revision = syncRevision;
    const remote = await apiFetch('/api/notes');
    if (!currentUser || epoch !== saveEpoch || seq !== refreshSequence) return null;
    if (revision !== syncRevision) continue;
    if (!Array.isArray(remote?.notes) || !Array.isArray(remote.notebooks)) throw new Error('未能读取完整的笔记列表');
    return { remote, epoch, seq, revision };
  }
}

function applyNoteSnapshot(snapshot) {
  if (!snapshot || snapshot.epoch !== saveEpoch || snapshot.seq !== refreshSequence || !currentUser) return false;
  if (snapshot.revision !== syncRevision) return false;
  const { remote } = snapshot;
  const pending = recoveryBody();
  const books = new Map(remote.notebooks.map(n => [n.id, n]));
  const notes = new Map(remote.notes.map(n => [n.id, n]));
  for (const book of pending.upsertNotebooks) books.set(book.id, book);
  for (const note of pending.upsertNotes) {
    notes.set(note.id, note);
    // 远端删除了所属笔记本时仍保留本机入口，让用户能找回、移动或导出草稿。
    const book = notebookById(note.notebookId);
    if (book && !books.has(book.id)) books.set(book.id, book);
  }
  for (const id of pending.deleteNoteIds) notes.delete(id);
  for (const id of pending.deleteNotebookIds) books.delete(id);
  const removed = new Set(pending.deleteNotebookIds);
  const merged = [...notes.values()].filter(n => !removed.has(n.notebookId));
  if (!books.size && merged.length) throw new Error('缺少笔记本，已保留当前内容');
  rememberServerNotes(remote.notes);
  state = normalizeState({ notebooks: [...books.values()], notes: merged });
  if (!notebookById(currentNotebookId)) currentNotebookId = state.notebooks[0].id;
  if (currentNoteId && !currentNote()) currentNoteId = null;
  normalizeActiveTag();
  return true;
}

async function reloadAllFromServer() {
  const snapshot = await fetchNoteSnapshot();
  if (!applyNoteSnapshot(snapshot)) return;
  if (savingBody || hasPendingChanges()) persistRecovery();
  renderAll();
}

// 仅重排未确认项。后续编辑或恢复的优先级高于旧删除，后续删除的优先级高于旧正文。
function requeueBatch(body, failed, rejected) {
  for (const note of failed) if (!dirty.delNotes.has(note.id) && noteById(note.id)) dirty.notes.add(note.id);
  for (const book of body.upsertNotebooks) {
    if ((!rejected || rejected.has(book.id)) && !dirty.delNotebooks.has(book.id)) dirty.notebooks.add(book.id);
  }
  for (const id of body.deleteNoteIds) {
    if (rejected && !rejected.has(id)) continue;
    if (dirty.notes.has(id) || dirty.delNotes.has(id)) continue;
    dirty.delNotes.add(id);
    const version = body.deleteNoteVersions[id];
    if (Number.isSafeInteger(version)) dirty.delNoteVersions.set(id, version);
  }
  for (const id of body.deleteNotebookIds) {
    if ((!rejected || rejected.has(id)) && !dirty.notebooks.has(id)) dirty.delNotebooks.add(id);
  }
}

function save(opts) {
  if (!currentUser) return Promise.resolve();
  if (!hasPendingChanges()) return _activeSavePromise;
  if (savingBody) { _saveQueued = true; return _activeSavePromise; }
  const epoch = saveEpoch;
  const body = { ...recoveryBody(), client: 'web' };
  const ids = body.upsertNotes.map(n => n.id);
  clearDirty();
  savingBody = body;
  const local = persistRecovery();
  emitSaveState('saving');
  emitSaveBatch(ids, 'saving', local);
  const req = { method: 'POST', body };
  if (opts?.keepalive) req.keepalive = true;
  _activeSavePromise = apiFetch('/api/notes/sync', req).then(result => {
    if (!currentUser || epoch !== saveEpoch) return;
    savingBody = null;
    syncRevision++;
    const { applied = {}, noteVersions = {} } = result;
    const staleDeletes = new Set(applied.staleDeleteNoteIds || []);
    const rejected = new Set(applied.rejected || []);
    const conflict = applied.stale > staleDeletes.size || rejected.size > 0;
    const failed = [], saved = [];
    for (const note of body.upsertNotes) {
      const id = note.id, v = noteVersions[id];
      if (conflict && !Number.isSafeInteger(v)) { failed.push(note); continue; }
      saved.push(id);
      if (!Number.isSafeInteger(v)) continue;
      confirmedNoteVersions.set(id, v);
      if (dirty.delNotes.has(id)) dirty.delNoteVersions.set(id, v);
      const current = noteById(id);
      if (current) current.updatedAt = dirty.notes.has(id) ? Math.max(v, current.updatedAt) : v;
    }
    if (conflict) requeueBatch(body, failed, rejected);
    const kept = persistRecovery();
    emitSaveBatch(saved, 'saved', kept);
    emitSaveBatch(failed.map(n => n.id), 'error', kept);
    if (typeof liveAlignVersion === 'function') liveAlignVersion(result.v);
    if (!conflict) lastSaveSuccessAt = Date.now();
    emitSaveState(conflict ? 'error' : hasPendingChanges() ? 'dirty' : 'saved');
    if (conflict && kept) toast('部分改动与服务器版本冲突，本机草稿已保留');
    if (staleDeletes.size) {
      // 过期的删除是终态。重新展示服务器版本，不给旧操作换版本再删一次。
      toast('部分笔记已变化，已取消过期的删除操作');
      reloadAllFromServer().catch(() => {
        if (epoch === saveEpoch) toast('已取消过期删除，请重新同步笔记列表');
      });
    }
    const again = _saveQueued;
    _saveQueued = false;
    if (again && !conflict && hasPendingChanges()) return save();
  }, () => {
    if (!currentUser || epoch !== saveEpoch) return;
    savingBody = null;
    _saveQueued = false;
    requeueBatch(body, body.upsertNotes);
    const kept = persistRecovery();
    emitSaveBatch(ids, 'error', kept);
    if (kept) toast('保存失败，改动已保留在本机，联网后将重试');
    emitSaveState('error');
  });
  return _activeSavePromise;
}
