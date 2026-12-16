/* =========================================================================
 * 简记 · mcp-remote.js —— 设置中心「开发者工具 → MCP 工具」区（Round53 2026-11-30）
 * MCP 客户端（Claude / Cursor / Cherry Studio 等）直接连 <页面地址>/mcp（远程接入）。
 * 本文件只管这一块的呈现与复制：配置文本按「令牌状态 × 客户端页签」生成。
 * 令牌清单与明文（tokensCache / mcpPlaintext）归 users.js 所有，那边的 loadTokens /
 * createToken 在数据变化后调用这里的刷新；事件绑定在 events-settings.js。
 * 令牌权限的显示、只读提示、技能包在 mcp-safety.js（Round54）。
 * ========================================================================= */
'use strict';

const MCP_TOOL_COUNT = 16; // 与后端 mcp_tools.TOOL_NAMES 同步（守卫 mcp-remote.test 比对两边的个数）
                           // Round54：13 → 16（只改一段 replace_in_note / 列历史版本 list_note_versions / 回到上一版 revert_note）
// 令牌明文只在创建响应里出现一次：选中「历史令牌」时配置里只能放占位符，
// 选中刚创建的令牌才嵌真实明文——这是令牌哈希化存储的安全约束，不是疏漏。
const MCP_PLACEHOLDER = '<把该令牌的明文粘到这里——明文仅创建时展示过一次>';
const MCP_HINTS = {
  // 通用配置页签（Round55 design/round55-mcp-copy.html）：Claude 网页版 / 桌面版的「自定义连接器」是从 Anthropic
  // 的服务器发起连接的，只在局域网里的简记连不上——所以不再让人去点那个入口，改指旁边的「Claude Code」页签
  json: 'Cursor / Cherry Studio：MCP 设置里「导入」这段配置。Claude 网页版 / 桌面版的「自定义连接器」是 Anthropic 的服务器来连的，简记需要在公网且开了 HTTPS 才连得上；只在局域网内的，请用旁边的「Claude Code」页签。',
  claude: '在终端执行；一条命令完成添加，之后可在 Claude Code 里用 /mcp 查看连接状态。',
};
const MCP_WARN = {
  none: '还没有令牌：先点「生成 MCP 令牌」新建一个专用令牌，再复制配置。',
  old: '这是历史令牌，明文无法再取回，配置里只能放占位符。想要能直接粘贴的配置，请点「生成 MCP 令牌」新建一个。',
};

function mcpServerUrl() {
  // M1b：单服务合并，页面所在 origin 即服务地址；MCP 端点固定挂在 /mcp
  return location.origin + '/mcp';
}

/* 令牌状态：fresh=刚创建（明文在手）/ old=历史令牌（库里只存哈希）/ none=还没有令牌 */
function mcpTokenState(tokens, plaintext, selectedId) {
  if (!tokens.length) return 'none';
  return plaintext && selectedId === plaintext.id ? 'fresh' : 'old';
}

/* 两种客户端的配置文本 */
function mcpConfigText(client, url, token) {
  if (client === 'claude') {
    return 'claude mcp add --transport http jianji ' + url + ' --header "Authorization: Bearer ' + token + '"';
  }
  return JSON.stringify({
    mcpServers: { jianji: { type: 'http', url, headers: { Authorization: 'Bearer ' + token } } },
  }, null, 2);
}

/* 本地接入（stdio 子进程）：仅当 AI 客户端和简记服务端在同一台电脑时可用 */
function mcpLocalConfigText(apiBase, token) {
  return JSON.stringify({
    mcpServers: {
      jianji: {
        command: 'backend/.venv/Scripts/python.exe',
        args: ['backend/mcp_server.py'],
        env: { JIANJI_API: apiBase, JIANJI_TOKEN: token },
      },
    },
  }, null, 2);
}

function renderMcpTokens() {
  const sel = $('#mcpTokenSel');
  if (!sel) return;
  const prev = sel.value;
  sel.innerHTML = '';
  if (!tokensCache.length) {
    const o = document.createElement('option');
    o.value = ''; o.textContent = '（还没有令牌，点「生成 MCP 令牌」创建）';
    sel.appendChild(o);
    renderMcpConfig();
    return;
  }
  for (const t of tokensCache) {
    const o = document.createElement('option');
    o.value = t.id;
    o.textContent = mcpTokenOptionText(t);   // 名称（可读写 / 只读 · 新 / 已使用）
    sel.appendChild(o);
  }
  if (mcpPlaintext && tokensCache.some(t => t.id === mcpPlaintext.id)) sel.value = mcpPlaintext.id;
  else if ([...sel.options].some(o => o.value === prev)) sel.value = prev;
  renderMcpConfig();
}

function renderMcpConfig() {
  const box = $('#mcpConfigBox');
  if (!box) return;
  const urlEl = $('#mcpUrl code');
  if (urlEl) urlEl.textContent = mcpServerUrl();
  const badge = $('#mcpToolCount');
  if (badge) badge.textContent = MCP_TOOL_COUNT + ' 个';
  const warn = $('#mcpWarn'), actions = $('#mcpActions'), local = $('#mcpLocal'), localBox = $('#mcpLocalBox');
  const state = mcpTokenState(tokensCache, mcpPlaintext, $('#mcpTokenSel').value);
  renderMcpReadOnlyTip();   // 选中只读令牌时的提示：没有令牌 / 登出时一并收起
  if (state === 'none') {
    box.textContent = ''; box.hidden = true;      // 登出后明文不得留在 DOM 里
    actions.hidden = true; local.hidden = true;
    if (localBox) localBox.textContent = '';
    warn.hidden = false; warn.textContent = MCP_WARN.none;
    return;
  }
  const token = state === 'fresh' ? mcpPlaintext.token : MCP_PLACEHOLDER;
  const on = $('#mcpTabs .mcp-tab.on');
  const client = on ? on.dataset.c : 'json';
  box.textContent = mcpConfigText(client, mcpServerUrl(), token);
  box.hidden = false; actions.hidden = false; local.hidden = false;
  $('#mcpHint').textContent = MCP_HINTS[client];
  $('#btnMcpCopy').title = state === 'fresh'
    ? '复制客户端配置（含令牌明文，注意保密）'
    : '复制配置框架（历史令牌明文不可回取，建议重新生成专用令牌）';
  warn.hidden = state === 'fresh';
  warn.textContent = MCP_WARN.old;
  if (localBox) localBox.textContent = mcpLocalConfigText(location.origin, token);
}

async function copyMcpConfig() {
  const ok = await copyText($('#mcpConfigBox').textContent);
  toast(ok ? '客户端配置已复制' : '复制失败，请手动选择复制');
}

async function copyMcpLocalConfig() {
  const ok = await copyText(($('#mcpLocalBox') || {}).textContent || '');
  toast(ok ? '本地接入配置已复制' : '复制失败，请手动选择复制');
}

async function copyMcpServerAddress() {
  const ok = await copyText(mcpServerUrl());
  toast(ok ? '服务器地址已复制' : '复制失败，请手动选择复制');
}
