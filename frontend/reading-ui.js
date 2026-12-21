/* =========================================================================
 * 简记 · reading-ui.js —— Round60 Web 阅读体验增强接线
 * 复用 reading-preferences.js 与 reading-state.js 单一数据源：
 *   1. 账号级本机隐藏笔记本（只影响本机此账号「全部笔记」，不写服务器 state）
 *   2. 预览代码块折叠/展开（保留同一笔记会话折叠态）
 *   3. Mermaid 图表全屏缩放查看（关闭后恢复原滚动位置）
 *   4. 退出正文搜索高亮时保留阅读位置与文本选区
 * ========================================================================= */
'use strict';

let _readingDiagram = null; // { source, snapshot, originalStyle, scale }

function _readingWarn() {
  if (typeof toast === 'function') toast('阅读偏好无法保存，本次打开期间仍然有效');
}

function readingGetPrefs() {
  if (typeof JianjiReadingPreferences === 'undefined') return { hiddenNotebookIds: [] };
  const uid = typeof currentUser !== 'undefined' && currentUser ? currentUser.id : null;
  return JianjiReadingPreferences.loadUserPreferences(null, uid, _readingWarn);
}

function readingSavePrefs(next) {
  if (typeof JianjiReadingPreferences === 'undefined') return next;
  const uid = typeof currentUser !== 'undefined' && currentUser ? currentUser.id : null;
  return JianjiReadingPreferences.saveUserPreferences(null, uid, next, _readingWarn);
}

function readingCountAllNotes(notes) {
  if (typeof JianjiReadingPreferences === 'undefined') return Array.isArray(notes) ? notes.length : 0;
  return JianjiReadingPreferences.countVisibleAllNotes(notes, readingGetPrefs());
}

function readingFilterAllNotes(notes, opts) {
  if (typeof JianjiReadingPreferences === 'undefined') return Array.isArray(notes) ? notes.slice() : [];
  return JianjiReadingPreferences.filterView(notes, readingGetPrefs(), opts);
}

function readingHasHiddenNotebooks() {
  return readingGetPrefs().hiddenNotebookIds.length > 0;
}

function readingIsNotebookHidden(nbId) {
  if (typeof JianjiReadingPreferences === 'undefined') return false;
  return JianjiReadingPreferences.isNotebookHidden(readingGetPrefs(), nbId);
}

function readingToggleNotebook(nbId, name) {
  if (typeof JianjiReadingPreferences === 'undefined') return;
  const next = JianjiReadingPreferences.toggleNotebookHidden(readingGetPrefs(), nbId);
  readingSavePrefs(next);
  const hidden = JianjiReadingPreferences.isNotebookHidden(next, nbId);
  if (typeof renderAll === 'function') renderAll();
  if (typeof toast === 'function') {
    toast((name ? '「' + name + '」' : '该笔记本') + (hidden ? '已从全部笔记隐藏' : '已恢复到全部笔记'));
  }
}

function readingRestoreAllNotebooks() {
  readingSavePrefs({ hiddenNotebookIds: [] });
  if (typeof renderAll === 'function') renderAll();
  if (typeof toast === 'function') toast('已恢复所有笔记本');
}

function readingClearSearchHl() {
  const pv = document.querySelector('#editorBody .preview');
  if (typeof JianjiReadingState !== 'undefined' && pv && typeof clearSearchHL === 'function') {
    JianjiReadingState.preserveReading(pv, clearSearchHL);
  } else if (typeof clearSearchHL === 'function') {
    clearSearchHL();
  }
}

function _paintCodeFold(btn) {
  const R = typeof JianjiReadingState !== 'undefined' ? JianjiReadingState : null;
  const pre = btn.closest('.code-block') && btn.closest('.code-block').querySelector('pre');
  if (!pre || !R) return;
  const collapsed = R.isCollapsed(btn._foldedRef || [], btn.dataset.fold);
  pre.hidden = collapsed;
  const lines = (pre.textContent || '').split('\n').length;
  btn.textContent = collapsed ? '展开 ' + lines + ' 行' : '折叠';
  btn.title = collapsed ? '展开代码块' : '折叠代码块';
  btn.setAttribute('aria-expanded', String(!collapsed));
}

function readingEnhancePreview(previewEl, noteId) {
  if (!previewEl || typeof JianjiReadingState === 'undefined') return;
  const body = previewEl.querySelector('.preview-inner');
  if (!body) return;
  const key = String(noteId || '');
  if (previewEl._readingNoteKey !== key) {
    previewEl._readingNoteKey = key;
    previewEl._readingFolded = [];
  }
  let idx = 0;
  body.querySelectorAll('.code-head').forEach(head => {
    const label = head.querySelector('span');
    if (label && label.textContent.trim() === 'mermaid') return;
    if (head.querySelector('[data-fold]')) return;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'ghost-btn code-fold-btn';
    btn.dataset.fold = key + ':' + idx++;
    btn._foldedRef = previewEl._readingFolded;
    const copyBtn = head.querySelector('.code-copy');
    if (copyBtn) copyBtn.before(btn);
    else head.appendChild(btn);
    _paintCodeFold(btn);
  });
  body.querySelectorAll('.mermaid-box').forEach(box => {
    if (box.querySelector('[data-mermaid-full]')) return;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'ghost-btn mermaid-full-btn';
    btn.setAttribute('data-mermaid-full', '1');
    btn.title = '全屏查看 Mermaid 图表';
    btn.textContent = '全屏查看';
    box.insertAdjacentElement('afterbegin', btn);
  });
}

