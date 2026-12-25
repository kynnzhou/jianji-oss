'use strict';

// 布局只读取既有的桌面折叠开关和手机当前页。专注临时覆盖它们，退出后恢复。
function workspaceContextOpen() {
  const app = $('#app');
  return !app.classList.contains('focus-mode') && !app.classList.contains('sv-mode') &&
    (isMobileLayout() ? mobilePane() === 'chat' : !app.classList.contains('chat-hidden'));
}

function closeWorkspaceContext() {
  const trigger = isMobileLayout() && _ctxTab === 'ai' ? $('#mobileNav [data-pane="chat"]') :
    $(_ctxTab === 'ai' ? '#btnToggleChat' : '#btnOutline');
  if (isMobileLayout()) showMobilePane('editor');
  else $('#app').classList.add('chat-hidden');
  syncWorkspaceLayout();
  trigger.focus({ preventScroll: true });
}

function toggleWorkspaceContext(name) {
  if ($('#app').classList.contains('focus-mode')) return;
  if (workspaceContextOpen() && _ctxTab === name) { closeWorkspaceContext(); return; }
  if (isMobileLayout()) showMobilePane('chat');
  else $('#app').classList.remove('chat-hidden');
  ctxSwitchTab(name);
  $('#ctxTabs .on')?.focus({ preventScroll: true });
}

function revealWorkspaceList() {
  if (!workspaceContextOpen() || !matchMedia('(max-width: 1100px)').matches) return false;
  $('#app').classList.remove('mid-hidden');
  closeWorkspaceContext();
  $('#btnToggleNotes').focus();
  return true;
}

function syncWorkspaceLayout() {
  const app = $('#app');
  const mobile = isMobileLayout();
  const focus = app.classList.contains('focus-mode');
  const smart = app.classList.contains('sv-mode');
  const context = workspaceContextOpen();
  const pane = mobilePane();
  const expanded = (id, on) => $(id).setAttribute('aria-expanded', String(on));
  const compact = !mobile && context && matchMedia('(max-width: 1100px)').matches;
  const books = !focus && !compact && (mobile ? !smart && pane === 'notebooks' : !app.classList.contains('left-hidden'));
  const notes = !focus && !smart && !compact && (mobile ? pane === 'mid' : !app.classList.contains('mid-hidden'));
  $('#paneChat').dataset.context = _ctxTab;
  $('#paneChat').inert = !context;
  $('#paneNotes').inert = !notes;
  $('#paneNotebooks').inert = !books;
  $('.pane-editor').inert = smart || (mobile && !focus && pane !== 'editor');
  expanded('#btnToggleNotebooks', books);
  expanded('#btnToggleNotes', notes);
  expanded('#btnToggleChat', context && _ctxTab === 'ai');
  expanded('#btnOutline', context && _ctxTab === 'outline');
  for (const button of document.querySelectorAll('#mobileNav [data-pane]')) {
    const selected = !smart && button.dataset.pane === (focus ? 'editor' : pane);
    button.classList.toggle('on', selected);
    if (selected) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
}

document.addEventListener('DOMContentLoaded', () => {
  const app = $('#app');
  $('#btnOutline').addEventListener('click', () => toggleWorkspaceContext('outline'));
  $('#btnExitFocus').addEventListener('click', () => setFocusMode(false));
  $('#mobileNav').addEventListener('click', e => {
    const button = e.target.closest('[data-pane]');
    if (!button) return;
    if (app.classList.contains('focus-mode')) setFocusMode(false);
    if (button.dataset.pane === 'chat') ctxSwitchTab('ai');
  });
  $('#btnBackToList').addEventListener('click', () => {
    if (app.classList.contains('focus-mode')) setFocusMode(false);
  });
  // 键盘、命令面板与鼠标都走 setFocusMode / showMobilePane，观察同一组状态变化。
  let wasFocused = false;
  function update() {
    const focused = app.classList.contains('focus-mode');
    if (focused && mobilePane() !== 'editor') showMobilePane('editor');
    syncWorkspaceLayout();
    if (focused !== wasFocused && (document.activeElement === document.body ||
        document.activeElement.closest('#editorMoreWrap, #btnExitFocus'))) {
      $(focused ? '#btnExitFocus' : '#btnEditorMore').focus({ preventScroll: true });
    }
    wasFocused = focused;
  }
  new MutationObserver(update).observe(app, { attributes: true, attributeFilter: ['class', 'data-m-pane'] });
  mobileLayoutQuery?.addEventListener('change', update);
  window.matchMedia('(max-width: 1100px)').addEventListener('change', update);
  update();
});
