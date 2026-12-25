/* =========================================================================
 * 简记 · events-status.js —— 状态域：toast/同步指示器/保存徽标/网络事件/
 * 正文命中跳转与侧栏后退（Round28 W1 自 events.js 按域拆分，逐字搬移不改逻辑）
 * ========================================================================= */
'use strict';

/* 2026-12-22 飞牛商店审核整改实测发现：后台刷新弹的「已同步其他设备的更新」会把带「撤销」按钮的提示
 * 整个顶掉——落在刚删笔记之后，撤销入口就被抹掉了。
 * 现在分两类（守卫：tests/frontend/toast-priority.test.cjs）：
 *  - 后台通知（toastBackground）：不是用户当前操作的结果。动作提示显示期间只留最后一条暂存，
 *    等动作提示结束（点掉或到时）再显示；
 *  - 用户自己操作的结果提示（toast）：照旧立即显示、该顶就顶——反馈必须及时。首版写成「一律让位」，
 *    被 note-ai-exclusion 守卫抓到会把用户自己操作的失败提示压后 8 秒。 */
let toastHeld = null; // 动作提示期间暂存的后台通知（只留最后一条）

function toast(msg) {
  const t = $('#toast');
  toastHeld = null; // 用户已经有了更新的反馈，之前暂存的后台通知不再补显
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), 1600);
}

/* 后台通知：与 toast 的区别只有一点——带动作的提示显示期间不顶掉它 */
function toastBackground(msg) {
  if (toastHolding()) { toastHeld = msg; return; }
  toast(msg);
}

/* 当前这条提示是不是带动作的（撤销按钮还在页面里） */
function toastHolding() {
  const el = $('#toast');
  return !!(el && el.querySelector('.toast-act'));
}

/* 结束一条动作提示：收起、清掉按钮，再把暂存的后台通知显示出来 */
function endActionToast(el) {
  clearTimeout(toastTimer);
  el.classList.remove('show');
  el.textContent = '';
  const held = toastHeld;
  toastHeld = null;
  if (held !== null) toast(held);
}

function scheduleListRefresh() {
  clearTimeout(listTimer);
  // 局部更新当前行（避免整列 innerHTML 重建）；被筛选/搜索视图时函数内部自回退全量
  listTimer = setTimeout(() => refreshNoteRow(currentNote()), 400);
}

// ---- I1：保存徽标（消费 store.js 的 jianji-savestate 事件） ----
document.addEventListener('jianji-savestate', () => renderSaveBadge());
function renderSaveBadge() {
  const el = document.getElementById('saveBadge');
  if (!el || typeof saveStatus === 'undefined') return;
  const map = {
    saving: ['var(--warn)', '保存中…'],
    saved: ['var(--ok)', '已同步'],
    dirty: ['var(--warn)', '待同步'],
    error: ['var(--danger)', '保存失败，需要处理'],
  };
  const stateName = recoveryWarningShown && saveStatus !== 'saved' ? 'error' : saveStatus;
  const pair = map[stateName] || map.dirty;
  el.hidden = false;
  el.title = '查看同步与恢复详情';
  el.setAttribute('aria-label', pair[1] + '，查看同步与恢复详情');
  el.setAttribute('aria-controls', 'syncPanel');
  el.setAttribute('aria-haspopup', 'dialog');
  el.setAttribute('aria-expanded', String(!$('#syncPanel').hidden));
  if (el.dataset.state === stateName) return;
  el.dataset.state = stateName;
  el.innerHTML = '<span class="dot" style="background:' + pair[0] + '"></span>' + pair[1];
  el.classList.remove('morph'); void el.offsetWidth; el.classList.add('morph');
}

// ---- I1：保存与跨设备同步事实（efficiency.js 在 SSE/网络状态变化时调用） ----
function syncPendingEntries() {
  const rows = new Map();
  for (const note of (savingBody?.upsertNotes || [])) rows.set(note.id, { title: note.title || '无标题笔记', state: '正在保存' });
  for (const id of dirty.notes) {
    const note = noteById(id);
    rows.set(id, { title: note?.title || '无标题笔记', state: '待同步' });
  }
  for (const id of (savingBody?.deleteNoteIds || [])) rows.set('del-' + id, { title: '已删除的笔记', state: '正在保存' });
  for (const id of dirty.delNotes) rows.set('del-' + id, { title: '已删除的笔记', state: '待同步' });
  const notebookCount = dirty.notebooks.size + dirty.delNotebooks.size +
    (savingBody?.upsertNotebooks?.length || 0) + (savingBody?.deleteNotebookIds?.length || 0);
  if (notebookCount) rows.set('notebooks', { title: notebookCount + ' 项笔记本调整', state: saveStatus === 'saving' ? '正在保存' : '待同步' });
  return [...rows.values()];
}

