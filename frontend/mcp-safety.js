/* =========================================================================
 * 简记 · mcp-safety.js —— 令牌权限与技能包在界面上的呈现（Round54 2026-12-09；文案 Round55 2026-12-12 更正一处）
 * 设计稿：design/round54-mcp-write-safety.html（本文件的文案与它逐字一致，
 * 守卫 tests/frontend/mcp-safety.test.cjs 比对两边）；其中 skillHint 以 design/round55-mcp-copy.html 为准。
 * 分工：令牌数据（tokensCache / mcpPlaintext）与创建流程归 users.js，MCP 区配置框的
 * 生成归 mcp-remote.js；这里只放三样共用的东西——
 *  1. 令牌权限（可读写 / 只读）怎么显示：列表里的标记、下拉选项里的字样、创建成功的第一行；
 *  2. MCP 区选中只读令牌时的提示，以及数据去向说明、技能包子块的文字（界面只留空位）；
 *  3. 技能包的复制 / 下载（同一份 frontend/skills/jianji/SKILL.md 的另外两个出口）。
 * 事件绑定在 events-settings.js。
 * ========================================================================= */
'use strict';

/* 界面文案：单一数据源（roTip / flow / skillDesc / createdRo / created 与 Round54 设计稿的 COPY 同名同值；
   skillHint 自 Round55 起以 design/round55-mcp-copy.html 为准——Claude Code 2.1.331 起连上即得，不必手动装） */
const SAFETY_COPY = {
  roTip: '这个令牌只能查询，AI 不会修改笔记。想让 AI 也能改笔记，请点「生成 MCP 令牌」新建一个可读写的。',
  flow: '连接后，AI 客户端会把检索到的笔记内容发给它背后的模型服务商；不想让 AI 看到的笔记，可设为「不参与 AI」。',
  skillDesc: '一份给 AI 客户端看的说明：在简记里怎么找、怎么读、怎么改、改错了怎么撤。',
  skillHint: 'Claude Code 2.1.331 及以上不用装：连上简记的 MCP 就会自动拿到。其它客户端：Cursor / Codex 放进 ~/.agents/skills/jianji/，旧版 Claude Code 放进 ~/.claude/skills/jianji/；Claude 网页版 / 桌面版在「设置 → 功能」里上传下载到的 zip。',
  createdRo: '只读令牌已创建（只能查询和读取；仅此一次显示，请立即复制）：',
  created: '令牌已创建（仅此一次显示，请立即复制）：',
};

// 技能包的两个地址：应用把 frontend/skills/ 整个目录当静态文件提供，zip 由服务端现场打包
const SKILL_TEXT_URL = '/skills/jianji/SKILL.md';
const SKILL_ZIP_URL = '/skills/jianji.zip';

/* 令牌权限：scope 由 /api/tokens 给出（full = 可读写，默认；readonly = 只读）。
 * 没有这个字段按可读写算——升级前建的令牌都是可读写，服务端对老行也是这么报的。 */
function tokenIsReadonly(t) {
  return !!t && t.scope === 'readonly';
}

function tokenScopeText(t) {
  return tokenIsReadonly(t) ? '只读' : '可读写';
}

/* 令牌列表里名称后面的权限标记：可读写是默认值（低调），只读用「注意」色 */
function tokenScopeBadgeHtml(t) {
  return '<span class="tok-scope' + (tokenIsReadonly(t) ? ' ro' : '') + '">' + tokenScopeText(t) + '</span>';
}

/* Round63：令牌有效期选项与状态徽标（单一数据源；兼容历史无 expiresAt 字段） */
const TOKEN_EXPIRY_OPTIONS = [
  { value: '0', label: '长期有效' },
  { value: '7', label: '7 天' },
  { value: '30', label: '30 天' },
  { value: '90', label: '90 天' },
  { value: '365', label: '365 天' },
];

function tokenExpiryState(t, now) {
  if (!t || t.expiresAt == null) return { kind: 'permanent', text: '' };
  const ts = Number(now != null ? now : Date.now());
  const diff = Number(t.expiresAt) - ts;
  if (diff <= 0) return { kind: 'expired', text: '已过期' };
  const days = Math.max(1, Math.ceil(diff / 86400000));
  if (days <= 7) return { kind: 'soon', text: '剩 ' + days + ' 天' };
  return { kind: 'active', text: '剩 ' + days + ' 天' };
}

function tokenExpiryBadgeHtml(t, now) {
  const st = tokenExpiryState(t, now);
  if (st.kind === 'permanent') return '';
  return '<span class="tok-exp' + (st.kind === 'expired' ? ' expired' : st.kind === 'soon' ? ' soon' : '') + '">' + st.text + '</span>';
}

/* Round64：令牌笔记本授权范围选项与徽标（单一数据源） */
function tokenNotebookOptions(notebooks) {
  const isEx = typeof notebookAiExcluded === 'function' ? notebookAiExcluded : () => false;
  const opts = [{ value: '', label: '全部笔记本' }];
  (notebooks || []).forEach(nb => {
    if (nb && nb.id && !isEx(nb)) {
      opts.push({ value: nb.id, label: '仅限：' + nb.name });
    }
  });
  return opts;
}

function tokenNotebookBadgeHtml(t) {
  if (!t || !t.notebookId) return '';
  if (t.notebookMissing) return '<span class="tok-nb missing">原笔记本已删</span>';
  const label = t.notebookName || '指定笔记本';
  return '<span class="tok-nb">仅限：' + esc(label) + '</span>';
}

/* MCP 区下拉里的选项文案：名称（权限 · 是否用过） */
function mcpTokenOptionText(t) {
  return t.name + '（' + tokenScopeText(t) + (t.lastUsedAt ? ' · 已使用' : ' · 新') + '）';
}

/* 创建成功后绿框里的第一行：只读令牌把「只能查询和读取」写明白 */
function createdTokenHeadline(readonly) {
  return '✓ ' + (readonly ? SAFETY_COPY.createdRo : SAFETY_COPY.created);
}

/* 静态文字回填（数据去向 / 技能包说明 / 装到哪）：文案只在本文件，index.html 里留空位 */
function initMcpSafetyText() {
  $('#mcpFlow').textContent = SAFETY_COPY.flow;
  $('#mcpSkillDesc').textContent = SAFETY_COPY.skillDesc;
  $('#mcpSkillHint').textContent = SAFETY_COPY.skillHint;
}

/* MCP 区：选中的令牌是只读时，在下拉正下方给一条提示（和触发它的下拉在同一视野） */
function renderMcpReadOnlyTip() {
  const tip = $('#mcpRoTip');
  if (!tip) return;
  const id = $('#mcpTokenSel').value;
  const on = tokenIsReadonly(tokensCache.find(t => t.id === id));
  tip.hidden = !on;
  if (on) $('#mcpRoText').textContent = SAFETY_COPY.roTip;
}

async function copySkillText() {
  let text;
  try {
    const res = await fetch(SKILL_TEXT_URL, { credentials: 'same-origin' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    text = await res.text();
  } catch (e) {
    toast('技能说明读取失败，请稍后重试');
    return;
  }
  const ok = await copyText(text);
  toast(ok ? '技能说明已复制' : '复制失败，请下载技能包后打开 SKILL.md 复制');
}

async function downloadSkillZip() {
  try {
    const res = await fetch(SKILL_ZIP_URL, { credentials: 'same-origin' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    downloadBlob(await res.blob(), 'jianji.zip');
    toast('技能包已开始下载');
  } catch (e) {
    toast('技能包下载失败，请稍后重试');
  }
}
