'use strict';

async function loadTokens() {
  const box = $('#tokenList');
  if (!box) return;
  try {
    const d = await apiFetch('/api/tokens');
    tokensCache = d.items || [];
    renderMcpTokens();
    if (typeof loadMcpWriteLog === 'function') loadMcpWriteLog();
    if (!(d.items || []).length) {
      box.innerHTML = '<div class="backlink-empty">还没有令牌</div>';
      return;
    }
    box.innerHTML = '';
    for (const t of d.items) {
      const row = document.createElement('div');
      row.className = 'token-row';
      row.innerHTML =
        '<span class="nm"><b>' + esc(t.name) + '</b>' + tokenScopeBadgeHtml(t) +
        (typeof tokenNotebookBadgeHtml === 'function' ? tokenNotebookBadgeHtml(t) : '') +
        (typeof tokenExpiryBadgeHtml === 'function' ? tokenExpiryBadgeHtml(t) : '') +
        ' · ' + relativeTime(t.createdAt) +
        (t.lastUsedAt ? ' · 最近使用 ' + relativeTime(t.lastUsedAt) : ' · 未使用') + '</span>' +
        '<button class="ghost-btn danger sm" data-id="' + esc(t.id) + '">删除</button>';
      row.querySelector('button').addEventListener('click', async () => {
        const ok = await uiConfirm({
          title: '删除令牌「' + t.name + '」？',
          message: '使用它的快捷指令 / MCP 将立即失效。',
          danger: true, confirmText: '删除',
        });
        if (!ok) return;
        try {
          await apiFetch('/api/tokens/' + t.id, { method: 'DELETE' });
          loadTokens();
          toast('已删除');
        } catch (e) { toast(e.message || '删除失败'); }
      });
      box.appendChild(row);
    }
  } catch (e) {
    box.innerHTML = '<div class="backlink-empty">加载失败</div>';
  }
}

// scope：'readonly' = 只读令牌（只能查询和读取）；不传 = 可读写（默认）。
// ⚠️ 本函数带参数，绑到按钮上必须包一层箭头函数：bindBusyClick 会把点击事件对象传给处理函数，
// 直接写 bindBusyClick('#btnTokenAdd', createToken) 时事件对象会被当成 fixedName（命名框不弹，
// 请求体是 {"name":{}}）——2026-10 起就这样坏着，Round54 修；守卫见 tests/frontend/click-binding.test.cjs。
async function createToken(fixedName, scope) {
  const readonly = scope === 'readonly';
  let name = fixedName;
  let expiresInDays = 0;
  let notebookId = '';
  if (!name) {
    const expOpts = typeof TOKEN_EXPIRY_OPTIONS !== 'undefined' ? TOKEN_EXPIRY_OPTIONS : null;
    const nbOpts = (typeof tokenNotebookOptions === 'function' && typeof state !== 'undefined' && state && Array.isArray(state.notebooks))
      ? tokenNotebookOptions(state.notebooks) : null;
    const extraSelect = (nbOpts && nbOpts.length > 1)
      ? { label: '授权笔记本范围（限定后该令牌只能读写所选笔记本）', options: nbOpts, value: '' }
      : null;
    const res = await uiPrompt(readonly
      ? { title: '新建只读令牌', message: '只能查询和读取，不能修改笔记——适合只想让 AI 看笔记的场景。',
          label: '令牌名称（如：只给 AI 看笔记）', placeholder: '只给 AI 看笔记',
          selectLabel: '有效期（到期后开放 API 与 MCP 自动失效）', selectOptions: expOpts, selectValue: '30',
          extraSelect: extraSelect, confirmText: '创建' }
      : { title: '新建开放 API 令牌', label: '令牌名称（如：iPhone 快捷指令）', placeholder: 'iPhone 快捷指令',
          selectLabel: '有效期（到期后开放 API 与 MCP 自动失效）', selectOptions: expOpts, selectValue: '0',
          extraSelect: extraSelect, confirmText: '创建' });
    if (res === null) return;
    name = Array.isArray(res) ? res[0] : res;
    expiresInDays = Array.isArray(res) ? (parseInt(res[1], 10) || 0) : 0;
    notebookId = Array.isArray(res) && res.length > 2 ? String(res[2] || '') : '';
  }
  try {
    const body = { name: name || '', scope: readonly ? 'readonly' : 'full' };
    if (expiresInDays > 0) body.expiresInDays = expiresInDays;
    if (notebookId) body.notebookId = notebookId;
    const d = await apiFetch('/api/tokens', { method: 'POST', body: body });
    const box = $('#newTokenBox');
    box.hidden = false;
    box.innerHTML = createdTokenHeadline(readonly) + '<br>' + esc(d.token);
    mcpPlaintext = { id: d.id, name: d.name || name, token: d.token, scope: d.scope };
    toast(readonly ? '只读令牌已创建，请立即复制保存' : '令牌已创建，请立即复制保存');
    loadTokens();
    renderMcpConfig();   // 新令牌明文在手，直接生成可复制的 MCP 客户端配置
  } catch (e) {
    toast(e.message || '创建失败');
  }
}

/* MCP 工具区的呈现与复制（renderMcpTokens / renderMcpConfig / copyMcpConfig 等）在 mcp-remote.js：
 * Round53 远程接入后配置按「令牌状态 × 客户端页签」生成，自成模块，不往本文件堆。
 * 令牌权限（可读写 / 只读）怎么显示、技能包的复制与下载在 mcp-safety.js（Round54）。 */

