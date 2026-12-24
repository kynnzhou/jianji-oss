/* =========================================================================
 * 简记 · access-hint.js —— 访问加密提醒（Round67；设计稿 design/round67-plain-http-hint.html）
 *
 * 有人把简记映射到公网、却还用 http 打开时，密码和笔记在途中可能被看到，而页面上原先没有任何提示。
 * 三处提示，全部可收起、不打断使用：
 *   1. 登录卡片上的提醒条：不拦登录；「怎么加密？」在卡片内展开两段说明；
 *   2. 登录后页面最上方的提示条：把工作区往下挤而不是盖住内容；「知道了」30 天内不再提醒，可撤销；
 *   3. 设置 → 账号与安全 →「访问加密」：始终如实显示当前连接的状态；点开的指引弹窗在 access-guide.js。
 *
 * 判定在服务端（GET /api/access/hint → state：https 已加密 / lan 未加密但不出内网 / plain 公网未加密），
 * 每次请求实时算——换成 https 地址访问，提示自动消失，不用改设置。局域网内、本机、https 访问一律
 * 什么都不显示，和改动前一致；接口失败或拿不准时也不提示（宁可漏报，不乱报）。
 * 「识别错了？不再提醒」按访问地址记在本机浏览器里，只收起提醒，设置页照常如实显示。
 * 挂钩：users.js 的 acSwitchTab 切到「账号与安全」时调 accessHintOnTabShown()。
 * ========================================================================= */
'use strict';

const HTTP_BANNER_UNTIL_KEY = 'jianji.httpBannerUntil'; // 时间戳（毫秒）：在此之前不显示顶部提示条
const HTTP_HINT_MUTED_KEY = 'jianji.httpHintMuted';     // JSON 对象 { 访问地址: 1 }：点过「识别错了」的地址
const HTTP_BANNER_DAYS = 30;
const HTTP_UNDO_MS = 8000; // 「已收起」停留多久等用户点「撤销」

/* 设置页「访问加密」一节的三态文案。tone 对应 .conn-indicator 的 data-state：synced 绿点、pending 琥珀、空 = 灰点 */
const ACCESS_STATE_COPY = {
  https: { tone: 'synced', title: '已加密', sub: (h) => '地址 ' + h + ' · 以 https 方式访问', btn: '查看加密方法' },
  lan: { tone: '', title: '局域网内访问', sub: (h) => '地址 ' + h + ' · 未加密，仅限家里或办公室网络内使用', btn: '了解怎么在外安全访问' },
  plain: { tone: 'pending', title: '未加密的公网连接', sub: (h) => '地址 ' + h + ' · 以 http 方式访问 · 建议开启加密', btn: '查看加密方法' },
};

/* ---------------- 纯判断（不碰 DOM 与存储，测试直接调） ---------------- */

// localStorage 里那份「不再提醒」名单 → 地址数组；坏数据 / 空值一律当作空名单
function accessHintMutedHosts(raw) {
  try {
    const map = JSON.parse(raw || '{}');
    return map && typeof map === 'object' && !Array.isArray(map) ? Object.keys(map).filter((k) => map[k] === 1) : [];
  } catch (e) { return []; }
}

function accessHintIsMuted(mutedHosts, host) {
  return typeof host === 'string' && host.length > 0 && mutedHosts.indexOf(host) !== -1;
}

// 「知道了」还在不在有效期内（raw 是存下来的时间戳；坏数据 / 过期都算没生效）
function httpBannerDismissed(raw, now) {
  const until = Number(raw);
  return Number.isFinite(until) && until > now;
}

// 该显示哪些提醒：登录条只在未登录时、顶部条只在登录后；两者都被「识别错了」压掉，
// 顶部条另受「30 天内不再提醒」约束。state 不是 plain 时一律不显示。
function accessHintVisible(state, muted, dismissed, loggedOut) {
  const plain = state === 'plain' && !muted;
  return { strip: plain && !!loggedOut, banner: plain && !loggedOut && !dismissed };
}

