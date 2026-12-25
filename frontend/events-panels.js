/* =========================================================================
 * 简记 · events-panels.js —— 面板域：主题/专注/布局切换/置顶/编辑器更多菜单/
 * 编辑器内折叠面板委托（Round28 W1 自 events.js 按域拆分，逐字搬移不改逻辑；
 * 弹窗类在 events-modals.js）
 * ========================================================================= */
'use strict';

/* ------------------------- 外观主题（阶段1：三态切换） ------------------------- */
function getThemePref() {
  try { return localStorage.getItem('jianji.theme') || 'auto'; } catch (e) { return 'auto'; }
}
// 从导航取已解析的主题色，浏览器顶栏与页面共用配色（含跟随系统）。
function syncThemeColor() {
  const meta = document.querySelector('meta[name="theme-color"]');
  const nav = document.getElementById('paneNotebooks');
  if (meta && nav) meta.content = getComputedStyle(nav).backgroundColor;
}
function applyTheme(pref) {
  if (pref === 'dark' || pref === 'light') document.documentElement.setAttribute('data-theme', pref);
  else document.documentElement.removeAttribute('data-theme');
  syncThemeColor();
}
function openThemeMenu(anchor) {
  closeThemeMenu();
  const pref = getThemePref();
  const menu = document.createElement('div');
  menu.className = 'theme-menu';
  menu.id = 'themeMenu';
  const r = anchor.getBoundingClientRect();
  menu.style.left = Math.max(8, Math.min(r.left, window.innerWidth - 150)) + 'px';
  menu.style.bottom = (window.innerHeight - r.top + 6) + 'px';
  [['auto', '跟随系统'], ['light', '浅色'], ['dark', '深色']].forEach(([v, label]) => {
    const b = document.createElement('button');
    b.textContent = label;
    if (v === pref) b.classList.add('on');
    b.addEventListener('click', () => {
      try { localStorage.setItem('jianji.theme', v); } catch (e) { /* 忽略隐私模式 */ }
      applyTheme(v);
      closeThemeMenu();
      toast(v === 'auto' ? '外观：跟随系统' : v === 'dark' ? '外观：深色' : '外观：浅色');
    });
    menu.appendChild(b);
  });
  document.body.appendChild(menu);
}
function closeThemeMenu() {
  const m = $('#themeMenu');
  if (m) m.remove();
}

// 专注模式：隐藏三栏只留编辑器（正文居中最大 720px），Esc / 按钮退出
function setFocusMode(on) {
  const app = $('#app');
  if (!app) return;
  app.classList.toggle('focus-mode', !!on);
  toast(on ? '已进入专注模式（Esc 退出）' : '已退出专注模式');
}

// 手机（≤768px）一次只显示一栏。当前在哪一栏记在 #app 的 data-m-pane 上（notebooks / mid / chat / editor），
// 不借用桌面端的 left / mid / chat-hidden 折叠开关——那是两件事：2026-11-29 实测，借用的话
// 窗口拉回桌面宽度后，笔记本栏 / 笔记列表 / AI 面板会按手机上的导航结果保持折叠。
const mobileLayoutQuery = window.matchMedia?.('(max-width: 768px)');
function isMobileLayout() {
  return !!mobileLayoutQuery?.matches;
}
function mobilePane() {
  const app = $('#app');
  return (app && app.dataset.mPane) || 'editor';   // 没记过 = 只显示编辑器（与手机上的初始状态一致）
}
function showMobilePane(pane) {
  if (!isMobileLayout()) return;
  // 从桌面缩窗后智能视图仍在；所有切栏入口统一先退出它。
  if ($('#app').classList.contains('sv-mode')) svClose();
  $('#app').dataset.mPane = pane;
  syncWorkspaceLayout();
}

function closeEditorMore() {
  const menu = $('#editorMoreMenu');
  menu.hidden = true;
  $('#btnEditorMore').setAttribute('aria-expanded', 'false');
}

async function togglePin() {
  const note = currentNote();
  if (!note) { toast('先选择一篇笔记'); return; }
  const next = !note.pinned;
  try {
    await apiFetch('/api/notes/' + note.id + '/pin', { method: 'PUT', body: { pinned: next } });
    note.pinned = next;
    renderNotes();
    renderEditor();
    refreshNoteRow(note);
    toast(next ? '已置顶（列表视图排在最前）' : '已取消置顶');
  } catch (e) {
    toast(e.message || '操作失败');
  }
}

// ---- I4：快捷键帮助面板 ----
function openHelpPanel() {
  const m = document.getElementById('helpModal');
  if (m) m.hidden = false;
}

