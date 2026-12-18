/* =========================================================================
 * 简记 · mcp-write-log.js —— 外部 / MCP 最近改动与一键还原（Round64）
 * 独立模块（遵守 AGENTS 规则 6 单文件 ≤300 行限制）：
 *  - 从 GET /api/tokens/write-log 加载当前用户最近 30 条外部写操作；
 *  - 点击「还原」调 POST /api/tokens/write-log/{id}/undo；
 *  - 若笔记在改动后又被用户手工修改过（409），弹确认框让用户决定是否强制还原。
 * ========================================================================= */
'use strict';

let mcpWriteLogCache = [];

async function loadMcpWriteLog() {
  const box = $('#mcpWriteLogList');
  if (!box) return;
  try {
    const d = await apiFetch('/api/tokens/write-log?limit=30');
    mcpWriteLogCache = d.items || [];
    renderMcpWriteLog();
  } catch (e) {
    box.innerHTML = '<div class="backlink-empty">改动记录加载失败</div>';
  }
}

function renderMcpWriteLog() {
  const box = $('#mcpWriteLogList');
  if (!box) return;
  if (!mcpWriteLogCache.length) {
    box.innerHTML = '<div class="backlink-empty">最近还没有外部应用或 MCP 的改动记录</div>';
    return;
  }
  box.innerHTML = '';
  for (const item of mcpWriteLogCache) {
    const row = document.createElement('div');
    row.className = 'mcp-log-row';
    const actCls = item.action === 'delete' ? ' del' : item.action === 'create' ? ' add' : '';
    const title = item.noteTitle || '无标题笔记';
    const metaParts = [];
    if (item.notebookName) metaParts.push(item.notebookName);
    if (item.tokenName) metaParts.push('令牌「' + item.tokenName + '」');
    if (item.createdAt) metaParts.push(relativeTime(item.createdAt));
    row.innerHTML =
      '<div class="mcp-log-main">' +
        '<div class="mcp-log-top"><span class="mcp-log-act' + actCls + '">' + esc(item.actionText || item.action || '改动') + '</span>' +
          '<b class="mcp-log-title">' + esc(title) + '</b></div>' +
        '<div class="mcp-log-meta">' + esc(metaParts.join(' · ')) + '</div>' +
      '</div>' +
      (item.undoneAt
        ? '<span class="mcp-log-undone">已还原</span>'
        : '<button class="ghost-btn sm" type="button" data-undo-id="' + esc(item.id) + '">还原</button>');
    box.appendChild(row);
  }
}

async function undoMcpWrite(logId, btn) {
  if (!logId) return;
  if (btn) btn.disabled = true;
  try {
    await apiFetch('/api/tokens/write-log/' + encodeURIComponent(logId) + '/undo', {
      method: 'POST',
      body: { force: false },
    });
    toast('已还原该次改动');
    await loadMcpWriteLog();
    if (typeof load === 'function') load();
  } catch (e) {
    if (e && e.status === 409) {
      const ok = await uiConfirm({
        title: '笔记后续又被修改过',
        message: (e.message || '直接还原会覆盖这之后的手工编辑。') + '\n还原前当前内容仍会先存进历史版本，确定强制还原吗？',
        danger: true,
        confirmText: '强制还原',
      });
      if (ok) {
        try {
          await apiFetch('/api/tokens/write-log/' + encodeURIComponent(logId) + '/undo', {
            method: 'POST',
            body: { force: true },
          });
          toast('已强制还原该次改动');
          await loadMcpWriteLog();
          if (typeof load === 'function') load();
        } catch (e2) {
          toast(e2.message || '还原失败');
        }
      }
    } else {
      toast((e && e.message) || '还原失败');
    }
  } finally {
    if (btn) btn.disabled = false;
  }
}

function clearMcpWriteLogUi() {
  mcpWriteLogCache = [];
  const box = $('#mcpWriteLogList');
  if (box) box.innerHTML = '';
}
