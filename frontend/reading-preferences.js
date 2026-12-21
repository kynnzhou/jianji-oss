/* Round60 · 账号级本机偏好。调用方传 currentUser.id，不写服务器 state。
 * filterView 的输入是原视图候选行，保留排序和对象身份。 */
(function (root, factory) {
  const api = factory(root);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.JianjiReadingPreferences = api;
})(globalThis, function (root) {
  'use strict';

  function idOf(value) {
    if (typeof value === 'string') return value.trim();
    return Number.isFinite(value) ? String(value) : '';
  }

  function normalizePreferences(input) {
    const ids = input?.hiddenNotebookIds;
    return { hiddenNotebookIds: Array.isArray(ids) ? [...new Set(ids.map(idOf).filter(Boolean))] : [] };
  }

  function preferenceKey(userId) {
    const id = idOf(userId);
    return id ? 'jianji.reading.v1.' + encodeURIComponent(id) : null;
  }

  function isNotebookHidden(preferences, notebookId) {
    return normalizePreferences(preferences).hiddenNotebookIds.includes(idOf(notebookId));
  }

  function setNotebookHidden(preferences, notebookId, hidden) {
    const id = idOf(notebookId);
    const ids = new Set(normalizePreferences(preferences).hiddenNotebookIds);
    if (hidden && id) ids.add(id);
    else ids.delete(id);
    return { hiddenNotebookIds: [...ids] };
  }

  function toggleNotebookHidden(preferences, notebookId) {
    return setNotebookHidden(preferences, notebookId, !isNotebookHidden(preferences, notebookId));
  }

  function filterView(notes, preferences, { showAllNotes, searchQuery, activeTag, searchHits } = {}) {
    if (!Array.isArray(notes)) return [];
    if (!showAllNotes || activeTag || searchHits != null || String(searchQuery || '').trim()) return notes.slice();
    const hidden = new Set(normalizePreferences(preferences).hiddenNotebookIds);
    return notes.filter(note => !hidden.has(idOf(note?.notebookId)));
  }

  const filterAllNotes = (notes, prefs) => filterView(notes, prefs, { showAllNotes: true });
  const countVisibleAllNotes = (notes, prefs) => filterAllNotes(notes, prefs).length;

  // getter 本身也可能抛错。无账号不读写，禁止不同未登录会话共用一个键。
  function access(storage, userId, operation, onError) {
    try {
      const key = preferenceKey(userId);
      if (key) return operation(storage ?? root.localStorage, key);
    } catch (error) { onError?.(error); }
  }

  function loadUserPreferences(storage, userId, onError) {
    return normalizePreferences(access(storage, userId, (s, k) => JSON.parse(s.getItem(k)), onError));
  }

  function saveUserPreferences(storage, userId, preferences, onError) {
    const next = normalizePreferences(preferences);
    access(storage, userId, (s, k) => s.setItem(k, JSON.stringify(next)), onError);
    return next;
  }

  function removeUserPreferences(storage, userId, onError) {
    access(storage, userId, (s, k) => s.removeItem(k), onError);
  }

  return { preferenceKey, normalizePreferences, isNotebookHidden, setNotebookHidden, toggleNotebookHidden,
    filterView, filterAllNotes, countVisibleAllNotes, loadUserPreferences, saveUserPreferences, removeUserPreferences };
});
