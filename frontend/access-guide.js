/* =========================================================================
 * 简记 · access-guide.js —— 「加密访问」指引弹窗（Round67；设计稿 design/round67-plain-http-hint.html）
 *
 * 从顶部提醒条的「如何加密」或「设置 → 账号与安全 → 访问加密」打开。管理员看到三条路线
 * （回家访问 / 域名 + 反向代理 / 换 https 隧道），其中路线 2 按这台简记的安装方式补一句；
 * 普通成员看到「该找谁 + 一句可以直接复制发给管理员的话」。
 * 安装方式与管理员名字来自 GET /api/access/guide（要登录），所以打开弹窗时才取，取不到就退回通用说法。
 * 「识别错了？不再提醒」在 access-hint.js（accessHintMuteHere）。
 * 挂钩：events.js 的 Esc 链在弹窗打开时调 accessGuideClose()。
 * ========================================================================= */
'use strict';

/* ---------------- 文案（纯函数，测试直接调；state 同 access-hint.js 的三态） ---------------- */

// 开头那段话：按角色、连接状态分开说（addr 是转义前的访问源，如 http://kynn.top:8000）
function accessGuideIntro(state, addr, isAdmin) {
  const a = esc(addr);
  if (isAdmin) {
    if (state === 'plain') return '你现在是通过 <code>' + a + '</code> 访问的。地址在公网上，但连接没有加密。选一种适合你的方式：';
    if (state === 'lan') return '你现在是通过 <code>' + a + '</code> 在本机或局域网里访问的，没有加密，但数据不出你家（或办公室）的路由器，日常这样用是可以的。想出门在外也能安全地打开简记，选一种适合你的方式：';
    if (state === 'https') return '你现在是加密访问的，不需要再设置。下面几种做法留作备查：';
    return '暂时没能判断当前连接是否加密。下面是给简记开启加密访问的几种做法：';
  }
  if (state === 'plain') return '你现在是通过未加密的公网连接访问简记的。加密需要管理员在服务器上配置，你自己这边做不了。';
  if (state === 'lan') return '你现在是在本机或局域网里访问简记的，没有加密，但数据不出你家（或办公室）的路由器，日常这样用是可以的。想出门在外也能安全地访问，需要管理员在服务器上设置。';
  return '你现在是加密访问的，不需要再做什么。';
}

// 成员版里那句可以直接发给管理员的话
function accessGuideQuote(state) {
  return state === 'lan'
    ? '简记目前只能在局域网里用，麻烦按「账号与安全 → 访问加密」里的方法开启 https，出门在外也能安全访问。'
    : '简记现在是 http 公网访问，麻烦按「账号与安全 → 访问加密」里的方法开启 https。';
}

// 路线 2 里「按你的安装方式补充」那句。安装方式与「关于与更新」同一个判定（后端 deploy_kind）。
// Windows / Linux 版直接跑在系统上，同机反代看到的是 127.0.0.1；Docker 与飞牛（含商店版）里简记在容器内，
// 看到的是容器网络里的代理地址——填 127.0.0.1 不会生效。
function accessDeployNote(serverPlatform) {
  switch (serverPlatform) {
    case 'windows': return 'Windows 版：反向代理和简记装在同一台电脑上时，<code>trusted_proxy</code> 就填 <code>127.0.0.1</code>。';
    case 'linux': return '直接运行在 Linux 上：反向代理和简记在同一台机器上时，<code>trusted_proxy</code> 就填 <code>127.0.0.1</code>。';
    case 'fnos': return '飞牛：在飞牛的「应用中心」装一个反向代理应用（Lucky、Nginx Proxy Manager 都行）。简记跑在容器里，<code>trusted_proxy</code> 要填简记看到的代理地址，不是 <code>127.0.0.1</code>。';
    case 'docker': return 'Docker 部署：反向代理和简记放在同一个网络里，<code>trusted_proxy</code> 填简记看到的代理地址，不是 <code>127.0.0.1</code>。';
    default: return '在运行简记的那台机器上装好反向代理即可。';
  }
}