function readingZoomDiagram(updater) {
  const dlg = typeof $ === 'function' ? $('#diagram') : null;
  const vp = typeof $ === 'function' ? $('#diagramViewport') : null;
  const R = typeof JianjiReadingState !== 'undefined' ? JianjiReadingState : null;
  if (!dlg || !dlg.open || !vp || !R || !_readingDiagram) return;
  const svg = vp.firstElementChild;
  if (!svg) return;
  _readingDiagram.scale = updater ? updater(_readingDiagram.scale) : R.zoomReset();
  const vb = svg.viewBox && svg.viewBox.baseVal;
  const w = Math.max(1, vp.clientWidth - 24);
  const h = Math.max(1, vp.clientHeight - 24);
  const fit = vb && vb.width && vb.height ? Math.min(w, (h * vb.width) / vb.height) : w;
  svg.style.width = Math.max(1, fit * _readingDiagram.scale) + 'px';
  svg.style.height = 'auto';
  const out = $('#diagramZoomPct');
  if (out) out.textContent = Math.round(_readingDiagram.scale * 100) + '%';
  const less = $('#diagramZoomOut');
  const more = $('#diagramZoomIn');
  if (less) less.disabled = _readingDiagram.scale <= R.MIN_ZOOM;
  if (more) more.disabled = _readingDiagram.scale >= R.MAX_ZOOM;
}

function readingOpenDiagram(box) {
  const dlg = typeof $ === 'function' ? $('#diagram') : null;
  const vp = typeof $ === 'function' ? $('#diagramViewport') : null;
  const R = typeof JianjiReadingState !== 'undefined' ? JianjiReadingState : null;
  if (!dlg || !vp || !R || !box || typeof dlg.showModal !== 'function') return;
  const svg = box.querySelector('svg');
  if (!svg) return;
  const pv = document.querySelector('#editorBody .preview');
  const snapshot = pv ? R.captureScrollPosition(pv) : null;
  const originalStyle = svg.style.cssText;
  box.style.height = box.getBoundingClientRect().height + 'px';
  vp.replaceChildren(svg);
  _readingDiagram = { source: box, snapshot, originalStyle, scale: R.DEFAULT_ZOOM };
  if (!dlg._boundClose) {
    dlg._boundClose = true;
    dlg.addEventListener('close', () => {
      const cur = _readingDiagram;
      _readingDiagram = null;
      if (!cur) return;
      const node = vp.firstElementChild;
      if (node) {
        node.style.cssText = cur.originalStyle;
        cur.source.appendChild(node);
      }
      cur.source.style.height = '';
      const btn = cur.source.querySelector('button');
      if (btn) btn.focus({ preventScroll: true });
      const pvNow = document.querySelector('#editorBody .preview');
      if (pvNow && cur.snapshot) R.restoreScrollPosition(pvNow, cur.snapshot);
    });
  }
  dlg.showModal();
  readingZoomDiagram(null);
}

function readingHandlePreviewClick(e) {
  const foldBtn = e.target.closest ? e.target.closest('[data-fold]') : null;
  if (foldBtn && typeof JianjiReadingState !== 'undefined') {
    const pv = document.querySelector('#editorBody .preview');
    if (pv) {
      pv._readingFolded = JianjiReadingState.toggleCollapsed(pv._readingFolded || [], foldBtn.dataset.fold);
      foldBtn._foldedRef = pv._readingFolded;
      _paintCodeFold(foldBtn);
    }
    return true;
  }
  const fullBtn = e.target.closest ? e.target.closest('[data-mermaid-full]') : null;
  if (fullBtn) {
    readingOpenDiagram(fullBtn.closest('.mermaid-box'));
    return true;
  }
  const mBox = e.target.closest ? e.target.closest('.mermaid-box') : null;
  if (mBox && !e.target.closest('a, button')) {
    readingOpenDiagram(mBox);
    return true;
  }
  return false;
}

function readingInitDiagramDialog() {
  const dlg = typeof $ === 'function' ? $('#diagram') : null;
  if (!dlg || dlg._boundControls) return;
  dlg._boundControls = true;
  const bind = (id, fn) => { const el = $('#' + id); if (el) el.addEventListener('click', fn); };
  bind('diagramZoomIn', () => readingZoomDiagram(z => JianjiReadingState.zoomIn(z)));
  bind('diagramZoomOut', () => readingZoomDiagram(z => JianjiReadingState.zoomOut(z)));
  bind('diagramZoomReset', () => readingZoomDiagram(null));
  bind('diagramClose', () => dlg.close());
  window.addEventListener('resize', () => { if (dlg.open) readingZoomDiagram(s => s); });
}
