/* =========================================================================
 * 简记 · users.js
 * 多用户：角色判定、登录注册找回、用户管理、账户安全
 *
 * 2026-08-22 审计后由单文件 app.js（2488 行）按域拆分而来。
 * ⚠️ 这些文件是普通 <script>（非 ES module），共享同一个全局作用域，
 *    **加载顺序有依赖**，唯一权威顺序见 index.html 的 <script> 序列。
 *    前端 node 测试也从 index.html 解析该顺序，避免两处走偏。
 * ========================================================================= */
'use strict';

/* ------------------------- 用户操作（多用户） ------------------------- */
// M3：邀请链接令牌（?invite=xxx 一次性）——注册请求自动携带；公开注册关闭时的唯一自助通道
const INVITE_TOKEN = (new URLSearchParams(location.search).get("invite") || "").slice(0, 64);
// 角色判定：role='admin' 管理员 / 'user' 普通用户
// 兼容老数据：无 role 字段时，若全库还没有带 role 的管理员，则最早创建的账号视为管理员，其余视为普通用户
// users 省略时默认取 usersCache —— loginAs 历史上
// 只传了 1 个参数，遇到 role 缺失的老数据会在下面 users.filter 处抛 TypeError（登录流程直接崩）。
// 在函数内兜底而不是逐个改调用点，保证第 4 个调用点写错也不会出事。
function isAdminUser(u, users) {
  if (!u) return false;
  if (u.role === 'admin') return true;
  if (u.role === 'user') return false;
  if (!Array.isArray(users)) users = usersCache || [];
  const legacy = users.filter(x => !x.role).sort((a, b) => (a.createdAt || 0) - (b.createdAt || 0));
  const isFirstLegacy = legacy[0] && legacy[0].id === u.id;
  const hasNewAdmin = users.some(x => x.role === 'admin');
  return !hasNewAdmin && isFirstLegacy;
}

// 创建用户（服务器 API）：首个账号自动 admin；管理员建号时自动带 token
// 2026-08-22：口令改发**明文**，由后端算 PBKDF2（600k 轮）。
// 前端不再算哈希 —— 那个 cyrb53 降级分支（非加密、输出仅 53 位）随之彻底消失。
// 注：登录接口本来就发明文，前端哈希从不保护传输（哈希值本身即口令等价物）。
// 2026-09-20：密保找回体系移除，注册不再收集密保问题/答案。
// Round68：extra = 自助注册才要的验证码与申请说明（auth-registration.js 传入）；邀请链接、管理员建号不带。
async function createUser(name, pass, extra) {
  const body = { name: name, pass: pass };
  if (INVITE_TOKEN) body.inviteToken = INVITE_TOKEN;  // M3：受邀注册免管理员
  if (extra) Object.assign(body, extra);
  const data = await apiFetch('/api/auth/register', { method: 'POST', body: body });
  const user = data.user;
  if (!usersCache.some(u => u.id === user.id)) usersCache.push(user);
  return user;
}

// 已删除 verifyPassword() / verifySecurityAnswer()（2026-08-22 审计）：
// 两者都无调用点，且都用 user.salt 校验 —— 与实际的固定盐模型冲突。
// 密码校验一律由后端 verify_pass 负责（双格式重算）。
// 已删除 persistUser()（批3-⑤工程清理：零调用点孤儿函数，用户缓存由各 API 调用点直接维护）。

async function changePassword(oldPass, newPass) {
  if (!currentUser) return { ok: false, msg: '未登录' };
  if (String(newPass).length < 8) return { ok: false, msg: '新密码至少 8 位', field: 'secNewPass' };
  try {
    // 后端验证旧密码 + 生成新盐（双格式比对，兼容局域网 cyrb53 场景）
    await apiFetch('/api/auth/change-pass', {
      method: 'POST',
      body: { oldPass: String(oldPass || ''), newPass: String(newPass) },
    });
    return { ok: true };
  } catch (e) {
    const m = e.message || '';
    if (m.includes('原密码')) return { ok: false, msg: '当前密码错误', field: 'secOldPass' };
    return { ok: false, msg: m || '修改失败' };
  }
}

