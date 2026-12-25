'use strict';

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
  try {
    const data = await apiFetch('/api/users/' + encodeURIComponent(id), { method: 'PUT', body: { name: trimmed } });
    if (data.user) Object.assign(user, data.user);
    if (currentUser && currentUser.id === id) {
      currentUser.name = user.name; // 改的是自己 → 同步登录态
      renderAccountIdentity();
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
      renderAccountIdentity();
    }
    renderUserRow();
    toast(trimmed ? ('显示名已改为 ' + displayNameOf(user)) : '显示名已清除，回退登录名');
  } catch (e) {
    toast(e.message || '显示名修改失败');
  }
}

function renderAccountIdentity() {
  const admin = !!isAdminUser(currentUser, usersCache);
  $('#adminConsoleCard').hidden = !admin;
  $('#btnSelfRename').hidden = !admin;
  $('#selfLoginName').textContent = '登录名：' + (currentUser?.name || '—') + (admin ? '' : '（仅管理员可修改）');
  $('#btnSelfDisplay').textContent = currentUser?.displayName?.trim() ? '修改显示名' : '设置显示名';
}

function renderUserRow() {
  const el = $('#currentUserName');
  if (el) el.textContent = currentUser ? displayNameOf(currentUser) : '—';
  const av = $('#userAvatar');
  if (av) av.textContent = currentUser ? displayNameOf(currentUser).charAt(0) || '·' : '·';
}

function fmtWhen(ts) {
  if (!ts) return '—';
  const d = new Date(ts);
  return (new Date().toDateString() === d.toDateString())
    ? relativeTime(ts)
    : fmtDate(d).slice(5) + ' · ' + relativeTime(ts);
}

let sessionRequest = 0;
async function loadMySessions() {
  const seq = ++sessionRequest;
  const owner = currentUser;
  const paint = (items, status) => {
    if (seq !== sessionRequest || owner !== currentUser) return;
    $('#btnRevokeOthers').hidden = !items.some(s => !s.current);
    JianjiWorkspace.sessions({items, status, when: fmtWhen});
  };
  paint([], '读取中…');
  try { paint((await apiFetch('/api/sessions')).items || [], ''); }
  catch (e) { paint([], '读取失败：' + (e.message || '')); }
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

// 账户安全弹窗（当前用户：改密；密保找回体系 2026-09-20 移除）
function openSecurityModal() {
  if (!currentUser) return;
  $('#secUserName').textContent = displayNameOf(currentUser);
  $('#secOldPass').value = '';
  $('#secNewPass').value = '';
  $('#secNewPass2').value = '';
  clearPasswordFeedback();
  $('#securityModal').hidden = false;
}

function clearPasswordFeedback() {
  $('#secError').textContent = '';
  $('#secSuccess').textContent = '';
  $('#securityBox [aria-invalid]')?.removeAttribute('aria-invalid');
}

function showPasswordError(message, field) {
  $('#secError').textContent = message;
  if (field) {
    const input = document.getElementById(field);
    input.setAttribute('aria-invalid', 'true');
    input.focus();
  }
  $('#secError').scrollIntoView({block: 'nearest'});
}

async function handleSecChangePass() {
  clearPasswordFeedback();
  const oldPass = $('#secOldPass').value;
  const p1 = $('#secNewPass').value;
  const p2 = $('#secNewPass2').value;
  if (p1 !== p2) return showPasswordError('两次输入的新密码不一致', 'secNewPass2');
  const r = await changePassword(oldPass, p1);
  if (!r.ok) return showPasswordError(r.msg, r.field);
  $('#secOldPass').value = '';
  $('#secNewPass').value = '';
  $('#secNewPass2').value = '';
  if ($('#securityModal').hidden) toast('密码已修改');
  else $('#secSuccess').textContent = '密码已修改';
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

function updateStorageHint() {
  // 批3-⑤：原 JSON.stringify(整库) 只为算 KB 数——每次保存都整库序列化一遍（大库时明显浪费）；
  // 改为累加正文字符数（近似值，误差仅结构开销）。
  let chars = 0;
  for (const n of state.notes) chars += (n.content ? n.content.length : 0) + (n.title ? n.title.length : 0);
  $('#storageHint').textContent = '云端存储 · ' + (chars / 1024).toFixed(1) + ' KB';
}
