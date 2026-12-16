/* 简记收尾脚本：Service Worker 注册 + iOS 加屏引导（Round31 P2）。
 * SW 注册：原为 index.html 内联脚本，2026-09-21 随 CSP script-src 'self' 外置。
 * 仅 https/localhost 生效，局域网 http 注册被浏览器拒绝，catch 静默降级。 */
'use strict';
if ('serviceWorker' in navigator) {
  window.addEventListener('load', function () {
    navigator.serviceWorker.register('sw.js').catch(function () {});
  });
}

/* iOS 加屏引导（一次性）：仅 iOS/iPadOS Safari 网页内出现——加屏后 navigator.standalone
 * 为 true 不弹；点「知道了」/✕ 写 localStorage 永不再弹；桌面浏览器 UA 不匹配不弹。
 * 样式在 style.css Round31 P2 区； iPadOS 13+ 桌面 UA 用 Macintosh+多点触控识别。 */
(function () {
  'use strict';
  try {
    if (localStorage.getItem('jianji.pwaHintDismissed') === '1') return;
    var ua = navigator.userAgent || '';
    var isIos = /iP(hone|od|ad)/.test(ua) ||
      (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    if (!isIos || navigator.standalone === true) return;
    var el = document.createElement('div');
    el.className = 'pwa-hint';
    el.setAttribute('role', 'status');
    el.innerHTML = '<div class="app-ic" aria-hidden="true"></div>' +
      '<div class="tx"><b>把简记装到主屏幕</b>' +
      '<p>点 Safari 的 <em>「分享」</em>→ 选 <em>「添加到主屏幕」</em>，像 App 一样全屏使用，登录态长期保留。</p></div>' +
      '<button class="go" type="button">知道了</button>' +
      '<button class="x" type="button" aria-label="关闭">✕</button>';
    var dismiss = function () {
      try { localStorage.setItem('jianji.pwaHintDismissed', '1'); } catch (err) { /* 隐私模式 */ }
      el.remove();
    };
    el.querySelector('.go').addEventListener('click', dismiss);
    el.querySelector('.x').addEventListener('click', dismiss);
    document.body.appendChild(el);
  } catch (err) { /* 任何异常都不阻塞应用 */ }
})();
