/* 公开只读分享页逻辑（share.html 配套）。
 * 原为 share.html 内联脚本，2026-09-21 外置以配合 CSP script-src 'self'。
 * API 地址：M1b 单服务合并后永远同源 /api。
 * R7 审计 D3-002：esc/safeUrl/时间格式化/markdown 渲染已收编 shared.js（三页单源），
 * 本页以 renderMarkdown(src, {readonly:true}) 走公开只读模式（任务框禁用/无复制头/无链接卡片）。 */
'use strict';
var API = '/api';

function showErr(msg) {
  document.getElementById('card').innerHTML = '<div class="err">' + esc(msg) + '</div>';
}

(function () {
  var m = location.search.match(/[?&]t=([A-Za-z0-9_-]+)/);
  if (!m) { showErr('链接无效：缺少访问令牌'); return; }
  var token = m[1];

  function render(d) {
    var time = fmtDateTime(d.updatedAt);
    document.title = (d.title || '分享笔记') + ' · 简记';
    document.getElementById('card').innerHTML =
      '<h1 class="title">' + esc(d.title || '无标题笔记') + '</h1>' +
      '<div class="meta">由「简记」分享 · 更新于 ' + esc(time) + '</div>' +
      '<div class="body">' + renderMarkdown(d.content, { readonly: true }) + '</div>';
    katexEnhance(document.querySelector('#card .body')); // Round28 W1：分享页公式渲染（单源，KaTeX 缺失时跳过）
  }

  // 批2-B：受密码保护的分享——首访 401 needPassword 时渲染密码框，提交后带 X-Share-Pass 头重试。
  function showPassForm(hint) {
    document.getElementById('card').innerHTML =
      '<h1 class="title">受密码保护的分享</h1>' +
      '<div class="meta">' + esc(hint || '此内容需要访问密码') + '</div>' +
      '<div class="pass-box"><input id="passInput" type="password" aria-label="访问密码" placeholder="输入访问密码" autocomplete="off">' +
      '<button id="passOk">查看</button></div>';
    var input = document.getElementById('passInput');
    var go = function () {
      var p = input.value;
      if (!p) { return; }
      load(p);
    };
    document.getElementById('passOk').addEventListener('click', go);
    input.addEventListener('keydown', function (e) { if (e.key === 'Enter') go(); });
    input.focus();
  }

  function load(pass) {
    var headers = pass ? { 'X-Share-Pass': pass } : {};
    fetch(API + '/public/notes/' + encodeURIComponent(token), { headers: headers })
      .then(function (r) {
        if (r.status === 404) throw new Error('分享不存在或已被撤销');
        if (r.status === 410) throw new Error('分享链接已过期');
        if (r.status === 429) throw new Error('密码错误次数过多，请稍后再试');
        if (r.status === 401) {
          return r.json().then(function (j) {
            showPassForm(j && j.detail);
            return null;
          });
        }
        if (!r.ok) throw new Error('加载失败（HTTP ' + r.status + '）');
        return r.json();
      })
      .then(function (d) {
        // 401（要密码）那一步已经把密码框画好并返回 null：这里必须停下，不能再当「业务失败」盖掉。
        // 2026-09-30 审计 R4 #25 补「200 但 ok:false 也要给反馈」时漏了这条——此后带密码的分享页
        // 密码框刚画出来就被「分享内容加载失败」覆盖；2026-12-22 飞牛商店审核整改实测时发现并修复。
        if (d === null) return;
        if (d && d.ok) { render(d); return; }
        // 200 但业务失败：绝不停留在加载态（审计 R4 #25）
        showErr((d && d.error) || '分享内容加载失败，请稍后重试');
      })
      .catch(function (e) { showErr(e.message || '加载失败'); });
  }
  load(null);
})();