/* ---------------- 弹窗 ---------------- */
let _accessGuideSeq = 0; // 每次打开一个序号：慢回来的旧响应不覆盖新打开的弹窗
let _accessGuideReturn = null; // 关闭弹窗时焦点回到哪里

// state：弹窗打开时刚拿到的判定（没有就用页面上那份）；data：/api/access/guide 的响应，没取到传 null
function accessGuideRender(state, data) {
  const box = document.querySelector('#accessGuideModal .modal');
  if (!box) return;
  const isAdmin = isAdminUser(currentUser, usersCache);
  const plain = state === 'plain';
  document.getElementById('accessGuideAdmin').hidden = !isAdmin;
  document.getElementById('accessGuideMember').hidden = isAdmin;
  box.setAttribute('aria-labelledby', isAdmin ? 'accessGuideTitle' : 'accessGuideTitleMember');
  if (isAdmin) {
    document.getElementById('accessGuideIntro').innerHTML = accessGuideIntro(state, location.origin, true);
    document.getElementById('accessGuideDeploy').innerHTML = accessDeployNote(data ? data.serverPlatform : '');
    document.getElementById('accessGuideWrong').hidden = !plain;
    return;
  }
  document.getElementById('accessGuideMemberIntro').textContent = accessGuideIntro(state, location.origin, false);
  const ask = document.getElementById('accessGuideMemberAsk');
  ask.hidden = !(plain || state === 'lan'); // 已加密 / 判断不出来：没什么要找管理员的
  if (ask.hidden) return;
  const names = (data && Array.isArray(data.admins) ? data.admins : [])
    .filter((n) => typeof n === 'string' && n).slice(0, 5);
  document.getElementById('accessGuideAdmins').textContent = names.length ? names.join('、') : '管理员';
  document.getElementById('accessGuideQuote').textContent = accessGuideQuote(state);
  document.getElementById('accessGuideWrongMember').hidden = !plain;
}

async function accessGuideOpen() {
  const modal = document.getElementById('accessGuideModal');
  if (!modal) return;
  _accessGuideReturn = document.activeElement;
  accessGuideRender(_accessState, null); // 先按已知状态出一版，不让弹窗空着
  modal.hidden = false;
  document.getElementById('btnAccessGuideClose').focus();
  const seq = ++_accessGuideSeq;
  let data = null;
  try { data = await apiFetch('/api/access/guide'); } catch (e) { data = null; }
  if (seq === _accessGuideSeq && !modal.hidden) accessGuideRender(data ? data.state : _accessState, data);
}

// 关了返回 true；本来就没开返回 false（Esc 链据此决定要不要继续往下关别的弹窗）
function accessGuideClose() {
  const modal = document.getElementById('accessGuideModal');
  if (!modal || modal.hidden) return false;
  modal.hidden = true;
  if (_accessGuideReturn && document.contains(_accessGuideReturn)) _accessGuideReturn.focus();
  return true;
}

async function _copyThenToast(text, okMsg) {
  toast(await copyText(text) ? okMsg : '复制失败，请选中内容手动复制。');
}

(function initAccessGuide() {
  const modal = document.getElementById('accessGuideModal');
  document.getElementById('btnAccessGuide').addEventListener('click', accessGuideOpen);
  document.getElementById('btnAccessGuideClose').addEventListener('click', accessGuideClose);
  modal.addEventListener('click', (e) => { if (e.target === modal) accessGuideClose(); });
  modal.querySelectorAll('[data-access-mute]').forEach((b) => b.addEventListener('click', accessHintMuteHere));
  document.getElementById('btnAccessCopyAddr').addEventListener('click', () => _copyThenToast(location.origin, '当前地址已复制'));
  document.getElementById('btnAccessCopyQuote').addEventListener('click', () => _copyThenToast(
    document.getElementById('accessGuideQuote').textContent, '这句话已复制，发给管理员就行'));
})();