/* ---------------- 读状态与显示 ---------------- */
// 当前访问地址（主机名：端口）。「不再提醒」按它记；单独成函数便于测试换成别的地址
function _accessHost() { return location.host; }

let _accessState = null; // null = 还没拿到判定，或接口失败 / 返回了不认识的值——都不提示
let _accessPublicHost = false; // 访问地址像不像公网地址——「手机上用」卡片（mobile-entry.js）用来说明人在外面能不能连
let _httpUndoTimer = null;

function _lsGet(key) { try { return localStorage.getItem(key); } catch (e) { return null; } } // 隐私模式下读写会抛
function _lsSet(key, value) { try { localStorage.setItem(key, value); } catch (e) { /* 记不住：下次还会提醒 */ } }
function _lsRemove(key) { try { localStorage.removeItem(key); } catch (e) { /* 同上 */ } }

function _mutedHere() {
  return accessHintIsMuted(accessHintMutedHosts(_lsGet(HTTP_HINT_MUTED_KEY)), _accessHost());
}

// 已登录 = 有当前用户，且登录卡片没有盖在上面。登录卡片显示期间一律按未登录处理
function _loggedIn() {
  const auth = document.getElementById('authScreen');
  return typeof currentUser !== 'undefined' && !!currentUser && !!auth && auth.hidden;
}

function _httpBannerClear(banner) {
  clearTimeout(_httpUndoTimer);
  _httpUndoTimer = null;
  banner.hidden = true;
  banner.innerHTML = '';
  banner.dataset.mode = '';
}

function _httpBannerRenderMain(banner) {
  clearTimeout(_httpUndoTimer);
  _httpUndoTimer = null;
  banner.innerHTML =
    '<svg class="ic" aria-hidden="true"><use href="#i-alert"/></svg>' +
    '<span class="tx">连接未加密：你是通过公网地址、以 http 方式访问的，密码和笔记在传输途中可能被他人看到。</span>' +
    '<button type="button" class="ghost-btn link" data-act="guide" title="查看怎么给简记开启加密访问"><svg class="ic"><use href="#i-shield"/></svg>如何加密</button>' +
    '<button type="button" class="ghost-btn" data-act="ok" title="30 天内不再提醒；之后可在「设置 → 账号与安全 → 访问加密」里随时查看">知道了</button>';
  banner.dataset.mode = 'main';
  banner.hidden = false;
}

// 「知道了」：只是收起（30 天），不是关掉；先亮一会儿「撤销」，到点再收回
function _httpBannerDismiss(banner) {
  _lsSet(HTTP_BANNER_UNTIL_KEY, String(Date.now() + HTTP_BANNER_DAYS * 86400000));
  clearTimeout(_httpUndoTimer);
  banner.innerHTML =
    '<svg class="ic ok" aria-hidden="true"><use href="#i-check"/></svg>' +
    '<span class="tx undo">已收起，' + HTTP_BANNER_DAYS + ' 天内不再提醒。<button type="button" class="link-btn" data-act="undo">撤销</button></span>';
  banner.dataset.mode = 'undo';
  const undo = banner.querySelector('[data-act="undo"]');
  if (undo) undo.focus();
  _httpUndoTimer = setTimeout(() => { _httpUndoTimer = null; accessHintApply(); }, HTTP_UNDO_MS);
}

function accessHintRenderSection(muted) {
  const box = document.getElementById('secAccessState');
  if (!box) return;
  const copy = ACCESS_STATE_COPY[_accessState];
  box.dataset.state = copy ? copy.tone : '';
  document.getElementById('secStateTitle').textContent = copy ? copy.title : '未能判断当前连接';
  document.getElementById('secStateSub').textContent = copy
    ? copy.sub(_accessHost()) + (muted ? ' · 已设为不再提醒' : '')
    : '暂时拿不到判定结果，请关闭设置后重新打开';
  document.getElementById('btnAccessGuideTx').textContent = copy ? copy.btn : '查看加密方法';
}

