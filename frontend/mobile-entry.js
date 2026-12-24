/* =========================================================================
 * 简记 · mobile-entry.js —— 设置「关于与更新」里的「手机上用」卡片（Round67；设计稿 design/round67-mobile-entry.html）
 *
 * 电脑上装好简记后，家人常卡在「手机怎么连」：要在手机上手输一串服务器地址。卡片给出：
 *   - 服务器地址二维码：里面是普通网页地址 <服务器地址>/mobile.html，相机、微信、浏览器扫都能开；
 *     手机打开后由那个小页面（mobile.html）引导打开安卓 App，并把地址自动填好；
 *   - 安卓安装包地址（公开发布页，与「关于与更新」同一个出处 UPD_RELEASES_URL）；
 *   - 服务器地址本体 + 复制，发到手机上也能用。
 * 用本机地址（localhost / 127.0.0.1）打开设置时手机连不上：改用服务器探测到的局域网地址
 * （GET /api/access/addresses，要登录）画码，并给下拉可切换；探测不到就如实提示。
 * 窄屏（≤768px，在手机浏览器里打开设置）不显示二维码：安卓直接给「打开简记 App」按钮。
 * 安卓深链 jianji://connect?server=<地址>，做法与现有「速记」深链相同，App 不加相机权限。
 * 挂钩：users.js 的 acSwitchTab 切到「关于与更新」时调 mobileEntryOnTabShown()。
 * 依赖：vendor/qrcode-generator.js（全局 qrcode）、shared.js（esc / UPD_RELEASES_URL）、
 *       insights.js（copyText）、access-hint.js（accessHintPublicHost）。
 * ========================================================================= */
'use strict';

const MOBILE_ENTRY_QR_MARGIN = 4; // 二维码四周留白，按 QR 规范留 4 个模块

let _mobileEntryPlan = null; // 最近一次渲染用的方案（地址、候选、说明）；下拉切换时沿用候选与说明
let _mobileEntryCopyTimer = null;

// 浏览器当前地址（服务器地址）。单独成函数便于测试换成别的地址
function _mobileEntryPageOrigin() { return location.origin; }

// 本机地址：手机连不上，要换成局域网地址
function mobileEntryIsLocal(origin) {
  try {
    const h = new URL(origin).hostname.toLowerCase();
    return h === 'localhost' || h.endsWith('.localhost') || h === '0.0.0.0' ||
      h === '[::1]' || h === '::1' || /^127(\.\d{1,3}){3}$/.test(h);
  } catch (e) { return false; }
}

function mobileEntryLooksLikeOrigin(url) {
  return typeof url === 'string' && /^https?:\/\/[^\s/]+$/.test(url);
}

// 卡片下方那句说明（纯函数）。本机地址的两种变体由 mobileEntryPlan 按探测结果选
function mobileEntryHintFor(origin, publicHost) {
  if (publicHost) {
    return origin.indexOf('https://') === 0
      ? '这是加密的公网地址：人在外面也能连，建议安卓 App 就用这个地址。'
      : '这是公网地址，人在外面也能连；不过它没有加密，建议先按「账号与安全 → 访问加密」开启加密。';
  }
  return 'iPhone 或不想装 App：用手机浏览器直接打开上面的地址就能用。';
}

const MOBILE_ENTRY_LOCAL_HINT = '你现在是用本机地址（localhost）打开的，手机扫了连不上。已换成这台电脑的局域网地址；连不上就在上面换一个。';
const MOBILE_ENTRY_LOCAL_NONE = '你现在是用本机地址（localhost）打开的，手机连不上；没能探测到这台机器的局域网地址。请在手机 App 里手动填「http://这台电脑的局域网IP:端口」。';
const MOBILE_ENTRY_LOCAL_CONTAINER = '你现在是用本机地址打开的。简记跑在容器里，探测到的可能是容器内部地址；手机连不上时，请改用这台电脑或 NAS 的局域网地址。';

// 决定卡片用哪个地址、给哪些候选、说什么（纯函数）。
// origin = 浏览器当前地址；data = /api/access/addresses 的响应，没取到传 null
function mobileEntryPlan(origin, publicHost, data) {
  if (!mobileEntryIsLocal(origin)) return { origin, candidates: [], hint: mobileEntryHintFor(origin, publicHost) };
  const candidates = data && Array.isArray(data.addresses) ? data.addresses.filter(mobileEntryLooksLikeOrigin) : [];
  if (!candidates.length) return { origin, candidates: [], hint: MOBILE_ENTRY_LOCAL_NONE };
  const container = data.serverPlatform === 'docker' || data.serverPlatform === 'fnos';
  return { origin: candidates[0], candidates, hint: container ? MOBILE_ENTRY_LOCAL_CONTAINER : MOBILE_ENTRY_LOCAL_HINT };
}

