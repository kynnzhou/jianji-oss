/* =========================================================================
 * 简记 · history-diff.js
 * 版本历史的行级差异（Round51，design/round51-history-source-diff.html 方案 A「行内增删」）。
 * 纯函数、不碰 DOM：Node 里可直接 require 单测（tests/frontend/history-diff.test.cjs）。
 *   diffLines(a, b)      所选版本 a（旧）→ 对比对象 b（新）的逐行操作 [type, text]
 *   segments(ops)        连续未改动的行并成一段（便于折叠）
 *   counts(ops)          { add, del, same }
 *   renderDiffHtml(ops, expanded)  画成行内增删；中间 ≥ 6 行未改动的段落折叠成一行按钮
 * ========================================================================= */
(function (root) {
  'use strict';

  var MAX_DP_CELLS = 4000000;   // LCS 表格上限（两侧行数乘积）；超了退化为「中间整段替换」
  var COLLAPSE_MIN = 6;         // 一段未改动的行达到这个数就折叠

  // 行级最长公共子序列（两侧都已掐掉公共头尾，规模可控）
  function lcsOps(A, B) {
    var n = A.length, m = B.length, dp = [], i, j;
    for (i = 0; i <= n; i++) dp.push(new Uint16Array(m + 1));
    for (i = n - 1; i >= 0; i--) {
      for (j = m - 1; j >= 0; j--) {
        dp[i][j] = A[i] === B[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
    var out = [];
    i = 0; j = 0;
    while (i < n && j < m) {
      if (A[i] === B[j]) { out.push(['ctx', A[i]]); i++; j++; }
      else if (dp[i + 1][j] >= dp[i][j + 1]) { out.push(['del', A[i]]); i++; }
      else { out.push(['add', B[j]]); j++; }
    }
    while (i < n) out.push(['del', A[i++]]);
    while (j < m) out.push(['add', B[j++]]);
    return out;
  }

  /* 两侧文本 → 逐行操作。type：'ctx' 未改动 / 'del' a 里有、b 里没有 / 'add' b 里新增。 */
  function diffLines(a, b) {
    var A = String(a == null ? '' : a).split('\n');
    var B = String(b == null ? '' : b).split('\n');
    // 先掐掉公共头尾：绝大多数编辑只动中间几行，剩下的中段往往很小
    var h = 0;
    while (h < A.length && h < B.length && A[h] === B[h]) h++;
    var t = 0;
    while (t < A.length - h && t < B.length - h && A[A.length - 1 - t] === B[B.length - 1 - t]) t++;
    var am = A.slice(h, A.length - t), bm = B.slice(h, B.length - t);
    var ops = [], i;
    for (i = 0; i < h; i++) ops.push(['ctx', A[i]]);
    if (am.length * bm.length > MAX_DP_CELLS) {
      for (i = 0; i < am.length; i++) ops.push(['del', am[i]]);
      for (i = 0; i < bm.length; i++) ops.push(['add', bm[i]]);
    } else {
      ops.push.apply(ops, lcsOps(am, bm));
    }
    for (i = 0; i < t; i++) ops.push(['ctx', A[A.length - t + i]]);
    return ops;
  }

  function segments(ops) {
    var segs = [];
    for (var k = 0; k < ops.length; k++) {
      var last = segs[segs.length - 1];
      if (last && last[0] === ops[k][0]) last[1].push(ops[k][1]);
      else segs.push([ops[k][0], [ops[k][1]]]);
    }
    return segs;
  }

  function counts(ops) {
    var c = { add: 0, del: 0, same: 0 };
    for (var k = 0; k < ops.length; k++) {
      if (ops[k][0] === 'add') c.add++;
      else if (ops[k][0] === 'del') c.del++;
      else c.same++;
    }
    return c;
  }

  function esc(s) {
    return String(s).replace(/[&<>"]/g, function (ch) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch];
    });
  }

  function row(kind, text) {
    var mark = kind === 'add' ? '+' : (kind === 'del' ? '−' : ' ');
    return '<div class="dl ' + kind + '"><span class="g" aria-hidden="true">' + mark + '</span>' +
      '<span class="txt">' + (text === '' ? '&nbsp;' : esc(text)) + '</span></div>';
  }

  /* 画成行内增删。expanded：true = 折叠段全部展开（点过「点开查看」之后）。
   * 行首的 + / − / 空格记号不靠颜色单独传达信息；空行用 &nbsp; 撑出高度。 */
  function renderDiffHtml(ops, expanded) {
    var html = '', segs = segments(ops);
    for (var k = 0; k < segs.length; k++) {
      var seg = segs[k];
      if (seg[0] === 'ctx' && seg[1].length >= COLLAPSE_MIN && !expanded) {
        html += '<button type="button" class="dl-skip" data-n="' + seg[1].length + '">… 中间 ' +
          seg[1].length + ' 行未改动，点开查看 …</button>';
      } else {
        for (var i = 0; i < seg[1].length; i++) html += row(seg[0], seg[1][i]);
      }
    }
    return '<div class="diff-view">' + html + '</div>';
  }

  var api = { diffLines: diffLines, segments: segments, counts: counts, renderDiffHtml: renderDiffHtml,
    COLLAPSE_MIN: COLLAPSE_MIN, MAX_DP_CELLS: MAX_DP_CELLS };
  root.JJDiff = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
