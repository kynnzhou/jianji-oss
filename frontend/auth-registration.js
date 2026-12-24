/* =========================================================================
 * 简记 · auth-registration.js
 * 登录卡片上的注册方式（Round68，design/round68-auth-register.html）。
 *
 * 管理员可以把服务器设成三档：仅邀请（默认）/ 需管理员审核 / 自由注册。本文件管登录卡片上
 * 随之变化的部分：进注册页就有的那一句说明、图片验证码、申请说明、提交后的「申请已提交」页，
 * 以及用审核中的账号登录时的状态条。谁能注册由后端判定（/api/auth/register）。
 *
 * 接线：users.js 的 showAuthScreen / showAuthView / handleAuthLogin / handleAuthRegister 只留一句转交；
 * 元素在 index.html 的登录卡片里；点击与按键绑定在 events.js。
 * ⚠️ 普通 <script>（非 ES module），必须排在 users.js 之后——用到它的 INVITE_TOKEN / authBusy。
 * ========================================================================= */
'use strict';

/* 这台服务器现在的注册方式：{ mode: 'invite' | 'approve' | 'open', hasUsers, captcha }。
   没取到（老版本后端 / 网络抖动）= null：一切按老行为走，提交时听后端的。 */
let regPolicy = null;
let regPolicyReq = null;   // 进行中的那一次读取（进登录页与进注册视图各会触发一次，只发一个请求）
let regCapId = '';         // 当前这张验证码的编号，提交时带回、后端核销
let regCapSeq = 0;         // 换图序号：连点几下时，慢回来的旧图不许盖掉新图

// 自助注册要不要验证码 / 申请说明。带邀请链接进来的人两样都不要（与后端同口径）。
function regNeedsCaptcha() { return !INVITE_TOKEN && !!(regPolicy && regPolicy.captcha); }
function regNeedsNote() { return !INVITE_TOKEN && !!(regPolicy && regPolicy.mode === 'approve'); }

// 进某个登录卡片视图时（由 users.js 的 showAuthView / showAuthScreen 调用）
function authRegistrationEnter(view) {
  $('#authPendingView').hidden = true;
  hideAuthNote();
  if (view === 'register') { paintRegView(); loadRegPolicy(); }
  else loadRegPolicy();   // 登录页一出来就先取，人点「创建新用户」时说明已经就位
}

function loadRegPolicy() {
  if (regPolicyReq) return regPolicyReq;
  regPolicyReq = apiFetch('/api/auth/policy')
    .then((d) => { regPolicy = (d && d.mode) ? d : null; })
    .catch(() => { regPolicy = null; })   // 取不到：按老行为走，不留「加载失败」的提示挡人
    .then(() => {
      regPolicyReq = null;
      const hadCaptcha = regNeedsCaptcha();
      paintRegView();
      if (regNeedsCaptcha() && (!hadCaptcha || !regCapId)) refreshCaptcha();
    });
  return regPolicyReq;
}

// 按注册方式重画注册视图：顶部说明、验证码、申请说明、按钮文案
function paintRegView() {
  const note = $('#regModeNote');
  let kind = '';
  if (regPolicy && !INVITE_TOKEN) {
    // 空库不显示「只接受邀请」——第一位注册的人就是要建的管理员
    if (regPolicy.mode === 'invite' && regPolicy.hasUsers) kind = 'invite';
    else if (regPolicy.mode === 'approve') kind = 'approve';
  }
  note.hidden = !kind;
  note.classList.toggle('warn', kind === 'invite');
  note.querySelector('use').setAttribute('href', kind === 'invite' ? '#i-alert' : '#i-clock');
  $('#regModeText').innerHTML = !kind ? ''
    : kind === 'invite' ? '这台服务器只接受邀请注册：请找管理员要邀请链接，打开链接后再设置用户名和密码。'
    : '提交后需要<b>管理员审核</b>，通过后才能登录。';

  const needCap = regNeedsCaptcha();
  $('#regCaptcha').hidden = !needCap;
  $('#capTip').hidden = !needCap;
  if (!needCap) $('#regCap').value = '';   // 收起验证码时，之前输的字符不再带到提交里
  $('#regNote').hidden = !regNeedsNote();
  $('#btnAuthRegister').textContent = regNeedsNote() ? '提交申请' : '创建并进入';
}

