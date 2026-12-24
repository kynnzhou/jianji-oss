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
  if (String(newPass).length < 8) return { ok: false, msg: '新密码至少 8 位' };
  try {
    // 后端验证旧密码 + 生成新盐（双格式比对，兼容局域网 cyrb53 场景）
    await apiFetch('/api/auth/change-pass', {
      method: 'POST',
      body: { oldPass: String(oldPass || ''), newPass: String(newPass) },
    });
    return { ok: true };
  } catch (e) {
    const m = e.message || '';
    return { ok: false, msg: m.includes('原密码') ? '当前密码错误' : (m || '修改失败') };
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

// 重命名用户（自己可改；改他人仅管理员；重名校验：本地提示 + 后端 400 为准）
async function renameUser(id) {
  const user = usersCache.find(u => u.id === id);
  if (!user) return;
  if (currentUser && id !== currentUser.id && !isAdminUser(currentUser, usersCache)) {
    toast('仅管理员可修改其他用户');
    return;
  }
  const name = await uiPrompt({
    title: '修改登录名（仅管理员）',
    label: '新登录名（原「' + user.name + '」；用于登录）',
    value: user.name, confirmText: '修改',
  });
  if (name === null) return;
  const trimmed = name.trim();
  if (!trimmed) { toast('登录名不能为空'); return; }
  if (usersCache.some(u => u.id !== id && u.name === trimmed)) { toast('登录名已存在'); return; }
  const oldName = user.name;
  try {
    const data = await apiFetch('/api/users/' + encodeURIComponent(id), { method: 'PUT', body: { name: trimmed } });
    if (data.user) Object.assign(user, data.user);
    if (currentUser && currentUser.id === id) {
      currentUser.name = user.name; // 改的是自己 → 同步登录态
      renderUserRow();
    }
    renderUserRow();
    toast('已改名为 ' + user.name);
  } catch (e) {
    toast(e.message || '改名失败');
  }
}

/* Round41：显示名（昵称层）——所有用户可自由改自己的；admin 可改他人。
 * 空提交=清除（回退登录名）。登录名不动。 */
async function updateDisplayName(id) {
  const user = usersCache.find(u => u.id === id);
  if (!user) return;
  if (currentUser && id !== currentUser.id && !isAdminUser(currentUser, usersCache)) {
    toast('仅管理员可修改其他用户');
    return;
  }
  const dn = await uiPrompt({
    title: '修改显示名',
    label: '显示名（别人看到的名字；留空提交则回退登录名「' + user.name + '」）',
    value: (user.displayName || '').trim(), confirmText: '保存',
  });
  if (dn === null) return;
  const trimmed = dn.trim();
  if (trimmed.length > 40) { toast('显示名过长（≤40 字）'); return; }
  try {
    const data = await apiFetch('/api/users/' + encodeURIComponent(id), { method: 'PUT', body: { displayName: trimmed } });
    if (data.user) Object.assign(user, data.user);
    if (currentUser && currentUser.id === id) {
      Object.assign(currentUser, user); // 改的是自己 → 同步登录态（含 displayName）
      renderUserRow();
    }
    renderUserRow();
    toast(trimmed ? ('显示名已改为 ' + displayNameOf(user)) : '显示名已清除，回退登录名');
  } catch (e) {
    toast(e.message || '显示名修改失败');
  }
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

function renderUserRow() {
  const el = $('#currentUserName');
  if (el) el.textContent = currentUser ? displayNameOf(currentUser) : '—';
  const av = $('#userAvatar');
  if (av) av.textContent = currentUser ? displayNameOf(currentUser).charAt(0) || '·' : '·';
}

/* ------------------------- Round 24：设置中心导航 + 我的活跃会话 ------------------------- */
// 管理职能已迁 /admin.html；设置中心承载个人账号、AI、数据和开发者工具。
function acSwitchTab(name) {
  document.querySelectorAll('.ac-tab').forEach(b => b.classList.toggle('on', b.dataset.ac === name));
  const key = { security: 'acSecurity', ai: 'acAi', data: 'acData', dev: 'acDev', about: 'acAbout' }[name] || 'acSecurity';
  document.querySelectorAll('.ac-pane').forEach(p => { p.hidden = p.id !== key; });
  const active = document.querySelector('.ac-tab[data-ac="' + name + '"]');
  document.querySelectorAll('.ac-tab').forEach(b => b.setAttribute('aria-selected', b === active ? 'true' : 'false'));
  const content = $('.settings-content');
  if (content) content.scrollTop = 0;
  if (name === 'ai' && typeof renderAiPersonal === 'function') renderAiPersonal(); // Round45：个人 AI 服务卡（页签唯一驱动点，顶栏/聊天两条入口都过这里）
  if (name === 'ai' && typeof loadAiSchedules === 'function') loadAiSchedules(); // Round62：AI 定时任务卡（同源页签唯一驱动点）
  if (name === 'dev' && typeof loadMcpAdminTools === 'function') loadMcpAdminTools(); // Round65：管理员逐个开关 MCP 工具
  if (name === 'data' && typeof loadInstanceBackups === 'function') loadInstanceBackups(); // Round61：管理员整实例备份卡
  if (name === 'security' && typeof accessHintOnTabShown === 'function') accessHintOnTabShown(); // Round67：访问加密一节按最新判定重画（打开设置默认就停在这一页）
  if (name === 'about' && typeof mobileEntryOnTabShown === 'function') mobileEntryOnTabShown(); // Round67：「手机上用」卡片（地址二维码）
}

function openAccountCenter() {
  $('#userManageModal').hidden = false;
  acSwitchTab('security');
  $('#adminConsoleCard').hidden = !(currentUser && isAdminUser(currentUser, usersCache));
  // 用户名收归管理员（方案 A）：登录名按钮仅 admin 可见（admin 改自己也走这里）
  $('#btnSelfRename').hidden = !(currentUser && isAdminUser(currentUser, usersCache));
  // Round41：登录名行 + 显示名按钮（显示名按钮全员可见）
  const loginLine = $('#selfLoginName');
  if (loginLine) loginLine.textContent = '登录名：' + (currentUser ? currentUser.name : '—') + '（用于登录，不可自行修改）';
  const dBtn = $('#btnSelfDisplay');
  if (dBtn) dBtn.textContent = currentUser && (currentUser.displayName || '').trim() ? '改显示名' : '设置显示名';
  loadMySessions();
  loadTokens();      // 开发者 Tab（DOM 常驻，提前拉取无副作用）
  loadWebhook();
  loadAttachmentUsage();
}

function fmtWhen(ts) {
  if (!ts) return '—';
  const d = new Date(ts);
  return (new Date().toDateString() === d.toDateString())
    ? relativeTime(ts)
    : fmtDate(d).slice(5) + ' · ' + relativeTime(ts);
}

async function loadMySessions() {
  const box = $('#mySessionList');
  if (!box) return;
  box.textContent = '读取中…';
  try {
    const d = await apiFetch('/api/sessions');
    const items = d.items || [];
    box.innerHTML = '';
    $('#btnRevokeOthers').hidden = !items.some(s => !s.current);
    for (const s of items) {
      const row = document.createElement('div');
      row.className = 'sess-row';
      row.innerHTML =
        '<span class="sess-main">' + esc(s.ua || '未知设备') + (s.ip ? '<span class="sess-dim"> · ' + esc(s.ip) + '</span>' : '') + '</span>' +
        '<span class="sess-dim">' + esc(fmtWhen(s.lastUsedAt)) + '</span>' +
        (s.current ? '<span class="sess-cur">当前</span>'
                   : '<button class="ghost-btn sm" data-sid="' + esc(s.sid) + '">踢出</button>');
      box.appendChild(row);
    }
    if (!items.length) box.innerHTML = '<div class="sess-dim">无活动会话</div>';
  } catch (e) {
    box.textContent = '读取失败：' + (e.message || '');
  }
}

async function revokeSession(sid) {
  try {
    await apiFetch('/api/sessions/' + encodeURIComponent(sid), { method: 'DELETE' });
    toast('已踢出该设备');
    loadMySessions();
  } catch (e) { toast(e.message || '踢出失败'); }
}

async function revokeOtherSessions() {
  const ok = await uiConfirm({ title: '下线其他所有设备？', message: '当前设备保持登录，其余会话立即失效。', confirmText: '全部下线' });
  if (!ok) return;
  try {
    const d = await apiFetch('/api/sessions/revoke-others', { method: 'POST' });
    toast('已下线 ' + (d.revoked || 0) + ' 个会话');
    loadMySessions();
  } catch (e) { toast(e.message || '操作失败'); }
}

function showAuthScreen() {
  $('#authScreen').hidden = false;
  showAuthView(INVITE_TOKEN ? 'register' : 'login');  // M3：带邀请令牌直达注册
  // Round68：登录页一出来就先取注册方式（人点「创建新用户」时说明已经就位）
  if (typeof authRegistrationEnter === 'function') authRegistrationEnter('login');
}

// 切换登录 / 注册 / 忘记密码视图
function showAuthView(view) {
  $('#authLoginView').hidden = view !== 'login';
  $('#authRegisterView').hidden = view !== 'register';
  $('#authForgotView').hidden = view !== 'forgot';
  showAuthError('');
  // Round68：「申请已提交」页与登录时的审核状态条随视图切换收起；进注册视图时按注册方式重画
  if (typeof authRegistrationEnter === 'function') authRegistrationEnter(view);
}

function hideAuthScreen() {
  $('#authScreen').hidden = true;
}

function showAuthError(msg) {
  $('#authError').textContent = msg;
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
  authBusy = true;
  try {
    await performLogin(name, pass);
  } catch (e) {
    // Round68：这个账号在审核中 / 被拒时，后端用错误码说明——显示状态条而不是「用户名或密码错误」
    if (typeof showLoginFailure === 'function') showLoginFailure(e);
    else showAuthError(e.message || '登录失败');
  } finally {
    authBusy = false;
  }
}

async function handleAuthRegister() {
  // Round68：注册提交（验证码 / 申请说明 / 「申请已提交」）整体搬到 auth-registration.js——
  // 本文件早已超过单文件 300 行上限，只留这一句转交。
  await submitRegistration();
}

// 账户安全弹窗（当前用户：改密；密保找回体系 2026-09-20 移除）
function openSecurityModal() {
  if (!currentUser) return;
  $('#secUserName').textContent = displayNameOf(currentUser);
  $('#secOldPass').value = '';
  $('#secNewPass').value = '';
  $('#secNewPass2').value = '';
  $('#secError').textContent = '';
  $('#securityModal').hidden = false;
}

async function handleSecChangePass() {
  const oldPass = $('#secOldPass').value;
  const p1 = $('#secNewPass').value;
  const p2 = $('#secNewPass2').value;
  if (p1 !== p2) { $('#secError').textContent = '两次输入的新密码不一致'; return; }
  const r = await changePassword(oldPass, p1);
  if (!r.ok) { $('#secError').textContent = r.msg; return; }
  $('#secError').textContent = '';
  $('#secOldPass').value = '';
  $('#secNewPass').value = '';
  $('#secNewPass2').value = '';
  toast('密码已修改');
}

// M1 启动恢复会话：JS 看不到凭据（HttpOnly cookie），一律问 /api/me 定登录态；401 → 登录页
async function initAuthUI() {
  try {
    const me = await apiFetch('/api/me');
    const user = me.user;
    if (!user) throw new Error('会话无效');
    const [notesRes, usersRes] = await Promise.all([
      apiFetch('/api/notes').catch(() => null),
      apiFetch('/api/users').catch(() => null),
    ]);
    usersCache = (usersRes && usersRes.users) || [user];
    // notesRes 为 null = /api/notes 这次请求**失败**（区别于合法空库）。绝不能据此走
    // markAllDirty，否则欢迎笔记/默认笔记本会被 upsert 进已有数据（审计 #17）。
    // 抛错走统一兜底：回登录页让用户重试，失败可见。
    if (notesRes === null) throw new Error('笔记列表拉取失败，请重试');
    const serverHadData = !!(Array.isArray(notesRes.notebooks) && notesRes.notebooks.length);
    state = normalizeState(notesRes);
    const recovered = loginAs(user, serverHadData);
    if (!serverHadData && !recovered) {
      markAllDirty(); // 同 performLogin：首次落盘欢迎内容
      save();
    }
  } catch (e) {
    clearSession();
    currentUser = null;
    showAuthScreen();
    // 2026-09-30 审计 F2（红线⑩）：原来这里把刚 throw 出来的原因丢了，一次阵发性的
    // /api/notes 失败与「登录真的失效」长得一模一样，用户只会以为自己被登出。
    // 401 才是正常未登录；其余必须把原因显示在登录页同一个可见性域里。
    if (e && e.status === 401) showAuthError('');
    else showAuthError('载入失败：' + ((e && e.message) || '未知错误') + '。请重新登录重试，笔记不会因此丢失。');
  }
}

// 旧数据一键迁移（bootstrap）已于 2026-09-20 随服务端端点一并移除：
// 迁移历史使命早已完成；如需从旧 localStorage 重建环境，用 register + 逐篇粘贴。

function exportNote() { exportMarkdownNote(currentNote()); }
function exportMarkdownNote(note) {
  if (!note) return;
  const blob = new Blob([note.content], { type: 'text/markdown;charset=utf-8' });
  const filename = (note.title || '笔记').replace(/[\\/:*?"<>|]/g, '_') + '.md';
  downloadBlob(blob, filename);
  toast('已导出 ' + filename);
}

function updateStorageHint() {
  // 批3-⑤：原 JSON.stringify(整库) 只为算 KB 数——每次保存都整库序列化一遍（大库时明显浪费）；
  // 改为累加正文字符数（近似值，误差仅结构开销）。
  let chars = 0;
  for (const n of state.notes) chars += (n.content ? n.content.length : 0) + (n.title ? n.title.length : 0);
  $('#storageHint').textContent = '云端存储 · ' + (chars / 1024).toFixed(1) + ' KB';
}
