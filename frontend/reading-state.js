/* 简记 · Round60 阅读状态
 * 纯函数 + 极薄 DOM 适配：局部文本选择、滚动位置、代码块折叠、Mermaid 缩放。
 * 所有函数都可在 Node 中独立测试；DOM 不存在时纯函数仍可正常使用。
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.JianjiReadingState = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const DEFAULT_ZOOM = 1;
  const MIN_ZOOM = 0.75;
  const MAX_ZOOM = 2.4;
  const ZOOM_STEP = 0.1;

  function finiteNumber(value, fallback) {
    return Number.isFinite(Number(value)) ? Number(value) : fallback;
  }

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, value));
  }

  function normalizeTextSelection(selection, length) {
    if (!selection || typeof selection !== 'object') return null;
    const max = Math.max(0, Math.floor(finiteNumber(length, 0)));
    const a = clamp(Math.floor(finiteNumber(selection.start, 0)), 0, max);
    const b = clamp(Math.floor(finiteNumber(selection.end, a)), 0, max);
    const start = Math.min(a, b);
    const end = Math.max(a, b);
    return {
      start,
      end,
      direction: selection.direction === 'backward' ? 'backward' : 'forward',
    };
  }

  function isCollapsedSelection(selection) {
    return !selection || selection.start === selection.end;
  }

  function captureInputSelection(input) {
    if (!input || typeof input.selectionStart !== 'number') return null;
    return normalizeTextSelection({
      start: input.selectionStart,
      end: input.selectionEnd,
      direction: input.selectionDirection,
    }, String(input.value || '').length);
  }

  function restoreInputSelection(input, selection) {
    if (!input || typeof input.setSelectionRange !== 'function') return false;
    const value = String(input.value || '');
    const next = normalizeTextSelection(selection, value.length);
    if (!next) return false;
    input.setSelectionRange(next.start, next.end, next.direction);
    return true;
  }

  function captureScrollPosition(element) {
    if (!element) return { fraction: 0, top: 0 };
    const top = Math.max(0, finiteNumber(element.scrollTop, 0));
    const max = Math.max(0, finiteNumber(element.scrollHeight, 0) - finiteNumber(element.clientHeight, 0));
    return { fraction: max ? clamp(top / max, 0, 1) : 0, top };
  }

  function restoreScrollPosition(element, snapshot) {
    if (!element || !snapshot) return 0;
    const max = Math.max(0, finiteNumber(element.scrollHeight, 0) - finiteNumber(element.clientHeight, 0));
    const fraction = clamp(finiteNumber(snapshot.fraction, 0), 0, 1);
    const top = clamp(finiteNumber(snapshot.top, fraction * max), 0, max);
    element.scrollTop = top;
    element._syncEcho = element.scrollTop;
    return top;
  }

  // 只处理当前阅读区的选区。清高亮会把 mark 换回文本，不能直接复用旧 Range。
  function captureSelection(content) {
    const doc = content.ownerDocument;
    const s = doc.getSelection();
    if (!s || s.isCollapsed || !content.contains(s.anchorNode) || !content.contains(s.focusNode)) return null;
    function offset(node, index) {
      const range = doc.createRange();
      range.selectNodeContents(content);
      range.setEnd(node, index);
      return range.toString().length;
    }
    return [offset(s.anchorNode, s.anchorOffset), offset(s.focusNode, s.focusOffset)];
  }

  function restoreSelection(content, offsets) {
    if (!offsets) return;
    const doc = content.ownerDocument;
    function point(index) {
      const walker = doc.createTreeWalker(content, 4); // SHOW_TEXT
      while (walker.nextNode()) {
        const node = walker.currentNode;
        if (index <= node.length) return [node, index];
        index -= node.length;
      }
      return [content, content.childNodes.length];
    }
    doc.getSelection()?.setBaseAndExtent(...point(offsets[0]), ...point(offsets[1]));
  }

  // 同步包住 clearSearchHL；以正文相对视口位置为准，扣除 sticky 跳转条退出后腾出的高度。
  function preserveReading(preview, change) {
    const content = preview?.querySelector('.preview-inner');
    if (!content) return change();
    const selection = captureSelection(content);
    const position = captureScrollPosition(preview);
    const origin = () => content.getBoundingClientRect().top - preview.getBoundingClientRect().top + preview.scrollTop;
    const before = origin();
    const result = change();
    if (preview.contains(content)) {
      restoreSelection(content, selection);
      restoreScrollPosition(preview, { top: position.top + origin() - before });
    }
    return result;
  }

  // 列表仅更新选中行，避免重建列表时丢滚动、焦点和多选状态。
  function selectLocalRow(list, noteId) {
    let selected = null;
    for (const row of list.querySelectorAll('.note-item[data-id]')) {
      const active = row.dataset.id === noteId;
      row.classList.toggle('active', active);
      if (active) selected = row;
    }
    return selected;
  }

  function normalizeCollapsedIds(ids) {
    const source = Array.isArray(ids) ? ids : [];
    const seen = new Set();
    const out = [];
    for (const value of source) {
      const id = String(value == null ? '' : value).trim();
      if (!id || seen.has(id)) continue;
      seen.add(id);
      out.push(id);
    }
    return out;
  }

  function isCollapsed(ids, blockId) {
    const id = String(blockId == null ? '' : blockId).trim();
    return !!id && normalizeCollapsedIds(ids).includes(id);
  }

  function toggleCollapsed(ids, blockId) {
    const id = String(blockId == null ? '' : blockId).trim();
    const next = normalizeCollapsedIds(ids);
    if (!id) return next;
    const at = next.indexOf(id);
    if (at >= 0) next.splice(at, 1);
    else next.push(id);
    return next;
  }

  function setCollapsed(ids, blockId, collapsed) {
    const on = isCollapsed(ids, blockId);
    return on === !!collapsed ? normalizeCollapsedIds(ids) : toggleCollapsed(ids, blockId);
  }

  function clampZoom(value) {
    return Math.round(clamp(finiteNumber(value, DEFAULT_ZOOM), MIN_ZOOM, MAX_ZOOM) * 100) / 100;
  }

  function zoomIn(value) { return clampZoom(finiteNumber(value, DEFAULT_ZOOM) + ZOOM_STEP); }
  function zoomOut(value) { return clampZoom(finiteNumber(value, DEFAULT_ZOOM) - ZOOM_STEP); }
  function zoomReset() { return DEFAULT_ZOOM; }

  return {
    DEFAULT_ZOOM,
    MIN_ZOOM,
    MAX_ZOOM,
    ZOOM_STEP,
    clamp,
    normalizeTextSelection,
    isCollapsedSelection,
    captureInputSelection,
    restoreInputSelection,
    selectLocalRow,
    preserveReading,
    captureScrollPosition,
    restoreScrollPosition,
    normalizeCollapsedIds,
    isCollapsed,
    toggleCollapsed,
    setCollapsed,
    clampZoom,
    zoomIn,
    zoomOut,
    zoomReset,
  };
});