// 2026-09-20 移除 setSecurity() / resetPassword()（密保找回体系下线）：
// 忘密改走「管理员重置」或服务器本地 backend/reset_password.py。
// 批3-⑤：migrateLegacyData() 随旧 localStorage 迁移通道一并移除（零调用点）。

function loginAs(user, serverHadData) {
  if (currentUser && hasPendingChanges()) persistRecovery();
  currentUser = user;
  // 普通用户强制使用服务器默认 vault：丢弃自定义路径（防误写服务器其他目录），管理员保留
  setSession(user.id);
  hideAuthScreen();
  const recovered = loadUserData(serverHadData);
  if (!recovered) toast('欢迎回来，' + displayNameOf(user));
  // 登录完成后立即建立跨设备通道；过去只靠 15 秒看门狗补连，期间会误显示
  // “跨设备实时更新暂时中断”，让用户以为还需要额外配置。
  if (typeof liveStart === 'function') liveStart();
  if (typeof connUpdate === 'function') connUpdate();
  // 剪藏书签带进来的内容（?clip=…）：启动恢复会话与手动登录两条路都经过这里，
  // 此时服务器数据已就绪、页面已绑定——把内容带进快速捕获框等本人确认（clip-bridge.js）
  if (typeof clipApplyPending === 'function') clipApplyPending();
  // URL hash 定位（#note= / #nb= / #tag= / #view= / #all）：F5 刷新保留当前阅读位置
  if (typeof urlSyncApply === 'function') urlSyncApply();
  return recovered;
}

function _clearAuthenticatedMemory() {
  if (typeof cancelChatStream === 'function') cancelChatStream(true);
  if (typeof liveStop === 'function') liveStop();
  // 审计 F7：登出原先只删 SESSION_KEY，聊天历史与按标签的本机草稿（内含明文未发送内容）
  // 会长期留在同一浏览器的 localStorage 里。这里按用户键族清扫；有没送上服务器的草稿时
  // 保留草稿并说出来——宁可留一份本机明文，也不能把用户唯一一份未发送内容抹掉。
  const leaving = currentUser;
  // keepDrafts 不能只看当前标签：另一标签落盘的恢复草稿会被「本标签无改动」误清（审计 R4）
  const hadPending = hasPendingChanges() || anyRecoveryKeyFor(leaving);
  clearSession();
  if (leaving && purgeUserDataForLogout(leaving, hadPending) === false) {
    toast('本机仍保留未发送的草稿，下次登录会自动找回；其余个人数据已清除');
  }
  currentUser = null;
  beginSettingsVisit();
  JianjiWorkspace.closeOverlays();
  JianjiWorkspace.sessions({items:[], status:'', when:fmtWhen});
  resetSyncSession();
  emitSaveState('saved');
  state = defaultState();
  usersCache = [];
  // 跨账号视图态泄露（审计）：搜索命中/日历缓存/标签筛选若不清，登出后 renderAll
  // 仍把旧账号的内容渲染给下一个登录者。resetSearch 顺带 serverSearchSeq++ 使在途搜索作废。
  resetSearch();
  searchDegradeWarned = false;
  activeTag = null;
  showAllNotes = false;
  calDataCache = null; calDataAt = 0;
  calYear = 0; calMonth = 0; calSelected = '';
  tokensCache = [];
  mcpPlaintext = null;
  // MCP 配置框里可能嵌着刚创建的令牌明文：与上面两个明文盒子同理，登出连盒子一起抹掉
  if (typeof renderMcpConfig === 'function') renderMcpConfig();
  chatMessages = [];
  currentConvId = null;
  convLoadSeq++;  // 在途 loadConversation 的迟到响应不得再写会话态
  aiServerConfigured = null;
  const input = $('#chatInput');
  if (input) input.value = '';
  // 登出 DOM 残影（审计）：令牌明文/签名密钥明文只显一次，登出必须连盒子一起抹掉
  const tokBox = $('#newTokenBox');
  if (tokBox) { tokBox.innerHTML = ''; tokBox.hidden = true; }
  if (typeof clearMcpWriteLogUi === 'function') clearMcpWriteLogUi();
  if (typeof clearMcpAdminToolsUi === 'function') clearMcpAdminToolsUi();
  if (typeof resetConvModalUi === 'function') resetConvModalUi();
  if (typeof clearAiSchedulesUi === 'function') clearAiSchedulesUi();
  if (typeof clearInstanceBackupsUi === 'function') clearInstanceBackupsUi();
  const whBox = $('#webhookSecretBox');
  if (whBox) { whBox.innerHTML = ''; whBox.hidden = true; }
  clearDirty();
  if (typeof urlSyncClear === 'function') urlSyncClear();
  renderAll();
  renderChat();
  renderUserRow();
  showAuthScreen();
  if (typeof connUpdate === 'function') connUpdate();
}

