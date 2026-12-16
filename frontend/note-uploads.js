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

function handleDroppedFiles(files) {
  if (!files?.length || !JJEd.has() || !currentNote()) return;
  for (const file of Array.from(files)) {
    if (file.size > UPLOAD_MAX) { toast('「' + (file.name || '文件') + '」超过 10MB 上限'); continue; }
    const marker = '![上传中 ' + (file.name || '文件') + '…](' + 'upload-' + uid() + ')';
    const task = { epoch: saveEpoch, id: currentNoteId, marker };
    insertAtCursor(marker + '\n');
    uploadToServer(file, task);
  }
}
