/* 简记启动引导：主题预置。
 * 原为 index.html 内联脚本，2026-09-21 随 CSP script-src 'self' 外置。
 * 必须在 <head> 里**同步阻塞**加载（不能 defer/async）：暗色用户要在首帧渲染前
 * 就定好 data-theme，否则会白闪一下再变暗。 */
'use strict';
(function () {
  try {
    var t = localStorage.getItem('jianji.theme');
    if (t === 'dark' || t === 'light') document.documentElement.setAttribute('data-theme', t);
  } catch (e) { /* 无 localStorage 环境按系统偏好走 */ }
})();
