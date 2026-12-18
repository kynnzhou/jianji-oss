/* =========================================================================
 * 简记 · events-settings.js —— 设置与 AI 域绑定：设置中心/管理台入口/会话/
 * 令牌/MCP/Webhook/安全弹窗/AI 问答栏（Round28 W1 自 events.js 按域拆分，
 * 逐字搬移不改逻辑）
 * ========================================================================= */
'use strict';

/* ------------------------- 绑定（由 events.js init() 调用） ------------------------- */
function initSettingsBindings() {
  $('#btnUserManage').addEventListener('click', openAccountCenter);
  $('#userManageModal').addEventListener('click', (e) => {
    const tab = e.target.closest ? e.target.closest('.ac-tab') : null;
    if (tab) {
      acSwitchTab(tab.dataset.ac);
      if (tab.dataset.ac === 'ai') {
        loadAiServerConfig(); // Round44-2：模型下拉由 renderModelSelects 统一填充
        loadAiPrefs();
      }
      if (tab.dataset.ac === 'dev' && typeof loadMcpWriteLog === 'function') loadMcpWriteLog();
      if (tab.dataset.ac === 'about' && typeof updOnTabShown === 'function') updOnTabShown();
    }
  });
  $('#btnOpenAdmin').addEventListener('click', () => { window.open('/admin.html', '_blank', 'noopener'); });
  $('#btnSelfRename').addEventListener('click', () => { if (currentUser) renameUser(currentUser.id); });
  $('#btnSelfDisplay').addEventListener('click', () => { if (currentUser) updateDisplayName(currentUser.id); });
  bindBusyClick('#btnRevokeOthers', revokeOtherSessions);
  $('#mySessionList').addEventListener('click', (e) => {
    const btn = e.target.closest ? e.target.closest('button[data-sid]') : null;
    if (btn) revokeSession(btn.dataset.sid);
  });
  bindBusyClick('#btnAttachPurge', purgeUnreferencedAttachments);
  bindBusyClick('#btnExportAll', exportAllData);
  bindImportCenter();
  $('#btnBmGen').addEventListener('click', genClipBookmark);
  // 令牌创建：带参数的 createToken 一律包一层箭头函数（bindBusyClick 会把点击事件传给处理函数，
  // 直接绑会把事件对象当成令牌名）。「新建令牌」2026-10 起就是这样坏着的，Round54 修。
  bindBusyClick('#btnTokenAdd', () => createToken());
  bindBusyClick('#btnTokenAddRo', () => createToken(null, 'readonly'));
  bindBusyClick('#btnMcpLogRefresh', () => { if (typeof loadMcpWriteLog === 'function') loadMcpWriteLog(); });
  const mcpLogList = $('#mcpWriteLogList');
  if (mcpLogList) {
    mcpLogList.addEventListener('click', (e) => {
      const btn = e.target.closest ? e.target.closest('button[data-undo-id]') : null;
      if (btn && typeof undoMcpWrite === 'function') undoMcpWrite(btn.dataset.undoId, btn);
    });
  }
  bindBusyClick('#btnMcpToken', () => createToken('MCP'));
  bindBusyClick('#btnMcpTokenRo', () => createToken('MCP', 'readonly'));
  // Round54：技能包复制 / 下载 + MCP 区的静态说明文字（数据去向、技能包说明、装到哪）
  bindBusyClick('#btnSkillCopy', copySkillText);
  bindBusyClick('#btnSkillZip', downloadSkillZip);
  initMcpSafetyText();
  $('#btnMcpCopy').addEventListener('click', copyMcpConfig);
  $('#mcpTokenSel').addEventListener('change', renderMcpConfig);
  // Round53 远程接入：客户端页签切换 / 服务器地址复制（地址本身可点，键盘 Enter、空格同效）/ 本地接入配置复制
  $('#mcpTabs').addEventListener('click', (e) => {
    const tab = e.target.closest ? e.target.closest('.mcp-tab') : null;
    if (!tab) return;
    $('#mcpTabs').querySelectorAll('.mcp-tab').forEach((b) => b.classList.toggle('on', b === tab));
    renderMcpConfig();
  });
  const copyAddr = () => copyMcpServerAddress();
  $('#mcpUrl').addEventListener('click', copyAddr);
  $('#mcpUrl').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); copyAddr(); }
  });
  $('#btnUrlCopy').addEventListener('click', copyAddr);
  $('#btnMcpLocalCopy').addEventListener('click', copyMcpLocalConfig);
  bindBusyClick('#btnWebhookSave', saveWebhook);
  bindBusyClick('#btnWebhookTest', testWebhook);
  $('#btnUserClose').addEventListener('click', () => { $('#userManageModal').hidden = true; });
  $('#userManageModal').addEventListener('click', (e) => {
    if (e.target.id === 'userManageModal') $('#userManageModal').hidden = true;
  });
  $('#btnWebhookSecretCopy').addEventListener('click', copyWebhookSecret);
  $('#btnSecurity').addEventListener('click', openSecurityModal);
  $('#btnSecClose').addEventListener('click', () => { $('#securityModal').hidden = true; });
  $('#btnSecChangePass').addEventListener('click', handleSecChangePass);
  $('#securityModal').addEventListener('click', (e) => {
    if (e.target.id === 'securityModal') $('#securityModal').hidden = true;
  });
  // AI 问答栏
  $('#btnChatSend').addEventListener('click', sendChatMessage);
  $('#btnChatStop').addEventListener('click', () => cancelChatStream());
  $('#btnChatClear').addEventListener('click', clearChat);
  // 阶段三：会话条 + AI 助手
  $('#btnConvNew').addEventListener('click', newConversation);
  $('#btnConvList').addEventListener('click', openConvModal);
  $('#btnConvClose').addEventListener('click', () => { $('#convModal').hidden = true; });
  $('#convModal').addEventListener('click', (e) => {
    if (e.target.id === 'convModal') $('#convModal').hidden = true;
  });
  $('#btnAiAssist').addEventListener('click', runAiAssist);
  $('#chatInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      sendChatMessage();
    }
  });
  $('#btnChatSettings').addEventListener('click', openChatSettings);
  // Round31 W2：当前笔记上下文 chip（开关只影响本轮起的提问）
  const ctxChip = $('#chatCtxChip');
  if (ctxChip) ctxChip.addEventListener('click', () => {
    chatCtxOn = !chatCtxOn;
    ctxChip.classList.toggle('on', chatCtxOn);
    ctxChip.setAttribute('aria-pressed', String(chatCtxOn));
    toast(chatCtxOn ? '提问将附上当前笔记作为上下文' : '已切回全库检索');
  });
  bindBusyClick('#btnEmbRebuild', rebuildEmbeddings);
  $('#btnCloseSettings').addEventListener('click', closeChatSettings);
  bindBusyClick('#btnSaveSettings', saveChatSettings);
}
