'use strict';

const UPLOAD_MAX = 10 * 1024 * 1024; // 与服务端 ATTACH_MAX_BYTES 一致

function insertAtCursor(text) {
  if (JJEd.has()) JJEd.insertText(text);
}

function afterContentChanged() {
  if (JJEd.has()) handleEditorDocChange(JJEd.getText());
}

// 占位符由用户删除即取消插入。切换笔记后只在原笔记内替换，绝不回退到当前光标。
function replaceUploadMarker({ epoch, id, marker }, md) {
  if (epoch !== saveEpoch) return false;
  const note = noteById(id);
  if (!note) return false;
  const active = currentNoteId === id && JJEd.has();
  const text = active ? JJEd.getText() : note.content;
  const pos = text.indexOf(marker);
  if (pos < 0) return false;
  const end = pos + marker.length;
  if (active) {
    const sel = JJEd.getSel();
    const shift = x => x <= pos ? x : Math.max(pos + md.length, x + md.length - marker.length);
    JJEd.replaceRange(pos, end, md, shift(sel.start), shift(sel.end));
  } else {
    note.content = text.slice(0, pos) + md + text.slice(end);
    if (!note.titleEdited) note.title = deriveTitle(note.content);
    note.updatedAt = Date.now();
    markNote(id);
    renderNotes();
  }
  save();
  return true;
}

async function uploadToServer(file, task) {
  const name = file.name || ('粘贴图片.' + (file.type?.split('/')[1] || 'png'));
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 60000);
  let md;
  try {
    const res = await fetch(API_BASE + '/api/attachments/' + encodeURIComponent(name), {
      method: 'POST', signal: ctl.signal,
      headers: { 'Content-Type': 'application/octet-stream', 'X-Jianji-CSRF': '1' }, body: file,
    });
    const d = await res.json().catch(() => null);
    if (!res.ok || !d?.ok || !d.url) throw new Error(d?.detail || ('HTTP ' + res.status));
    md = file.type?.startsWith('image/') ? '![](' + d.url + ')' : '[' + name + '](' + d.url + ')';
  } catch (e) {
    if (task.epoch === saveEpoch) {
      replaceUploadMarker(task, '');
      toast('上传失败：' + (e.message || '网络异常'));
    }
    return;
  } finally {
    clearTimeout(timer);
  }
  if (task.epoch !== saveEpoch) return;
  toast(replaceUploadMarker(task, md) ? '上传完成' : '原插入位置已移除，未插入附件');
}

const DROP_MD_PREF_KEY = 'jianji.dropMdAction';
const DROP_MD_RE = /\.(md|markdown|txt)$/i;
let _dropMdQueue = [];
let _dropMdBound = false;

function _dropMdGetPref() {
  try {
    const v = localStorage.getItem(DROP_MD_PREF_KEY);
    return (v === 'new' || v === 'insert' || v === 'attach') ? v : '';
  } catch (_) { return ''; }
}

function _dropMdSetPref(action, remember) {
  try {
    if (remember && (action === 'new' || action === 'insert' || action === 'attach')) {
      localStorage.setItem(DROP_MD_PREF_KEY, action);
    } else if (!remember) {
      localStorage.removeItem(DROP_MD_PREF_KEY);
    }
  } catch (_) { /* ignore */ }
}

function _dropMdTitle(filename) {
  const raw = String(filename || '').replace(/^.*[\\/]/, '').replace(/\.(md|markdown|txt)$/i, '').trim();
  return raw || '导入文档';
}

function _readFileAsText(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ''));
    reader.onerror = () => reject(new Error('读取文件内容失败'));
    reader.readAsText(file, 'utf-8');
  });
}

function closeDropMdModal() {
  const m = document.getElementById('dropMdModal');
  if (m) m.hidden = true;
  _dropMdQueue = [];
}