// 画成二维码的 SVG：白底 + 黑模块，同一行的连续模块合并成一条路径；四周留 MOBILE_ENTRY_QR_MARGIN 个模块
function mobileEntryQrSvg(url) {
  const qr = qrcode(0, 'M');
  qr.addData(url);
  qr.make();
  const n = qr.getModuleCount(), m = MOBILE_ENTRY_QR_MARGIN, size = n + m * 2;
  let d = '';
  for (let r = 0; r < n; r++) {
    for (let c = 0; c < n;) {
      if (!qr.isDark(r, c)) { c++; continue; }
      const start = c;
      while (c < n && qr.isDark(r, c)) c++;
      // 每段连续的黑格画成一个完整的方块行：四个顶点再闭合。少写最后那个 h 会画成三角形，
      // 看着像二维码、实际扫不出来（2026-12-24 用真解码器读屏幕截图才抓到；单元测试只数了模块个数）
      const w = c - start;
      d += 'M' + (start + m) + ' ' + (r + m) + 'h' + w + 'v1h-' + w + 'z';
    }
  }
  return '<svg class="qr-svg" viewBox="0 0 ' + size + ' ' + size + '" shape-rendering="crispEdges" focusable="false">' +
    '<rect width="' + size + '" height="' + size + '" fill="#fff"/><path d="' + d + '" fill="#111"/></svg>';
}

// 安卓深链：App 收到后把 server 当作要连的服务器地址（先确认再切，见 mobile/lib/features/auth/）
function mobileEntryDeepLink(origin) {
  return 'jianji://connect?server=' + encodeURIComponent(origin);
}

function mobileEntryRender(plan) {
  const card = document.getElementById('mobileEntryCard');
  if (!card) return;
  _mobileEntryPlan = plan;
  card.dataset.android = /Android/i.test(navigator.userAgent) ? '1' : '0';
  const url = plan.origin + '/mobile.html';
  const qr = document.getElementById('mobileEntryQr');
  qr.innerHTML = mobileEntryQrSvg(url);
  qr.setAttribute('aria-label', '二维码：' + url);
  document.getElementById('mobileEntryAddr').textContent = plan.origin;
  document.getElementById('mobileEntryHint').textContent = plan.hint;
  const dl = document.getElementById('mobileEntryDl');
  if (dl && !dl.getAttribute('href')) dl.href = UPD_RELEASES_URL;
  const sel = document.getElementById('mobileEntrySel');
  sel.innerHTML = plan.candidates.map((a) =>
    '<option value="' + esc(a) + '"' + (a === plan.origin ? ' selected' : '') + '>' + esc(a) + '</option>').join('');
  document.getElementById('mobileEntryPick').hidden = plan.candidates.length < 2;
}

async function mobileEntryOnTabShown() {
  const origin = _mobileEntryPageOrigin();
  if (!mobileEntryIsLocal(origin)) {
    mobileEntryRender(mobileEntryPlan(origin, accessHintPublicHost(), null));
    return;
  }
  let data = null;
  try { data = await apiFetch('/api/access/addresses'); } catch (e) { data = null; }
  mobileEntryRender(mobileEntryPlan(origin, accessHintPublicHost(), data));
}

// 复制后按钮原地变成「已复制」，1.6 秒后换回来（与界面其它地方的复制反馈同一节奏）
async function mobileEntryCopy() {
  if (!(await copyText(_mobileEntryPlan.origin))) {
    toast('复制失败，请选中地址手动复制。');
    return;
  }
  clearTimeout(_mobileEntryCopyTimer);
  document.getElementById('btnMobileEntryCopy').hidden = true;
  document.getElementById('mobileEntryCopied').hidden = false;
  _mobileEntryCopyTimer = setTimeout(() => {
    document.getElementById('btnMobileEntryCopy').hidden = false;
    document.getElementById('mobileEntryCopied').hidden = true;
  }, 1600);
}

(function initMobileEntry() {
  // 扫码落地页 mobile.html 也挂本文件，只为复用 mobileEntryDeepLink（深链格式只在一处定义）；那里没有卡片，不绑定
  if (!document.getElementById('mobileEntryCard')) return;
  document.getElementById('btnMobileEntryCopy').addEventListener('click', mobileEntryCopy);
  document.getElementById('btnMobileEntryOpen').addEventListener('click', () => {
    const origin = _mobileEntryPlan ? _mobileEntryPlan.origin : _mobileEntryPageOrigin(); // 卡片还没画过就点了：用当前地址
    window.location.href = mobileEntryDeepLink(origin);
  });
  document.getElementById('mobileEntrySel').addEventListener('change', (e) => {
    const pick = e.target.value;
    // 只换地址：候选列表和下方说明保持不变
    if (mobileEntryLooksLikeOrigin(pick)) mobileEntryRender(Object.assign({}, _mobileEntryPlan, { origin: pick }));
  });
})();