// 取一张验证码。图本身是「换一张」的按钮，所以取不到时按钮位置直接显示「点此重试」
async function refreshCaptcha() {
  const seq = ++regCapSeq;
  const btn = $('#capImg');
  btn.classList.remove('failed');
  btn.classList.add('loading');
  btn.title = '正在换一张…';
  btn.setAttribute('aria-label', '正在换一张验证码');
  $('#capTipHow').textContent = '看不清？点图片换一张';
  try {
    const d = await apiFetch('/api/auth/captcha');
    if (seq !== regCapSeq) return;
    regCapId = d.id || '';
    $('#capPic').src = 'data:image/png;base64,' + d.png;
    $('#capPic').hidden = false;
    $('#capFail').hidden = true;
    btn.classList.remove('loading');
    btn.title = '看不清？点一下换一张';
    btn.setAttribute('aria-label', '验证码图片，看不清就点一下换一张');
    $('#regCap').value = '';   // 换了图，之前的输入不再对应
  } catch (e) {
    if (seq !== regCapSeq) return;
    regCapId = '';
    $('#capPic').hidden = true;
    $('#capFail').hidden = false;
    btn.classList.remove('loading');
    btn.classList.add('failed');
    btn.title = '重新取验证码';
    btn.setAttribute('aria-label', '验证码加载失败，点此重试');
    $('#capTipHow').textContent = '取不到验证码：点图片重试';
    // 后端给了原因（多半是「操作太频繁」）就照说；网络层失败的引擎原文不给人看
    if (e && e.status) showAuthError(e.message);
  }
}

// 注册提交（由 users.js 的 handleAuthRegister 转交）
async function submitRegistration() {
  if (authBusy) return;
  const name = $('#regName').value.trim();
  const pass = $('#regPass').value;
  const pass2 = $('#regPass2').value;
  if (!name) { showAuthError('请输入用户名'); return; }
  if (pass.length < 8) { showAuthError('密码至少 8 位'); return; }
  if (pass !== pass2) { showAuthError('两次输入的密码不一致'); return; }
  if (getUsers().some(u => u.name === name)) { showAuthError('用户名已存在'); return; }
  const needCap = regNeedsCaptcha();
  const capAns = $('#regCap').value.trim();
  // 手里没有可用的图（没加载出来 / 上次答错后新图还没到）：发出去必被拒，让先点图片
  if (needCap && !regCapId) { showAuthError('验证码还没加载出来：请点一下图片重试'); return; }
  if (needCap && !capAns) { showAuthError('请输入验证码'); $('#regCap').focus(); return; }
  authBusy = true;
  try {
    const extra = needCap ? { captchaId: regCapId, captchaAnswer: capAns } : null;   // 邀请链接 / 空库第一位不带
    if (extra && regNeedsNote()) extra.note = $('#regNote').value.trim();            // 申请说明只有「需审核」那档才有
    await createUser(name, pass, extra);
    // 建号成功（自由注册 / 邀请链接 / 空库第一位）后自动登录；「需审核」不会走到这里——后端回的是 403
    await performLogin(name, pass);
  } catch (e) {
    showRegFailure(e);
  } finally {
    authBusy = false;
  }
}

// 注册被拒：后端带错误码的按码走，没带的（老版本后端 / 校验失败）维持「创建失败：…」
function showRegFailure(e) {
  const code = (e && e.code) || '';
  if (code === 'registration_pending') { showPendingView(); return; }
  if (code === 'invite_only') { regPolicy = { mode: 'invite', hasUsers: true, captcha: false }; paintRegView(); }
  if (code === 'captcha_required' || code === 'captcha_invalid' || code === 'rate_limited') {
    // 进页面时没拿到注册方式、或手里是「仅邀请」的旧口径，而后端要验证码：当场把验证码亮出来，不用人刷新页面。
    // 服务端现在要验证码 = 已经不是「仅邀请」那一档：原来登记的是「需审核」就按需审核重画，其余按自由注册
    //（与安卓 registration_policy.dart 同一条规则）。
    if (!regNeedsCaptcha() && code !== 'rate_limited') {
      regPolicy = { mode: (regPolicy && regPolicy.mode === 'approve') ? 'approve' : 'open', hasUsers: true, captcha: true };
      paintRegView();
    }
    // 那张图答没答对都已作废：换一张、输入框清空，其余已填的内容不丢。
    // 「操作太频繁」时图还有效（后端在核销之前就拦了），不换。
    if (code !== 'rate_limited' && regNeedsCaptcha()) refreshCaptcha();
  }
  showAuthError(code ? e.message : ('创建失败：' + e.message));
}

function showPendingView() {
  $('#regPass').value = '';
  $('#regPass2').value = '';
  $('#regCap').value = '';
  $('#authName').value = $('#regName').value.trim();   // 之后「返回登录」时用户名已经填好
  $('#authRegisterView').hidden = true;
  $('#authPendingView').hidden = false;
  showAuthError('');
}

// 登录失败（由 users.js 的 handleAuthLogin 转交）：账号在审核中 / 被拒时显示状态条
function showLoginFailure(e) {
  const code = (e && e.code) || '';
  if (code !== 'registration_pending' && code !== 'registration_rejected') {
    hideAuthNote();
    showAuthError(e.message || '登录失败');
    return;
  }
  showAuthError('');
  const note = $('#authNote');
  note.classList.toggle('bad', code === 'registration_rejected');
  $('#authNoteUse').setAttribute('href', code === 'registration_rejected' ? '#i-alert' : '#i-clock');
  // 文案来自后端 detail；其中可能带着管理员填的拒绝原因，先转义再放进页面
  $('#authNoteText').innerHTML = esc(e.message).replace('管理员审核', '<b>管理员审核</b>');
  note.hidden = false;
}

function hideAuthNote() {
  $('#authNote').hidden = true;
}
