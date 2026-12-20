/* =========================================================================
 * 简记 · url-state.js
 * Web URL hash 同步（2026-12-20）：把当前打开的笔记 / 笔记本 / 标签 / 智能视图
 * 同步到 location.hash，支持 F5 刷新留在原位、浏览器前进/后退切换。
 *
 * 约束：
 *  - 只改 location.hash，保留 pathname 与 search（不干扰 ?clip= / ?invite=）；
 *  - 登出或未登录态一律不写入任何业务标识，登出时清空 hash；
 *  - 用户主动切换用 pushState，自动兜底/删除失效项用 replaceState，不制造返回死循环。
 * ========================================================================= */
'use strict';

let _urlSyncApplying = false;
let _urlSyncPendingPush = false;
let _urlSyncBound = false;

function urlParseHash(hash) {
  const raw = String(hash || '').replace(/^#/, '').trim();
  if (!raw) return { kind: 'home', value: '' };
  const eq = raw.indexOf('=');
  const key = eq >= 0 ? raw.slice(0, eq) : raw;
  const val = eq >= 0 ? raw.slice(eq + 1) : '';
  let decoded = val;
  try { decoded = decodeURIComponent(val); } catch (e) { decoded = val; }
  if (key === 'note' && decoded) return { kind: 'note', value: decoded };
  if (key === 'nb' && decoded) return { kind: 'nb', value: decoded };
  if (key === 'tag' && decoded) return { kind: 'tag', value: decoded };
  if (key === 'view' && decoded) return { kind: 'view', value: decoded };
  if (key === 'all') return { kind: 'all', value: '' };
  return { kind: 'home', value: '' };
}

function urlBuildHash(env) {
  if (!env || !env.currentUser) return '';
  const svActiveId = env.svActiveId || null;
  if (svActiveId) {
    const sv = typeof env.svById === 'function' ? env.svById(svActiveId) : null;
    if (sv) return '#view=' + encodeURIComponent(svActiveId);
  }
  const currentNoteId = env.currentNoteId || null;
  if (currentNoteId) {
    const note = typeof env.noteById === 'function' ? env.noteById(currentNoteId) : null;
    if (note) return '#note=' + encodeURIComponent(currentNoteId);
  }
  if (env.activeTag) return '#tag=' + encodeURIComponent(env.activeTag);
  if (env.showAllNotes) return '#all';
  const nbs = Array.isArray(env.notebooks) ? env.notebooks : [];
  const nbId = env.currentNotebookId || null;
  if (nbId && nbs.length > 1 && nbId !== nbs[0].id) {
    return '#nb=' + encodeURIComponent(nbId);
  }
  return '';
}

function _currentEnv() {
  return {
    currentUser: typeof currentUser !== 'undefined' ? currentUser : null,
    svActiveId: typeof svActiveId !== 'undefined' ? svActiveId : null,
    svById: typeof svById === 'function' ? svById : null,
    currentNoteId: typeof currentNoteId !== 'undefined' ? currentNoteId : null,
    noteById: typeof noteById === 'function' ? noteById : null,
    activeTag: typeof activeTag !== 'undefined' ? activeTag : null,
    showAllNotes: typeof showAllNotes !== 'undefined' ? showAllNotes : false,
    currentNotebookId: typeof currentNotebookId !== 'undefined' ? currentNotebookId : null,
    notebooks: typeof state !== 'undefined' && state ? state.notebooks : [],
  };
}

function _baseUrl() {
  return (location.pathname || '/') + (location.search || '');
}

function _writeUrl(mode) {
  if (_urlSyncApplying) return;
  if (typeof window === 'undefined' || !window.history || !window.history.pushState) return;
  const env = _currentEnv();
  const target = urlBuildHash(env);
  const cur = location.hash || '';
  if (target === cur) return;
  const nextUrl = _baseUrl() + target;
  try {
    if (mode === 'push') window.history.pushState({ jianjiHash: target }, '', nextUrl);
    else window.history.replaceState({ jianjiHash: target }, '', nextUrl);
  } catch (e) { /* 隐私/file:// 环境下静默降级 */ }
}

function urlSyncMarkPush() {
  _urlSyncPendingPush = true;
}

function urlSyncPush() {
  _urlSyncPendingPush = false;
  _writeUrl('push');
}

function urlSyncReplace() {
  _urlSyncPendingPush = false;
  _writeUrl('replace');
}

function urlSyncAfterRender() {
  const mode = _urlSyncPendingPush ? 'push' : 'replace';
  _urlSyncPendingPush = false;
  _writeUrl(mode);
}

function urlSyncClear() {
  _urlSyncPendingPush = false;
  if (typeof window === 'undefined' || !window.history || !window.history.replaceState) return;
  try {
    window.history.replaceState(null, '', _baseUrl());
  } catch (e) { /* 静默 */ }
}

function _applyHashTarget(parsed, notifyMissing) {
  if (!parsed || typeof currentUser === 'undefined' || !currentUser) return;
  if (parsed.kind === 'view') {
    if (typeof svLoad === 'function' && (!Array.isArray(smartViews) || !smartViews.length)) svLoad();
    if (typeof svById === 'function' && svById(parsed.value)) {
      if (svActiveId !== parsed.value) svOpen(parsed.value);
      return;
    }
    if (notifyMissing && typeof toast === 'function') toast('该智能视图已不存在');
    urlSyncReplace();
    return;
  }

  if (typeof svActiveId !== 'undefined' && svActiveId && typeof svClose === 'function') {
    _urlSyncApplying = true;
    try { svClose(); } finally { _urlSyncApplying = false; }
  }

  if (parsed.kind === 'note') {
    const note = typeof noteById === 'function' ? noteById(parsed.value) : null;
    if (note) {
      if (currentNoteId !== note.id) openNote(note.id);
      return;
    }
    if (notifyMissing && typeof toast === 'function') toast('链接指向的笔记不存在或已删除');
    urlSyncReplace();
    return;
  }

  if (parsed.kind === 'tag') {
    if (activeTag === parsed.value && !showAllNotes) return;
    activeTag = parsed.value;
    showAllNotes = false;
    if (typeof resetSearch === 'function') resetSearch();
    renderAll();
    return;
  }

  if (parsed.kind === 'all') {
    if (showAllNotes && !activeTag && !currentNoteId) return;
    showAllNotes = true;
    activeTag = null;
    currentNoteId = null;
    if (typeof resetSearch === 'function') resetSearch();
    renderAll();
    return;
  }

  if (parsed.kind === 'nb') {
    if (typeof notebookById === 'function' && notebookById(parsed.value)) {
      if (currentNotebookId === parsed.value && !showAllNotes && !activeTag && !currentNoteId) return;
      currentNotebookId = parsed.value;
      currentNoteId = null;
      activeTag = null;
      showAllNotes = false;
      if (typeof resetSearch === 'function') resetSearch();
      renderAll();
      return;
    }
    urlSyncReplace();
    return;
  }

  // home / 空 hash：退回默认浏览态
  if (currentNoteId || activeTag || showAllNotes) {
    currentNoteId = null;
    activeTag = null;
    showAllNotes = false;
    if (typeof resetSearch === 'function') resetSearch();
    renderAll();
  }
}

function urlSyncApply() {
  if (typeof currentUser === 'undefined' || !currentUser) return;
  _urlSyncApplying = true;
  try {
    _applyHashTarget(urlParseHash(location.hash), false);
  } finally {
    _urlSyncApplying = false;
  }
  urlSyncReplace();
}

function initUrlStateBindings() {
  if (_urlSyncBound || typeof window === 'undefined') return;
  _urlSyncBound = true;
  const onNav = () => {
    if (typeof currentUser === 'undefined' || !currentUser) return;
    _urlSyncApplying = true;
    try {
      _applyHashTarget(urlParseHash(location.hash), true);
    } finally {
      _urlSyncApplying = false;
    }
  };
  window.addEventListener('popstate', onNav);
  window.addEventListener('hashchange', onNav);
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    urlParseHash,
    urlBuildHash,
    urlSyncMarkPush,
    urlSyncPush,
    urlSyncReplace,
    urlSyncAfterRender,
    urlSyncClear,
    urlSyncApply,
    initUrlStateBindings,
  };
}
