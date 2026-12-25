/* =========================================================================
 * 简记 · admin-registration.js —— 管理控制台「注册」栏（Round68，design/round68-admin-register.html）
 * 上半「谁可以注册」：三选一，点了立即生效；只有切到「自由注册」先确认。
 * 下半「待审核」：通过 = 按申请时设的密码建号；拒绝 = 可以写一句原因，申请人登录时看得到。
 * 导航上的数字 = 还没处理的申请数，页面开着时每分钟自动刷新一次。
 *
 * 接线：admin.js 的 switchView / boot 各一句转交（typeof 守卫）；模板在 web/admin/Registration.vue；样式在 admin.css。
 * 用到 admin.js 的 afetch / toast / promptDlg / confirmDlg / fmtAuditTime / loadUsers——都是调用时才取，
 * 所以排在 admin.js 之后加载即可。
 * ========================================================================= */
'use strict';

const REG_MODE_LABEL = { invite: '仅邀请', approve: '需管理员审核', open: '自由注册' };
// 每一档选中后的说明（与设计稿逐字一致）
const REG_MODE_NOTE = {
  invite: { warn: false, text: '新成员凭你在「邀请」里生成的链接加入；也可以在「用户」里直接建号。' },
  approve: { warn: false, text: '申请人会进入下面的「待审核」，通过后对方才能登录。申请 7 天没人处理自动过期。' },
  open: { warn: true, text: '任何能打开这台服务器的人都可以自己创建账号，不需要你审核。只在可信的网络里使用时建议这样做。' },
};
const REG_POLL_MS = 60000;

let regTimer, regSerial = 0, regError = '';
let regMode = '';        // 当前的注册方式（以后端为准）
let regRequests = [];    // 待审核的申请
let regBusy = false;     // 一次只做一件事：切换方式 / 通过 / 拒绝进行中，其余点击不响应

// 进入「注册」栏时（admin.js 的 switchView 调用）：现读一次，别拿一分钟前的旧数
function regViewEnter(v) {
  if (v === 'register') regRefresh();
}

// 启动（admin.js 的 boot 在确认是管理员之后调用）
function regBoot() {
  regPaint();
  regRefresh();
  regTimer = setInterval(() => { if (!document.hidden && !regBusy) regRefresh(true); }, REG_POLL_MS);
}

// 与 Vue 面板共用会话生命周期；门页出现后不再后台读申请或保留申请内容。
function regDispose() {
  clearInterval(regTimer);
  regRequests = [];
  regMode = '';
  regSerial++;
  $('#navRegBadge').hidden = true;
}

// 读取注册方式与待审核列表。silent = 每分钟的自动刷新：失败不打扰（保留上一次的画面）；
// 手动刷新与进入本栏时失败要出声
async function regRefresh(silent) {
  if (!adminUI || regBusy && !silent) return;
  const serial = ++regSerial;
  try {
    const [p, q] = await Promise.all([afetch('/api/registration/policy'), afetch('/api/registration/requests')]);
    if (!adminUI || serial !== regSerial) return;
    regError = '';
    regMode = REG_MODE_NOTE[p.mode] ? p.mode : 'invite';
    regRequests = q.items || [];
    regPaint();
  } catch (e) {
    if (!adminUI || silent || serial !== regSerial) return;
    toast(e.message || '注册设置加载失败');
    regError = '待审核列表没读到：' + (e.message || '未知错误') + '（点右上角「刷新」重试）';
    regPaint();
  }
}
function regPaint() {
  if (!adminUI) return;
  adminUI.registration({mode: regMode, items: regRequests, busy: regBusy, error: regError,
    note: REG_MODE_NOTE[regMode] || {text: '', warn: false}, when: fmtAuditTime,
    act: regAct, refresh: regRefresh, choose: regChoose});
  const nav = $('#navRegBadge');
  nav.textContent = String(regRequests.length);
  nav.hidden = !regRequests.length;
}

async function regAct(req, act) {
  if (regBusy) return;
  if (act === 'approve') {
    // 不弹确认：点一下就建号；建错了可以去「用户」里停用或删除
    if (!await regDecide(req.id, 'approve')) return;
    toast('已通过「' + req.name + '」的申请，对方现在可以登录了');
    await Promise.all([regRefresh(), loadUsers().catch(() => {})]);
  } else if (act === 'reject') {
    const reason = await regRejectDlg(req.name);
    if (reason === null) return;   // 取消 / Esc / 点遮罩：什么都不做
    if (!await regDecide(req.id, 'reject', reason ? { reason } : undefined)) return;
    toast('已拒绝「' + req.name + '」的申请');
    await regRefresh();
  }
}

// 通过 / 拒绝一发。失败时按最新状态重画——这份申请可能已被别的管理员处理，或同名账号已存在
async function regDecide(id, act, body) {
  regBusy = true;
  regSerial++; regPaint();
  try {
    await afetch('/api/registration/requests/' + encodeURIComponent(id) + '/' + act, body ? { method: 'POST', body } : { method: 'POST' });
    // 先移除已处理的申请，刷新返回前也不能再次提交。
    regRequests = regRequests.filter(req => req.id !== id);
    return true;
  } catch (e) {
    toast(e.message || (act === 'approve' ? '通过失败' : '拒绝失败'));
    await regRefresh(true);
    return false;
  } finally {
    regBusy = false; regPaint();
  }
}

// 拒绝并写原因（申请人登录时看得到）。返回 '' = 留空；null = 取消
async function regRejectDlg(name) {
  const reason = await promptDlg({ title: '拒绝「' + name + '」的申请',
    info: '对方再用这个账号登录时，会看到「申请未通过审核」和下面这句话。可以留空。',
    label: '拒绝原因（申请人看得到）', confirmText: '拒绝', danger: true, multiline: true });
  return reason === null ? null : reason.trim();
}

async function regChoose(mode) {
  if (regBusy || mode === regMode || !REG_MODE_NOTE[mode]) return;
  // 只有「自由注册」先确认——另外两档是收紧或可控的方向，点了直接生效
  if (mode === 'open' && !await confirmDlg({
    title: '改为自由注册？',
    message: '任何能打开这台服务器的人都可以自己创建账号，不需要你审核。只在可信的网络（比如家里）里使用时，建议这样做。',
    confirmText: '改为自由注册', danger: false,
  })) return;
  const prev = regMode;
  regBusy = true; regSerial++;
  regMode = mode;
  regPaint();   // 先按点的画：正常几十毫秒就生效
  try {
    await afetch('/api/registration/policy', { method: 'PUT', body: { mode } });
    toast('注册方式已改为「' + REG_MODE_LABEL[mode] + '」');
  } catch (e) {
    regMode = prev;
    regPaint();   // 没改成：退回原来的那一档
    toast(e.message || '注册方式没能修改');
  } finally {
    regBusy = false; regPaint();
  }
}