function connUpdate() {
  const el = document.getElementById('connState');
  if (!el) return;
  const panel = $('#syncPanel');
  if (!currentUser) { el.hidden = true; panel.hidden = true; return; }
  el.hidden = false;
  const connected = navigator.onLine && liveSrc && liveSrc.readyState === 1;
  const pending = syncPendingEntries();
  let stateName, title, detail, summary;
  if (recoveryWarningShown && saveStatus !== 'saved') {
    stateName = 'error';
    title = '本机草稿保存失败';
    detail = '请勿刷新 · 先导出未同步的内容';
    summary = '本机没有保存最新改动。请先导出笔记，待服务器确认后再离开页面。';
  } else if (saveStatus === 'error') {
    stateName = 'error';
    title = '保存失败，需要处理';
    detail = navigator.onLine ? '服务器未确认 · 可立即重试' : '网络不可用 · 请联网后重试';
    summary = '服务器尚未确认这些改动。可以立即重试，或先导出当前笔记。';
  } else if (saveStatus === 'saving' || saveStatus === 'dirty' || pending.length || hasPendingChanges()) {
    stateName = 'pending';
    title = Math.max(1, pending.length) + ' 项改动待同步';
    detail = saveStatus === 'saving' ? '正在写入服务器…' : '等待写入服务器';
    summary = '这些改动尚未全部得到服务器确认。';
  } else if (liveSyncError) {
    // liveRefresh 拉全量失败（efficiency.js 置标）：静默等于没失败过，不可接受（红线⑩）
    stateName = 'error';
    title = '同步数据拉取失败';
    detail = '其他设备可能有更新，本次未拉到 · 稍后自动重试';
    summary = '实时更新事件已收到，但全量拉取失败。可点击重试立即再拉一次，或等待下次更新事件自动重试。';
  } else if (!connected) {
    stateName = 'local';
    title = '本机内容已保存';
    detail = navigator.onLine ? '跨设备实时更新暂时中断' : '网络不可用 · 当前没有待同步改动';
    summary = '当前没有未保存改动，但跨设备实时更新通道暂时不可用。';
  } else {
    stateName = 'synced';
    title = '全部改动已同步';
    detail = (lastSaveSuccessAt ? relativeTime(lastSaveSuccessAt) + '保存 · ' : '') + '跨设备实时更新正常';
    summary = '所有改动均已写入服务器，其他设备可以收到更新。';
  }
  el.dataset.state = stateName;
  $('#connTitle').textContent = title;
  $('#connDetail').textContent = detail;
  $('#syncPanelSummary').textContent = summary;
  $('#syncPendingList').innerHTML = pending.length
    ? pending.map(item => '<div class="sync-pending-item"><span>' + esc(item.title) + '</span><small>' + esc(item.state) + '</small></div>').join('')
    : '<div class="sync-empty">没有待同步项目</div>';
  $('#btnSyncRetry').hidden = stateName === 'synced';
  $('#btnSyncExport').disabled = !currentNote();
}

// ---- I1：带动作的 toast（误删撤销用） ----
function toastAction(msg, actionLabel, fn) {
  const el = $('#toast');
  if (!el) return;
  el.innerHTML = '';
  const span = document.createElement('span');
  span.textContent = msg;
  const btn = document.createElement('button');
  btn.className = 'toast-act';
  btn.textContent = actionLabel;
  btn.addEventListener('click', () => { endActionToast(el); fn(); });
  el.appendChild(span);
  el.appendChild(btn);
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => endActionToast(el), 8000);
}

/* ==================== 第十轮：搜索跳转 + 侧栏后退（2026-09-21） ==================== */

// A3：正文命中跳转（Enter 下一处 / Shift+Enter 上一处 / Esc 退出）。
// 焦点在输入控件里时不劫持 Enter（那是用户在打字）。Esc 用 stopImmediatePropagation
// 抢在全局 Esc 链之前——高亮属于最顶层浮层语义，先关它再谈别的。
document.addEventListener('keydown', (e) => {
  const bar = document.getElementById('pvJump');
  if (!bar || bar.hidden || !searchHLMarks.length) return;
  if (e.defaultPrevented || e.isComposing || e.target.closest?.('input, textarea, select, [contenteditable]')) return;
  if (e.key === 'Enter' && e.target.closest?.('button, a, summary')) return;
  if (e.key === 'Escape' && (ctxEl || !$('#syncPanel').hidden || isSelectingNotes())) return;
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    searchHLIdx = (searchHLIdx + 1) % searchHLMarks.length;
    focusSearchHL(searchHLIdx, true);
  } else if (e.key === 'Enter' && e.shiftKey) {
    e.preventDefault();
    searchHLIdx = (searchHLIdx - 1 + searchHLMarks.length) % searchHLMarks.length;
    focusSearchHL(searchHLIdx, true);
  } else if (e.key === 'Escape') {
    e.stopImmediatePropagation();
    e.preventDefault();
    clearSearchHL();
  }
});

