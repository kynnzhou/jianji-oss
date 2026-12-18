'use strict';

// 每条速记只认包含自身 ID 的保存回执。失败保留独立快照，下一条输入永远不被异步回填写掉。
const captureReceipts = new Map();
let captureShown = '';
let captureInputOwner = '';
let captureResultTimer;
let captureEpoch;

function captureMessage(item) {
  if (item.status === 'saved') return '已同步 · 已记下到「' + item.book + '」';
  const local = item.local ? '本机已保存' : '本机保存失败，请勿刷新';
  if (item.status === 'error') return '同步失败 · ' + local;
  return local + (item.status === 'saving' ? ' · 正在同步' : ' · 待同步');
}

function resetCaptureSession() {
  if (captureEpoch === saveEpoch) return;
  if (captureEpoch !== undefined) {
    $('#qcText').value = '';
    autoGrowQuickCapture();
  }
  captureEpoch = saveEpoch;
  captureInputOwner = captureShown = '';
  captureReceipts.clear();
  renderCaptureFeedback();
}

function renderCaptureFeedback() {
  clearTimeout(captureResultTimer);
  const result = $('#qcResult');
  const original = $('#qcOriginal');
  const syncDetails = $('#qcSyncDetails');
  const entries = [...captureReceipts.values()];
  const item = captureReceipts.get(captureShown) || entries[0];
  if (!item) {
    const panel = $('#syncPanel');
    const ownsPanel = syncTriggerId === syncDetails.id && !panel.hidden;
    const focusWasInCaptureFlow = document.activeElement === syncDetails || ownsPanel && panel.contains(document.activeElement);
    result.hidden = true;
    if (ownsPanel) closeSyncPanel(false);
    syncDetails.hidden = true;
    syncDetails.setAttribute('aria-expanded', 'false');
    if (focusWasInCaptureFlow) $('#qcText').focus({ preventScroll: true });
    original.querySelector('pre').textContent = '';
    $('#qcResultText').textContent = '';
    return;
  }
  result.hidden = false;
  captureShown = item.id;
  if (item.status === 'saved') {
    const panel = $('#syncPanel');
    const ownsPanel = syncTriggerId === syncDetails.id && !panel.hidden;
    const focusWasInCaptureFlow = document.activeElement === syncDetails || ownsPanel && panel.contains(document.activeElement);
    if (ownsPanel) closeSyncPanel(false);
    syncDetails.hidden = true;
    if (focusWasInCaptureFlow) $('#qcContinue').focus({ preventScroll: true });
  } else {
    syncDetails.hidden = false;
  }
  const recover = item.status === 'error' || (!item.local && item.status !== 'saved');
  result.dataset.state = recover ? 'error' : item.status;
  const position = entries.length > 1 ? (entries.indexOf(item) + 1) + '/' + entries.length + ' · ' : '';
  $('#qcResultText').textContent = position + captureMessage(item);
  $('#qcNext').hidden = entries.length < 2;
  original.hidden = !recover;
  if (original.dataset.id !== item.id || !recover) original.open = false;
  original.dataset.id = item.id;
  original.querySelector('pre').textContent = recover ? item.content : '';
  $('#qcExport').hidden = !recover;
  $('#qcRetry').hidden = item.status === 'saved' || item.status === 'saving' && item.local;
  $('#qcRetry').textContent = item.status === 'saving' ? '重试本机保存' : '重试';
  if (item.status === 'saved') {
    captureResultTimer = setTimeout(() => {
      if (result.contains(document.activeElement)) return;
      captureReceipts.delete(item.id);
      renderCaptureFeedback();
    }, 8000);
  }
}

function releaseCaptureInput(item) {
  if (captureInputOwner !== item.id || (!item.local && item.status !== 'saved')) return;
  const ta = $('#qcText');
  if (ta.value === item.content) {
    ta.value = '';
    autoGrowQuickCapture();
  }
  captureInputOwner = '';
}

function trackQuickCapture(note, ta) {
  resetCaptureSession();
  for (const [id, item] of captureReceipts) if (item.status === 'saved') captureReceipts.delete(id);
  const item = { id: note.id, title: note.title, content: ta.value,
    book: notebookById(note.notebookId)?.name || '笔记本', status: 'queued', local: false };
  captureReceipts.set(item.id, item);
  captureShown = captureInputOwner = note.id;
  // 在途有其他批次时 save() 只会排队，必须单独确认第二条也已经写入本机。
  if (saveStatus === 'saving') item.local = persistRecovery() === true;
  save();
  releaseCaptureInput(item);
  renderCaptureFeedback();
}

function retryCapture(item) {
  if (!item || !noteById(item.id)) { toast('这条笔记已移除，请先导出原文'); return; }
  if (item.status !== 'saving') {
    if (!dirty.notes.has(item.id)) markNote(item.id);
    item.status = 'queued';
    save();
  }
  if (item.status === 'queued' || !item.local) item.local = persistRecovery() === true;
  releaseCaptureInput(item);
  renderCaptureFeedback();
}

function retryUnstoredCapture(ta) {
  const item = captureReceipts.get(captureInputOwner);
  if (!item || item.content !== ta.value) return false;
  retryCapture(item);
  return true;
}

function handleCaptureBatch({ detail }) {
  resetCaptureSession();
  let changed = false;
  for (const id of detail.ids) {
    const item = captureReceipts.get(id);
    if (!item || item.status === 'saved') continue;
    changed = true;
    item.status = detail.status;
    item.local = detail.local === true;
    releaseCaptureInput(item);
    if (item.status === 'saved' && captureReceipts.size > 1) captureReceipts.delete(id);
    if (item.status === 'error') captureShown = id;
  }
  if (changed) renderCaptureFeedback();
}

function bindQuickCaptureFeedback() {
  resetCaptureSession();
  document.addEventListener('jianji-savebatch', handleCaptureBatch);
  document.addEventListener('jianji-savestate', resetCaptureSession);
  $('#qcText').addEventListener('input', () => { captureInputOwner = ''; });
  $('#qcNext').addEventListener('click', () => {
    const ids = [...captureReceipts.keys()];
    captureShown = ids[(ids.indexOf(captureShown) + 1) % ids.length];
    renderCaptureFeedback();
  });
  $('#qcRetry').addEventListener('click', () => retryCapture(captureReceipts.get(captureShown)));
  $('#qcSyncDetails').addEventListener('click', e => toggleSyncPanel(e.currentTarget));
  $('#qcExport').addEventListener('click', () => {
    const item = captureReceipts.get(captureShown);
    if (item) exportMarkdownNote(item);
  });
  $('#qcContinue').addEventListener('click', () => {
    if (!noteById(captureShown)) { toast('这篇笔记已不在列表中'); return; }
    openNote(captureShown);
    if (captureReceipts.get(captureShown)?.status === 'saved') captureReceipts.delete(captureShown);
    renderCaptureFeedback();
    setTimeout(() => { if (JJEd.has()) JJEd.focus(); }, 0);
  });
}