let sessionExpiryHandled = false;
function handleSessionExpired() {
  if (sessionExpiryHandled) return;
  sessionExpiryHandled = true;
  _clearAuthenticatedMemory();
  toast('登录已过期，请重新登录');
  setTimeout(() => { sessionExpiryHandled = false; }, 1000);
}

async function logoutUser() {
  // 等待当前增量真正落盘；最多等 5 秒，之后仍保留恢复草稿。
  try { await Promise.race([save(), new Promise(resolve => setTimeout(resolve, 5000))]); } catch (e) { /* 草稿已保留 */ }
  try { await apiFetch('/api/auth/logout', { method: 'POST' }); } catch (e) { /* 会话尽力失效 */ }
  _clearAuthenticatedMemory();
}

// 登录后加载该用户的全部数据
function loadUserData(serverHadData) {
  if (typeof cancelChatStream === 'function') cancelChatStream(true);
  resetSyncSession();
  emitSaveState('saved');
  state = loadState();
  const recovered = restoreRecovery(serverHadData);
  currentNotebookId = state.notebooks[0].id;
  currentNoteId = null;
  chatConfig = loadChatConfig();
  chatMessages = loadChatHistory();
  renderAll();
  renderChat();
  setChatStatus();
  loadAiServerConfig(); // 阶段一：刷新 AI 服务端配置状态
  loadLastConversation(); // 阶段三：恢复最近的服务端会话
  const first = notesOf(currentNotebookId)[0];
  if (first) openNote(first.id);
  if (recovered) {
    toast('已恢复本机未同步的改动，正在重试保存');
    save();
  }
  return recovered;
}

/* ------------------------- 开放 API 令牌 / Webhook（阶段三，个人） ------------------------- */

let tokensCache = [];        // 效率批：令牌清单缓存（供 MCP 区下拉复用）
let mcpPlaintext = null;     // 最近一次创建的令牌明文 {id, name, token}——仅创建响应里有

/* ------------------------- Round 24：设置中心导航 + 我的活跃会话 ------------------------- */
// 管理职能已迁 /admin.html；设置中心承载个人账号、AI、数据和开发者工具。
function acSwitchTab(name) {
  JianjiWorkspace.settings(name);
  const content = $('.settings-content');
  if (content) content.scrollTop = 0;
  if (name === 'ai') loadAiSettingsTab();
  if (name === 'ai' && typeof loadAiSchedules === 'function') loadAiSchedules(); // Round62：AI 定时任务卡（同源页签唯一驱动点）
  if (name === 'dev' && typeof loadMcpAdminTools === 'function') loadMcpAdminTools(); // Round65：管理员逐个开关 MCP 工具
  if (name === 'data' && typeof loadInstanceBackups === 'function') loadInstanceBackups(); // Round61：管理员整实例备份卡
  if (name === 'security' && typeof accessHintOnTabShown === 'function') accessHintOnTabShown(); // Round67：访问加密一节按最新判定重画（打开设置默认就停在这一页）
  if (name === 'about' && typeof mobileEntryOnTabShown === 'function') mobileEntryOnTabShown(); // Round67：「手机上用」卡片（地址二维码）
}

