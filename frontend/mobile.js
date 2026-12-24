/* 简记 · mobile.js —— 「手机上用」扫码落地页（mobile.html）的逻辑（Round67；设计稿 design/round67-mobile-entry.html 第三节）。
 * 服务器地址就是本页所在的地址（location.origin），不需要二维码另带参数。
 * 安卓：三个按钮——打开简记 App（安卓深链 jianji://connect，App 先确认再连）/ 还没装先下载 / 先用浏览器打开。
 *       没装 App 时这一跳不会离开页面：片刻后页面还在眼前，就提示先装 App（装了的话页面会转到后台）。
 * iPhone / 其它：没有原生 App，照旧用浏览器；iPhone 给「添加到主屏幕」的提示。
 * 深链格式取自 mobile-entry.js（mobileEntryDeepLink），发布页地址取自 shared.js（UPD_RELEASES_URL）。 */
'use strict';

(function () {
  var addr = location.origin;
  var ua = navigator.userAgent || '';
  var isAndroid = /Android/i.test(ua);
  var isIos = /iP(hone|od|ad)/.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1); // iPadOS 桌面 UA
  var open = document.getElementById('mOpen');
  var download = document.getElementById('mDownload');
  var browser = document.getElementById('mBrowser');
  var tip = document.getElementById('mTip');
  document.getElementById('mAddr').textContent = addr;
  download.href = UPD_RELEASES_URL;

  var openInBrowser = function () { window.location.href = '/'; };

  if (!isAndroid) {
    open.textContent = '用浏览器打开简记';
    open.addEventListener('click', openInBrowser);
    download.hidden = true;
    browser.hidden = true;
    tip.textContent = isIos
      ? '想像 App 一样从桌面点开：用 Safari 打开简记后，点底部「分享 → 添加到主屏幕」。'
      : '在电脑上直接用浏览器打开简记就行。';
    return;
  }

  browser.addEventListener('click', openInBrowser);
  // 点了「打开」之后页面只要离开过前台（App 被拉起），就不算失败
  var leftForeground = true; // 初值为 true：只有点按钮那一下之后才开始观察
  var markLeft = function () { leftForeground = true; };
  window.addEventListener('pagehide', markLeft);
  window.addEventListener('blur', markLeft);
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'hidden') markLeft();
  });
  open.addEventListener('click', function () {
    leftForeground = false;
    window.location.href = mobileEntryDeepLink(addr);
    setTimeout(function () {
      if (!leftForeground) tip.textContent = '没有打开简记？说明这台手机上还没装 App，先下载安装包。';
    }, 2500);
  });
})();
