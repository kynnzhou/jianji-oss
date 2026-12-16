/* 主应用的双链导航。普通脚本共享 store.js 的 let state，不能经 window.state 读取。 */
'use strict';

// 先认完整旧标题，再取最长的已知标题前缀（如 C##备份）。未命中仍按首个 # 创建悬链。
function wikiTitleBoundary(target, first) {
  let boundary = first;
  for (const { title } of state.notes) {
    if (title === target) return -1;
    if (!title || title.length <= boundary || !target.startsWith(title)) continue;
    const suffix = target.slice(title.length).trimStart();
    if (suffix.startsWith('#') && suffix.length > 1) boundary = target.length - suffix.length;
  }
  return boundary;
}

function wikiTarget(title) {
  if (!title) return currentNote(); // [[#章节]]
  // 同名按最近修改优先，与服务端 _rebuild_links 一致。
  let found = null;
  for (const note of state.notes) {
    if (note.title === title && (!found || note.updatedAt > found.updatedAt)) found = note;
  }
  return found;
}

function markMissingWikiLinks(note) {
  const box = document.querySelector('#editorBody .preview-inner');
  if (!box || !note) return;
  for (const el of box.querySelectorAll('.wikilink')) {
    el.classList.toggle('missing', !wikiTarget(el.dataset.wtitle));
  }
}

function wikiHeadingLine(content, anchor) {
  let needle = anchor;
  try { needle = decodeURIComponent(anchor); } catch (_) { /* 标题可含普通百分号 */ }
  const headings = _outlineHeadings(content, 6);
  const exact = headings.find(h => h.text === needle);
  if (exact) return exact.line;
  const slug = s => s.trim().toLowerCase().replace(/\s+/g, '-');
  return headings.find(h => slug(h.text) === slug(needle))?.line ?? -1;
}

function wikiJump(target, anchor) {
  if (target.id !== currentNoteId) openNote(target.id);
  if (!anchor || target.id !== currentNoteId) return;
  const line = wikiHeadingLine(target.content, anchor);
  if (line < 0) { toast('在「' + target.title + '」中没有找到章节「' + anchor + '」'); return; }
  _outlineJump(line);
}

function wikiAlignHeading(preview, heading) {
  const inset = preview.querySelector('#pvJump:not([hidden])')?.offsetHeight || 0;
  preview.scrollTop += heading.getBoundingClientRect().top - preview.getBoundingClientRect().top - inset - 12;
  preview._syncEcho = preview.scrollTop;
}

// 列宽动画及预览重绘后重新找标题。CM6 的折行和虚拟行无法用行号乘行高定位。
function restoreWikiSplit(preview, position) {
  if (!preview.isConnected || viewMode !== 'split' || currentNote()?.content !== position.content || !JJEd.has()) return;
  const heading = preview.querySelector('[data-heading-line="' + position.line + '"]');
  if (!heading) return;
  syncPause(200);
  wikiAlignHeading(preview, heading);
  revealEditorHeading(position.line);
}

async function openOrCreateWikiLink(raw, linkedAnchor) {
  const { title, anchor = '' } = parseWikiLink(raw);
  const section = linkedAnchor || anchor;
  if (!title && !section) return;
  const target = wikiTarget(title);
  if (target) { wikiJump(target, section); return; }
  const book = currentNotebook();
  if (!title || !book) return;
  const ok = await uiConfirm({
    title: '创建笔记「' + title + '」？',
    message: '这篇笔记还不存在，现在创建同名新笔记。',
    confirmText: '创建',
  });
  if (!ok || book.id !== currentNotebook()?.id) return;
  const arrived = wikiTarget(title);
  if (arrived) { wikiJump(arrived, section); return; }
  const note = {
    id: uid(), notebookId: book.id, title, content: '', titleEdited: true,
    tags: [], createdAt: Date.now(), updatedAt: Date.now(),
  };
  state.notes.push(note);
  currentNoteId = note.id;
  markNote(note.id);
  save();
  renderAll();
  showMobilePane('editor');
  toast('已创建「' + title + '」，其他笔记里指向它的链接已自动接通');
}
