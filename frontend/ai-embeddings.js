/* =========================================================================
 * 简记 · ai-embeddings.js —— 语义检索状态治理（Round63，设计稿 round59-semantic-search-governance.html）
 * 从 chat.js 拆出 loadEmbStatus / rebuildEmbeddings（chat.js 已超 700 行，不往旧文件追加）：
 *  1. 持续轮询 /api/ai/embeddings/status，实时展示 done / total 进度条；
 *  2. 展示服务端返回的安全失败提示（仅所属用户可见）并提供一键重试；
 *  3. 明示数据去向（哪些笔记文本与查询词会发往管理员配置的 Embedding 服务，以及降级机制）。
 * ========================================================================= */
'use strict';

let _embPollTimer = null;

function _embStopPoll() {
  if (_embPollTimer) {
    clearTimeout(_embPollTimer);
    _embPollTimer = null;
  }
}

function _embEnsureBox() {
  const statusEl = document.getElementById('embStatus');
  if (!statusEl || !statusEl.parentNode) return null;
  let box = document.getElementById('embGovBox');
  if (!box) {
    box = document.createElement('div');
    box.id = 'embGovBox';
    box.className = 'emb-gov';
    statusEl.insertAdjacentElement('afterend', box);
  }
  return box;
}

function _embRender(d) {
  const el = document.getElementById('embStatus');
  const rb = document.getElementById('btnEmbRebuild');
  if (!el) return;
  if (rb) rb.hidden = !d.configured;
  const box = _embEnsureBox();
  if (!d.configured) {
    el.textContent = '语义检索未启用（当前为全文检索）';
    if (box) {
      box.innerHTML =
        '<div class="emb-note">数据去向：未配置 Embedding 服务时，所有搜索均在本机数据库内完成，不外发任何文本。</div>';
    }
    return;
  }
  const done = Number(d.rebuildDone || 0);
  const total = Number(d.rebuildTotal || 0);
  const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
  el.textContent = '语义检索已启用（' + (d.model || '') + '）：已有向量 ' +
    (d.withVectors || 0) + ' / ' + (d.totalNotes || 0) + ' 篇' +
    (d.rebuildRunning ? (total > 0 ? ' · 重建中 ' + done + ' / ' + total : ' · 重建中…') : '');

  if (!box) return;
  let html = '';
  if (d.rebuildRunning) {
    html += '<div class="emb-prog" role="status" aria-live="polite">' +
      '<div class="emb-prog-head"><span>正在构建语义索引…</span><span>' +
      (total > 0 ? done + ' / ' + total + ' 篇（' + pct + '%）' : '扫描待建笔记中') +
      '</span></div>' +
      '<div class="emb-bar"><div class="emb-bar-fill" style="width:' + (total > 0 ? pct : 12) + '%"></div></div>' +
      '</div>';
  } else if (d.lastError) {
    html += '<div class="emb-err" role="alert">' +
      '<span>最近一次重建失败：' + esc(d.lastError) + '（全文检索不受影响）</span>' +
      '<button type="button" class="ghost-btn sm" id="btnEmbRetry">重试重建</button>' +
      '</div>';
  }
  html += '<div class="emb-note">数据去向：启用后，未设为「不参与 AI」的笔记标题与正文（建索引时）及搜索词（查询时）会发往管理员配置的 Embedding 服务；服务异常时自动回落全文检索。</div>';
  box.innerHTML = html;
  const retry = document.getElementById('btnEmbRetry');
  if (retry) retry.addEventListener('click', () => rebuildEmbeddings());
}

async function loadEmbStatus() {
  _embStopPoll();
  const el = document.getElementById('embStatus');
  if (!el) return;
  try {
    const d = await apiFetch('/api/ai/embeddings/status');
    if (!el.isConnected) return;
    _embRender(d);
    if (d.rebuildRunning && el.isConnected) {
      _embPollTimer = setTimeout(() => { loadEmbStatus(); }, 2000);
    }
  } catch (e) {
    if (el.isConnected) el.textContent = '语义检索状态读取失败：' + (e.message || '请稍后重试');
  }
}

async function rebuildEmbeddings() {
  const rb = document.getElementById('btnEmbRebuild');
  if (rb) rb.disabled = true;
  try {
    const d = await apiFetch('/api/ai/embeddings/rebuild', { method: 'POST' });
    toast(d.msg || '重建已开始');
    await loadEmbStatus();
  } catch (e) {
    toast(e.message || '重建失败');
  } finally {
    if (rb && rb.isConnected) rb.disabled = false;
  }
}