function openAccountCenter(tab = 'security') {
  beginSettingsVisit();
  $('#userManageModal').hidden = false;
  acSwitchTab(tab);
  renderAccountIdentity();
  loadMySessions();
  loadTokens();      // 开发者 Tab（DOM 常驻，提前拉取无副作用）
  loadWebhook();
  loadAttachmentUsage();
}

function showAuthScreen() {
  $('#authScreen').hidden = false;
  showAuthView(INVITE_TOKEN ? 'register' : 'login');  // M3：带邀请令牌直达注册
  // Round68：登录页一出来就先取注册方式（人点「创建新用户」时说明已经就位）
  if (typeof authRegistrationEnter === 'function') authRegistrationEnter('login');
}

// 切换登录 / 注册 / 忘记密码视图
function showAuthView(view) {
  JianjiWorkspace.auth(view);
  // Round68：「申请已提交」页与登录时的审核状态条随视图切换收起；进注册视图时按注册方式重画
  if (typeof authRegistrationEnter === 'function') authRegistrationEnter(view);
}

function hideAuthScreen() {
  $('#authScreen').hidden = true;
}

function showAuthError(msg) {
  JianjiWorkspace.authError(msg);
}

// 登录协议：{name, pass} 明文（仅此接口）；后端从库取该用户 salt 用 SHA-256 重算比对。
// 成功后：token/user/users/notes 全部来自响应，初始化内存数据后进入登录态
async function performLogin(name, pass) {
  const data = await apiFetch('/api/auth/login', { method: 'POST', body: { name: name, pass: pass } });
  setSession(data.user.id);  // M1：响应不再含 token，会话凭据在 Set-Cookie 里
  usersCache = data.users || [];
  // Round41：欢迎语优先显示名（有则昵称、无则登录名）
  // 服务端是否已有数据：没有则 normalizeState 会回退到 defaultState()（欢迎笔记），
  // 增量保存不会自动上传这些「本地凭空生成」的内容，必须显式标脏一次，否则刷新就消失
  const serverHadData = !!(data.notes && Array.isArray(data.notes.notebooks) && data.notes.notebooks.length);
  state = normalizeState(data.notes);
  const recovered = loginAs(data.user, serverHadData);
  if (!serverHadData && !recovered) {
    markAllDirty();
    save();
  }
}

let authBusy = false; // 防双发：按钮 + Enter 双触发会并发两次登录/注册（审计 R4 #20）

async function handleAuthLogin() {
  if (authBusy) return;
  const name = $('#authName').value.trim();
  const pass = $('#authPass').value;
  if (!name || !pass) { showAuthError('请输入用户名和密码'); return; }
  setAuthBusy(true);
  try {
    await performLogin(name, pass);
  } catch (e) {
    // Round68：这个账号在审核中 / 被拒时，后端用错误码说明——显示状态条而不是「用户名或密码错误」
    if (typeof showLoginFailure === 'function') showLoginFailure(e);
    else showAuthError(e.message || '登录失败');
  } finally {
    setAuthBusy(false);
  }
}

async function handleAuthRegister() {
  // Round68：注册提交（验证码 / 申请说明 / 「申请已提交」）整体搬到 auth-registration.js——
  await submitRegistration();
}

function exportNote() { exportMarkdownNote(currentNote()); }
function exportMarkdownNote(note) {
  if (!note) return;
  const blob = new Blob([note.content], { type: 'text/markdown;charset=utf-8' });
  const filename = (note.title || '笔记').replace(/[\\/:*?"<>|]/g, '_') + '.md';
  downloadBlob(blob, filename);
  toast('已导出 ' + filename);
}