function _dropMdBindModal() {
  if (_dropMdBound) return;
  const m = document.getElementById('dropMdModal');
  if (!m) return;
  _dropMdBound = true;
  m.addEventListener('click', (e) => {
    if (e.target === m || (e.target.closest && e.target.closest('[data-drop-md="cancel"]'))) {
      closeDropMdModal();
      return;
    }
    const btn = e.target.closest ? e.target.closest('[data-drop-md-act]') : null;
    if (!btn) return;
    const act = btn.dataset.dropMdAct;
    const rem = document.getElementById('dropMdRemember');
    const remember = !!(rem && rem.checked && act !== 'attach');
    if (remember) _dropMdSetPref(act, true);
    const batch = _dropMdQueue.slice();
    _dropMdQueue = [];
    m.hidden = true;
    _runDropMdBatch(batch, act);
  });
}

async function _runDropMdBatch(files, action) {
  for (const file of files) {
    const name = file.name || '未命名.md';
    if (action === 'attach') {
      if (!JJEd.has() || !currentNote()) { toast('请先打开一篇笔记'); continue; }
      const marker = '![上传中 ' + name + '…](upload-' + uid() + ')';
      const task = { epoch: saveEpoch, id: currentNoteId, marker };
      insertAtCursor(marker + '\n');
      await uploadToServer(file, task);
      continue;
    }
    let text;
    try {
      text = (await _readFileAsText(file)).replace(/\r\n/g, '\n');
    } catch (e) {
      toast('无法读取「' + name + '」：' + (e.message || ''));
      continue;
    }
    if (action === 'insert') {
      if (!JJEd.has() || !currentNote()) { toast('请先打开一篇笔记'); continue; }
      const sel = JJEd.getSel();
      const start = sel.start;
      const end = sel.end;
      const prefix = start > 0 && !JJEd.getText().slice(0, start).endsWith('\n') ? '\n\n' : '';
      const payload = prefix + text;
      JJEd.replaceRange(start, end, payload, start + payload.length, start + payload.length);
      afterContentChanged();
      toast('已将「' + name + '」插入当前笔记（Ctrl+Z 可撤销）');
    } else if (action === 'new') {
      const nb = currentNotebook();
      if (!nb) { toast('请先选择一个笔记本'); continue; }
      sweepEmptyDraft();
      const title = _dropMdTitle(name);
      const now = Date.now();
      const note = {
        id: uid(), notebookId: nb.id, title: title, content: text,
        titleEdited: true, tags: [], createdAt: now, updatedAt: now,
      };
      state.notes.push(note);
      currentNoteId = note.id;
      if (activeTag) activeTag = null;
      markNote(note.id);
      if (typeof urlSyncMarkPush === 'function') urlSyncMarkPush();
      renderAll();
      showMobilePane('editor');
      save();
      toast('已导入为新笔记「' + title + '」');
    }
  }
}

function _openDropMdModal(file) {
  const m = document.getElementById('dropMdModal');
  if (!m) { _runDropMdBatch([file], 'attach'); return; }
  _dropMdBindModal();
  _dropMdQueue = [file];
  const titleEl = document.getElementById('dropMdTitle');
  const metaEl = document.getElementById('dropMdMeta');
  const remEl = document.getElementById('dropMdRemember');
  if (titleEl) titleEl.textContent = '如何处理「' + (file.name || '未命名.md') + '」？';
  if (metaEl) metaEl.textContent = '文件大小 ' + ((file.size || 0) / 1024).toFixed(1) + ' KB · 可导入成独立笔记、插入当前正文，或按附件保存。';
  if (remEl) remEl.checked = false;
  m.hidden = false;
}

function handleDroppedFiles(files) {
  if (!files?.length || !JJEd.has() || !currentNote()) return;
  for (const file of Array.from(files)) {
    if (file.size > UPLOAD_MAX) { toast('「' + (file.name || '文件') + '」超过 10MB 上限'); continue; }
    if (DROP_MD_RE.test(file.name || '')) {
      const pref = _dropMdGetPref();
      if (pref) {
        _runDropMdBatch([file], pref);
      } else {
        _openDropMdModal(file);
      }
      continue;
    }
    const marker = '![上传中 ' + (file.name || '文件') + '…](' + 'upload-' + uid() + ')';
    const task = { epoch: saveEpoch, id: currentNoteId, marker };
    insertAtCursor(marker + '\n');
    uploadToServer(file, task);
  }
}