// 把最新判定落到三处提示上（任何一处条件变了都调它，不各自维护一套显隐）
function accessHintApply() {
  const loggedIn = _loggedIn();
  const muted = _mutedHere();
  const dismissed = httpBannerDismissed(_lsGet(HTTP_BANNER_UNTIL_KEY), Date.now());
  const visible = accessHintVisible(_accessState, muted, dismissed, !loggedIn);
  const strip = document.getElementById('authHint');
  if (strip) {
    strip.hidden = !visible.strip;
    if (!visible.strip) accessHintSetMore(false);
  }
  const banner = document.getElementById('httpBanner');
  if (banner) {
    const keepUndo = !!_httpUndoTimer && loggedIn; // 「已收起」的撤销窗口期：保留那一屏，等定时器收尾
    if (!visible.banner && !keepUndo) _httpBannerClear(banner);
    else if (visible.banner && banner.dataset.mode !== 'main') _httpBannerRenderMain(banner);
  }
  // 提示条显示时页面改成纵向弹性布局，工作区让出这一行（见 style.css 的 body.http-banner-on）
  document.body.classList.toggle('http-banner-on', !!banner && !banner.hidden);
  accessHintRenderSection(muted);
}

async function accessHintRefresh() {
  try {
    const d = await apiFetch('/api/access/hint');
    _accessState = d && ACCESS_STATE_COPY[d.state] ? d.state : null;
    _accessPublicHost = _accessState !== null && d.publicHost === true;
  } catch (e) {
    _accessState = null; // 拿不到判定就不提醒
    _accessPublicHost = false;
  }
  accessHintApply();
  return _accessState;
}

function accessHintOnTabShown() { return accessHintRefresh(); }

function accessHintPublicHost() { return _accessPublicHost; }

function accessHintSetMore(open) {
  const more = document.getElementById('authMore');
  const link = document.getElementById('authMoreLink');
  if (!more || !link) return;
  more.hidden = !open;
  link.setAttribute('aria-expanded', String(!!open));
}

// 「识别错了？不再提醒」：按当前访问地址记下，收起提醒；设置页里的状态照常如实显示
function accessHintMuteHere() {
  const map = {};
  accessHintMutedHosts(_lsGet(HTTP_HINT_MUTED_KEY)).forEach((h) => { map[h] = 1; });
  map[_accessHost()] = 1;
  _lsSet(HTTP_HINT_MUTED_KEY, JSON.stringify(map));
  accessGuideClose();
  accessHintApply();
  toast('已不再提醒这个地址；「设置 → 账号与安全 → 访问加密」里仍能看到真实状态');
}

(function initAccessHint() {
  const more = document.getElementById('authMore');
  document.getElementById('authMoreLink').addEventListener('click', () => accessHintSetMore(more.hidden));

  const banner = document.getElementById('httpBanner');
  banner.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    if (btn.dataset.act === 'ok') _httpBannerDismiss(banner);
    else if (btn.dataset.act === 'undo') { _lsRemove(HTTP_BANNER_UNTIL_KEY); accessHintApply(); }
    else if (btn.dataset.act === 'guide') accessGuideOpen();
  });

  // 登录 / 退出登录只改登录卡片的 hidden：盯着它，顶部提示条跟着进出
  const auth = document.getElementById('authScreen');
  if (auth && typeof MutationObserver === 'function') {
    new MutationObserver(() => accessHintApply()).observe(auth, { attributes: true, attributeFilter: ['hidden'] });
  }

  // 登录卡片里展开的说明：Esc 收起（先于全站的 Esc 链，别让它再去关别的）
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && more && !more.hidden) {
      e.stopImmediatePropagation();
      accessHintSetMore(false);
      document.getElementById('authMoreLink').focus();
    }
  });

  accessHintRefresh();
})();