async function loadWebhook() {
  const secretBox = $('#webhookSecretBox');
  const secretStatus = $('#webhookSecretStatus');
  if (secretBox) secretBox.hidden = true;
  try {
    const d = await apiFetch('/api/webhook');
    const el = $('#webhookUrl');
    if (el) el.value = d.url || '';
    if (secretStatus) {
      secretStatus.hidden = !d.hasSecret;
      secretStatus.textContent = d.hasSecret
        ? '签名密钥已配置。简记不会再次返回明文；遗失时请清空保存后重新配置。'
        : '';
    }
  } catch (e) {
    if (secretStatus) { secretStatus.hidden = false; secretStatus.textContent = 'Webhook 状态加载失败：' + (e.message || '请稍后重试'); }
  }
}

async function saveWebhook() {
  const err = $('#webhookError');
  if (err) err.textContent = '';
  try {
    const d = await apiFetch('/api/webhook', { method: 'PUT', body: { url: $('#webhookUrl').value.trim() } });
    const secretBox = $('#webhookSecretBox');
    const secretValue = $('#webhookSecretValue');
    const secretStatus = $('#webhookSecretStatus');
    if (d.secretShownOnce && d.secret) {
      secretValue.textContent = d.secret;
      secretBox.hidden = false;
      secretStatus.hidden = true;
    } else {
      secretBox.hidden = true;
      const configured = !!$('#webhookUrl').value.trim();
      secretStatus.hidden = !configured;
      secretStatus.textContent = configured
        ? '签名密钥已配置。简记不会再次返回明文；遗失时请清空保存后重新配置。'
        : '';
    }
    toast('Webhook 已保存');
  } catch (e) {
    if (err) err.textContent = e.message || '保存失败';
  }
}

async function copyWebhookSecret() {
  const value = ($('#webhookSecretValue').textContent || '').trim();
  if (!value) { toast('没有可复制的签名密钥'); return; }
  const ok = await copyText(value);
  toast(ok ? '签名密钥已复制，请妥善保存' : '复制失败，请手动选择复制');
}

async function testWebhook() {
  try {
    await apiFetch('/api/webhook/test', { method: 'POST' });
    toast('测试通知已发出（异步投递）');
  } catch (e) {
    toast(e.message || '发送失败');
  }
}

/* ------------------------- 存储与附件（阶段1） ------------------------- */
function fmtBytes(n) {
  n = Number(n) || 0;
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
  return (n / 1024 / 1024).toFixed(1) + ' MB';
}

async function loadAttachmentUsage() {
  const el = $('#attachUsage');
  const btn = $('#btnAttachPurge');
  if (!el) return;
  el.textContent = '读取中…';
  if (btn) btn.hidden = true;
  try {
    const d = await apiFetch('/api/attachments/usage');
    el.innerHTML = '<b>' + d.total + '</b> 个附件 · 已用 <b>' + fmtBytes(d.totalBytes) + '</b>' +
      (d.quotaBytes ? ' / ' + fmtBytes(d.quotaBytes) : '（未设总量上限）') +
      (d.unreferenced
        ? '　·　其中 <b style="color:var(--warn)">' + d.unreferenced + '</b> 个未引用（' + fmtBytes(d.unreferencedBytes) + '）'
        : '　·　全部被笔记引用');
    if (btn) btn.hidden = !d.unreferenced;
  } catch (e) {
    el.textContent = '读取失败：' + (e.message || '');
  }
}

async function purgeUnreferencedAttachments() {
  const ok = await uiConfirm({
    title: '清理未引用附件？',
    message: '不被任何笔记正文使用的附件将被删除（回收站中的笔记仍受保护）。此操作不可撤销。',
    danger: true, confirmText: '清理',
  });
  if (!ok) return;
  try {
    const d = await apiFetch('/api/attachments/unreferenced', { method: 'DELETE' });
    toast('已清理 ' + (d.deleted || 0) + ' 个附件，释放 ' + fmtBytes(d.freedBytes));
  } catch (e) {
    toast(e.message || '清理失败');
  }
  loadAttachmentUsage();
}

// 全量导出（阶段2）：zip = 笔记 .md（按笔记本分目录，带 frontmatter）+ 附件
async function exportAllData() {
  toast('正在打包…');
  try {
    const withAttach = $('#expAttachments') ? $('#expAttachments').checked : true;
    const withTrash = $('#expTrash') ? $('#expTrash').checked : false;
    const res = await fetch(API_BASE + '/api/export/all?attachments=' + (withAttach ? 1 : 0)
      + '&trash=' + (withTrash ? 1 : 0), {
      credentials: 'same-origin',  // M1：同源 cookie
    });
    if (!res.ok) {
      let msg = 'HTTP ' + res.status;
      try { msg = (await res.json()).detail || msg; } catch (e) { /* 非 JSON 错误体 */ }
      throw new Error(msg);
    }
    downloadBlob(await res.blob(), 'jianji-export-' + new Date().toISOString().slice(0, 10) + '.zip');
    toast('导出完成，已开始下载');
    $('#userManageModal').hidden = true;
  } catch (e) {
    toast(e.message || '导出失败');
  }
}
