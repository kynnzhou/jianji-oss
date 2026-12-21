/* =========================================================================
 * 简记 · events.js
 * init() 编排与页面级核心绑定（认证/全局快捷键/关页冲刷/移动导航）。
 *
 * 2026-08-22 审计后由单文件 app.js（2488 行）按域拆分；Round28 W1（2026-10-03）
 * 进一步按域拆出：events-editor（编辑器）/ events-capture（快速捕获）/
 * events-panels（面板弹窗）/ events-list（中栏列表）/ events-status（同步状态）/
 * events-settings（设置与 AI）/ events-toolbar（编辑器浮层）。
 * ⚠️ 这些文件是普通 <script>（非 ES module），共享同一个全局作用域，
 *    **加载顺序有依赖**，唯一权威顺序见 index.html 的 <script> 序列。
 *    前端 node 测试也从 index.html 解析该顺序，避免两处走偏。
 * ========================================================================= */
'use strict';

function init() {
  // 各域绑定（函数体在各域文件，逐字搬移自原 init）
  initPanelBindings();    // 主题/专注/布局切换/编辑器折叠面板委托
  initModalBindings();    // 弹窗：历史/回收站/分享/模板/年度回顾
  initEditorBindings();   // 工具栏/模式切换/编辑器输入与粘贴
  initCaptureBindings();  // 快速捕获/语音速记/今日笔记
  initListBindings();     // 全部笔记/新建/视图切换/日历/搜索
  initSettingsBindings(); // 设置中心/令牌/MCP/Webhook/安全弹窗/AI 问答栏
  initSmartViewBindings(); // Round42：智能视图（左栏/工作区/拖拽改标签）
  initStatusBindings();   // 同步指示器/网络事件
  initAiModelBindings();  // Round44：问答栏模型临时切换（ai-models.js）
  initAgentBindings();    // Round44：AI 动手模式开关（ai-agent.js）
  if (typeof initUrlStateBindings === 'function') initUrlStateBindings(); // URL hash 同步与前进后退

  // .app 使用 overflow:hidden；把固定定位的浮层移到 body，避免窄侧栏裁掉说明和关闭钮。
  const syncPanel = document.getElementById('syncPanel');
  if (syncPanel && syncPanel.parentElement !== document.body) document.body.appendChild(syncPanel);

  $('#btnAuthLogin').addEventListener('click', handleAuthLogin);
  $('#btnAuthRegister').addEventListener('click', handleAuthRegister);
  $('#btnShowRegister').addEventListener('click', () => {
    showAuthView('register');
    $('#regName').focus();
  });
  $('#btnShowLogin').addEventListener('click', () => {
    showAuthView('login');
    $('#authName').focus();
  });
  $('#btnShowForgot').addEventListener('click', () => showAuthView('forgot'));
  $('#btnForgotBack').addEventListener('click', () => showAuthView('login'));
  $('#authPass').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') handleAuthLogin();
  });
  $('#regPass2').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') handleAuthRegister();
  });
  // 公网 HTTPS 下关闭自助注册（仅管理员可从「用户管理 → 新建用户」创建账号）
  if (location.protocol === 'https:') {
    const br = $('#btnShowRegister');
    if (br) br.hidden = true;
  }
  bindBusyClick('#btnLogout', async () => {
    const ok = await uiConfirm({
      title: '退出当前账号？',
      message: '退出前会先保存改动。下次使用需要重新登录。',
      confirmText: '退出登录', danger: true,
    });
    if (ok) await logoutUser();
  });
  $('#btnCommandPalette').addEventListener('click', cmdkOpen);

  // Ctrl / Cmd + S 手动保存；格式化快捷键（仅编辑框内）；Esc 关闭设置弹窗
  document.addEventListener('keydown', (e) => {
    // Round35 B1：编辑框判定走 closest（CM6 的 contenteditable 在 #noteEditor 宿主内）
    const inEd = (t) => t && t.closest && t.closest('#noteEditor');
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
      e.preventDefault();
      save(); // 不再盲 toast「已保存」（审计 Low）：保存异步且可能失败，状态由保存徽标表达
    } else if ((e.ctrlKey || e.metaKey) && e.key === '`' && inEd(e.target)) {
      e.preventDefault();
      execFormat('inlinecode');
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'b' && inEd(e.target)) {
      e.preventDefault();
      execFormat('bold');
    } else if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'i' && inEd(e.target)) {
      e.preventDefault();
      execFormat('italic');
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k' && inEd(e.target)) {
      e.preventDefault();
      execFormat('link');
    } else if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'x' && inEd(e.target)) {
      // 第六轮 I4：补上 title 里承诺已久的删除线快捷键（此前是死快捷键）
      e.preventDefault();
      execFormat('strike');
    } else if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'f') {
      e.preventDefault();
      setFocusMode(!$('#app').classList.contains('focus-mode'));
    } else if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'p') {
      // 效率批：命令面板（Ctrl+P；浏览器「打印」在笔记应用里让位，面板开着也不弹打印）
      e.preventDefault();
      if ($('#cmdkModal').hidden) cmdkOpen();
    } else if ((e.ctrlKey || e.metaKey) && e.key === '/') {
      // 第六轮 I4：快捷键帮助面板
      e.preventDefault();
      if ($('#helpModal').hidden) openHelpPanel();
      else $('#helpModal').hidden = true;
    } else if (e.key === 'Escape') {
      // 分层弹窗先关（2026-09-21 审计 Low）：安全弹窗叠在用户管理之上、聊天设置叠在
      // 聊天入口层之上——旧链按固定顺序会先关底层，把顶层弹窗留在屏幕上
      if (aiRewriteEsc()) {
        // Round31 W2：改写弹层是当前最顶层（两级取消在 ai-rewrite.js 内部处理）
      } else if (edOverlayEsc()) {
        // Round28 W1：编辑器浮层（浮动格式条/行首插入菜单）是当前最顶层，先吃 Esc
      } else if (ctxEl) ctxClose();
      else if (!$('#syncPanel').hidden) closeSyncPanel();
      else if (!$('#editorMoreMenu').hidden) closeEditorMore();
      else if ($('#app').classList.contains('focus-mode')) setFocusMode(false);
      else if (!$('#cmdkModal').hidden) $('#cmdkModal').hidden = true;
      else if (!$('#helpModal').hidden) $('#helpModal').hidden = true;
      else if (!$('#importModal').hidden) closeImportCenter();
      else if (!$('#securityModal').hidden) $('#securityModal').hidden = true;
      else if (!$('#userManageModal').hidden) $('#userManageModal').hidden = true;
      else if (!$('#templateModal').hidden) $('#templateModal').hidden = true;
      else if (!$('#wrappedModal').hidden) $('#wrappedModal').hidden = true;
      else if (!$('#trashModal').hidden) $('#trashModal').hidden = true;
      else if (!$('#historyModal').hidden) $('#historyModal').hidden = true;
      else if (graphState) closeGraph();
      else if (!$('#reviewModal').hidden) $('#reviewModal').hidden = true;
      else if (!$('#shareModal').hidden) $('#shareModal').hidden = true;
      else if (!$('#dropMdModal').hidden) closeDropMdModal();
      else if (!$('#convModal').hidden) $('#convModal').hidden = true;
      else if (isSelectingNotes()) exitSelection();
      else if (typeof workspaceContextOpen === 'function' && workspaceContextOpen()) closeWorkspaceContext();
      else closeThemeMenu();
    }
  });

  // 关页面前冲刷待保存增量。必须带 keepalive：否则文档一销毁请求就被取消，
  // 而脏标记是乐观清空的（改成增量保存后，丢掉的这批不会再被下一次全量补回来）。
  // 在途批次由本机草稿兜底，避免关页时并发请求覆盖恢复快照。
  window.addEventListener('beforeunload', () => {
    persistRecovery(); // keepalive 请求可能在页面销毁时失败；本机草稿必须先落盘
    if (saveStatus !== 'saving') save({ keepalive: true });
  });

  // 移动端单栏（阶段三）：≤768px 初始只显示编辑器，底部导航切换
  showMobilePane('editor');
  $('#mobileNav').addEventListener('click', (e) => {
    const btn = e.target.closest('button');
    if (!btn) return;
    // 第四轮：命令面板是浮层动作，不是面板切换
    if (btn.id === 'btnMobileCmdk') { cmdkOpen(); return; }
    const pane = btn.dataset.pane;
    showMobilePane(pane);
  });

  renderAll();
  renderChat();
  setChatStatus();
  initAuthUI();
  loadAiServerConfig(); // 阶段一：刷新 AI 服务端配置状态（未登录/不可达时静默）
}

// ---- 第六轮 I 包绑定（efficiency.js 的 DOMContentLoaded 调用；conn/sync 部分
//      已按域移入 events-status.js 的 initStatusBindings，此处只留列表/编辑器附加项） ----
function bindR6Interactions() {
  bindNoteWorkflow();
  bindDragAndDrop();
  bindContextMenus();
  bindWikilinkPreview();
  bindSearchKeys();
  // I4：移动端返回列表
  const back = document.getElementById('btnBackToList');
  if (back) back.addEventListener('click', () => {
    showMobilePane('mid');
  });
  // I4：快捷键帮助面板
  const hm = document.getElementById('helpModal');
  const helpClose = document.getElementById('btnHelpClose');
  if (helpClose) helpClose.addEventListener('click', () => { hm.hidden = true; });
  if (hm) hm.addEventListener('click', (e) => { if (e.target === hm) hm.hidden = true; });
}

document.addEventListener('DOMContentLoaded', init);