// C：编辑器聚焦 → 左栏后退（.pane-dim 的实际视觉在 style.css，媒体查询已挡掉移动端）
// Round35 B1：closest 判定——CM6 的聚焦元素是 #noteEditor 宿主内的 contenteditable
document.addEventListener('focusin', (e) => {
  if (e.target.closest && e.target.closest('#noteEditor')) $('#app').classList.add('pane-dim');
});
document.addEventListener('focusout', (e) => {
  if (e.target.closest && e.target.closest('#noteEditor')) $('#app').classList.remove('pane-dim');
});

let syncTriggerId = '';
function calculateSyncPanelPosition(anchor, panelSize, viewport, alignRight = false, clampBelow = false) {
  const desiredLeft = alignRight ? anchor.right - panelSize.width : anchor.left;
  const maxLeft = Math.max(8, viewport.width - panelSize.width - 8);
  const left = Math.max(8, Math.min(desiredLeft, maxLeft));
  const maxTop = Math.max(8, viewport.height - panelSize.height - 8);
  let top;
  if (clampBelow) top = Math.max(8, Math.min(anchor.bottom + 6, maxTop));
  else {
    const below = anchor.bottom + 8;
    top = below + panelSize.height <= viewport.height - 8 ? below : Math.max(8, anchor.top - panelSize.height - 8);
  }
  return { left, top };
}

function positionSyncPanel(trigger, alignRight = false, clampBelow = false) {
  const panel = $('#syncPanel');
  const position = calculateSyncPanelPosition(trigger.getBoundingClientRect(),
    { width: panel.offsetWidth, height: panel.offsetHeight },
    { width: window.innerWidth, height: window.innerHeight }, alignRight, clampBelow);
  panel.style.bottom = 'auto';
  panel.style.left = position.left + 'px';
  panel.style.top = position.top + 'px';
}

function closeSyncPanel(restore = true) {
  $('#syncPanel').hidden = true;
  $('#connState').setAttribute('aria-expanded', 'false');
  $('#saveBadge')?.setAttribute('aria-expanded', 'false');
  $('#qcSyncDetails')?.setAttribute('aria-expanded', 'false');
  const trigger = syncTriggerId ? document.getElementById(syncTriggerId) : null;
  trigger?.setAttribute('aria-expanded', 'false');
  if (restore) trigger?.focus({ preventScroll: true });
  syncTriggerId = '';
}

function toggleSyncPanel(trigger) {
  const panel = $('#syncPanel');
  if (!panel.hidden && syncTriggerId === trigger.id) { closeSyncPanel(); return; }
  if (syncTriggerId && syncTriggerId !== trigger.id) document.getElementById(syncTriggerId)?.setAttribute('aria-expanded', 'false');
  syncTriggerId = trigger.id;
  panel.hidden = false;
  $('#connState').setAttribute('aria-expanded', 'true');
  $('#saveBadge')?.setAttribute('aria-expanded', 'true');
  trigger.setAttribute('aria-expanded', 'true');
  connUpdate();
  panel.style.removeProperty('left');
  panel.style.removeProperty('top');
  panel.style.removeProperty('bottom');
  if (trigger.id === 'saveBadge') positionSyncPanel(trigger, true, true);
  else if (trigger.id === 'qcSyncDetails') positionSyncPanel(trigger);
  $('#btnSyncClose').focus({ preventScroll: true });
}

/* ------------------------- 绑定（由 events.js init() 调用） ------------------------- */
function initStatusBindings() {
  // .app 使用 overflow:hidden；把固定定位的浮层移到 body，避免窄侧栏裁掉说明和关闭钮。
  const syncPanel = document.getElementById('syncPanel');
  if (syncPanel && syncPanel.parentElement !== document.body) document.body.appendChild(syncPanel);
  // I1：网络事件联动离线指示
  $('#connState').setAttribute('aria-haspopup', 'dialog');
  $('#connState').addEventListener('click', e => toggleSyncPanel(e.currentTarget));
  $('#editorBody').addEventListener('click', e => {
    const badge = e.target.closest('#saveBadge');
    if (badge) toggleSyncPanel(badge);
  });
  $('#btnSyncClose').addEventListener('click', () => closeSyncPanel());
  document.addEventListener('pointerdown', e => {
    if (!syncPanel.hidden && !e.target.closest('#syncPanel, #connState, #saveBadge, #qcSyncDetails')) closeSyncPanel(false);
  });
  window.addEventListener('resize', () => { if (!syncPanel.hidden) closeSyncPanel(); });
  $('#btnSyncRetry').addEventListener('click', () => {
    if (!liveSrc && navigator.onLine) liveStart();
    liveSyncError = false;
    liveLastRefreshAt = 0; // 手动重试绕开 20s 节流
    liveRefresh();
    save();
    connUpdate();
  });
  $('#btnSyncExport').addEventListener('click', () => {
    if (currentNote()) $('#btnExport').click();
  });
  window.addEventListener('online', () => {
    connUpdate();
    if (hasPendingChanges()) save();
  });
  window.addEventListener('offline', connUpdate);
  document.addEventListener('jianji-savestate', connUpdate);
}