/* ------------------------- 绑定（由 events.js init() 调用） ------------------------- */
function initPanelBindings() {
  // 三个折叠按钮：桌面端切换对应的折叠开关；手机端切到 / 切回那一栏（再点一次回到编辑器）
  $('#btnToggleNotebooks').addEventListener('click', () => {
    if (isMobileLayout()) showMobilePane(mobilePane() === 'notebooks' ? 'mid' : 'notebooks');
    else $('#app').classList.toggle('left-hidden');
  });
  $('#btnToggleNotes').addEventListener('click', () => {
    if (isMobileLayout()) showMobilePane(mobilePane() === 'mid' ? 'editor' : 'mid');
    else if (typeof revealWorkspaceList === 'function' && revealWorkspaceList()) return;
    else $('#app').classList.toggle('mid-hidden');
  });
  $('#btnToggleChat').addEventListener('click', () => {
    if (typeof toggleWorkspaceContext === 'function') toggleWorkspaceContext('ai');
    else if (isMobileLayout()) showMobilePane(mobilePane() === 'chat' ? 'editor' : 'chat');
    else $('#app').classList.toggle('chat-hidden');
  });
  $('#btnChatClose').addEventListener('click', () => {
    if (typeof closeWorkspaceContext === 'function') closeWorkspaceContext();
    else if (isMobileLayout()) showMobilePane('editor');
    else $('#app').classList.add('chat-hidden');
  });
  $('#btnEditorMore').addEventListener('click', () => {
    const menu = $('#editorMoreMenu');
    menu.hidden = !menu.hidden;
    $('#btnEditorMore').setAttribute('aria-expanded', String(!menu.hidden));
  });
  $('#editorMoreMenu').addEventListener('click', (e) => {
    const pBtn = e.target.closest('[data-punct]');
    if (pBtn && typeof convertEditorPunctuation === 'function') {
      convertEditorPunctuation(pBtn.dataset.punct);
    }
    if (e.target.closest('button')) closeEditorMore();
  });
  document.addEventListener('click', (e) => {
    if (!e.target.closest('#editorMoreWrap')) closeEditorMore();
  });
  // 阶段二：图谱 / 回顾 / 置顶 / 专注
  $('#btnGraph').addEventListener('click', openGraph);
  $('#btnReview').addEventListener('click', () => openReview(false));
  bindBusyClick('#btnPin', togglePin);
  // 阶段3：专注模式（按钮 + Ctrl+Shift+F）
  $('#btnFocus').addEventListener('click', () => setFocusMode(!$('#app').classList.contains('focus-mode')));
  // 外观主题（阶段1）：三态菜单；点其他区域收起
  $('#btnTheme').addEventListener('click', (e) => {
    e.stopPropagation();
    const m = $('#themeMenu');
    if (m) { closeThemeMenu(); return; }
    openThemeMenu(e.currentTarget);
  });
  document.addEventListener('click', (e) => {
    if (!e.target.closest || !e.target.closest('#themeMenu')) closeThemeMenu();
  });
  applyTheme(getThemePref()); // 与 index.html 头部预渲染保持一致（并刷新 meta theme-color）
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener?.('change', syncThemeColor);
  $('#btnHelp').addEventListener('click', openHelpPanel);
  // [[内链]] 点击跳转/创建；反链条折叠与反链项跳转（事件委托，编辑器区重渲染后依然有效）
  // 阶段1：任务清单勾选（写回源码 [x]）与代码块复制也走这里的委托
  $('#editorBody').addEventListener('click', (e) => {
    const jump = e.target.closest ? e.target.closest('[data-pv-jump]') : null;
    if (jump && searchHLMarks.length) {
      const action = jump.dataset.pvJump;
      if (action === 'close') {
        if (typeof readingClearSearchHl === 'function') readingClearSearchHl();
        else clearSearchHL();
      } else {
        const step = action === 'prev' ? -1 : 1;
        searchHLIdx = (searchHLIdx + step + searchHLMarks.length) % searchHLMarks.length;
        focusSearchHL(searchHLIdx, true);
      }
      return;
    }
    if (typeof readingHandlePreviewClick === 'function' && readingHandlePreviewClick(e)) return;
    const copy = e.target.closest ? e.target.closest('.code-copy') : null;
    if (copy) {
      const code = copy.closest('.code-block') ? copy.closest('.code-block').querySelector('code') : null;
      copyText(code ? code.textContent : '').then(ok => toast(ok ? '代码已复制' : '复制失败，请手动选择复制'));
      return;
    }
    if (e.target.classList && e.target.classList.contains('task-cb')) {
      e.preventDefault();
      const note = currentNote();
      if (!note) return;
      const ln = Number(e.target.dataset.line);
      if (ln < 0) { toast('引用块里的任务请到编辑态勾选'); return; }
      const next = toggleTaskLine(note.content, ln);
      if (next === null) { toast('源码已变化，请刷新后重试'); return; }
      // Round35 复核修复：只替换目标行——整篇 setText 会重挂编辑器（滚动归零/光标丢失/撤销清空）。
      // 行号取自预览渲染，与编辑器同源（note.content 随输入实时同步）；非任务行时单行 toggle 返回 null。
      if (JJEd.has()) {
        const lb = JJEd.lineBounds(ln);
        const lineText = JJEd.getText().slice(lb.start, lb.end);
        const updLine = toggleTaskLine(lineText, 0);
        if (updLine === null) { toast('源码已变化，请刷新后重试'); return; }
        JJEd.replaceRange(lb.start, lb.end, updLine, lb.start, lb.start + updLine.length);
      }
      return;
    }
    const wl = e.target.closest ? e.target.closest('.wikilink') : null;
    if (wl) { openOrCreateWikiLink(wl.dataset.wtitle, wl.dataset.wanchor); return; }
    const bl = e.target.closest ? e.target.closest('.backlink-item') : null;
    if (bl && bl.dataset.id) { openNote(bl.dataset.id); return; }
    // Round31 W2：反链/相关底部折叠条已移除（内容迁第四栏 tab），相关条目点击跳转保留
    const rl = e.target.closest ? e.target.closest('.related-item') : null;
    if (rl && rl.dataset.id) { openNote(rl.dataset.id); return; }
  });
  const restoreBtn = $('#btnRestoreHiddenBooks');
  if (restoreBtn) restoreBtn.addEventListener('click', () => { if (typeof readingRestoreAllNotebooks === 'function') readingRestoreAllNotebooks(); });
  if (typeof readingInitDiagramDialog === 'function') readingInitDiagramDialog();
}
