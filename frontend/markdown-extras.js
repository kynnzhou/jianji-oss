/* =========================================================================
 * 简记 · markdown-extras.js —— Markdown 渲染增强：公式（KaTeX）与图表（mermaid）
 * 2026-11-24 自 shared.js 拆出（单个前端文件 300 行上限）：这两段是「可选 vendor +
 * 输出落 DOM 后的二次加工」，与 shared.js 的纯函数原语（esc / safeUrl / renderMarkdown）
 * 职责不同，分开维护。
 * 谁在用：index.html（编辑器预览与阅读视图：events-editor.js、render.js）、
 * share.html（分享页公式）。admin.html 不加载本文件。
 * 依赖顺序：用 shared.js 的 esc —— 必须先于本文件加载。
 * ========================================================================= */
'use strict';

/* ===== 公式渲染（Round28 W1）：$…$ 行内 / $$…$$ 块级，KaTeX 本地 vendor（可选依赖）=====
 * renderMarkdown 输出落 DOM 后调用 katexEnhance(容器)。只处理文本节点；跳过
 * 代码/链接/已渲染公式；KaTeX 未加载或解析失败一律原样保留源文本（与 hljs 同一降级哲学，
 * 内容绝不丢）。防误判：行内 $ 开符前不能是字母/数字/$（排除 9.9$、x$ 这类价格/变量写法），
 * 开闭符内侧须紧贴非空白，且同一文本节点内闭合。 */
function katexEnhance(root) {
  if (!root || typeof katex === 'undefined') return;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: function (n) {
      if (!n.nodeValue || n.nodeValue.indexOf('$') < 0) return NodeFilter.FILTER_REJECT;
      const p = n.parentElement;
      if (!p || p.closest('pre, code, a, script, style, .katex')) return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT;
    }
  });
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  nodes.forEach(function (n) { _katexTextNode(n); });
}

function _katexTextNode(node) {
  const text = node.nodeValue;
  const re = /\$\$([^$\n]+?)\$\$|\$([^$\n]+?)\$/g;
  let html = '', last = 0, m, matched = false;
  while ((m = re.exec(text)) !== null) {
    if (m[1] !== undefined) { // 块级 $$…$$
      html += esc(text.slice(last, m.index)) + _katexRender(m[1], true);
      last = m.index + m[0].length; matched = true; continue;
    }
    const tex = m[2];
    const prev = m.index > 0 ? text.charAt(m.index - 1) : '';
    if (/^\s|\s$/.test(tex) || /[0-9A-Za-z$]/.test(prev)) continue; // 判定不像公式：保持纯文本，继续向后找
    html += esc(text.slice(last, m.index)) + _katexRender(tex, false);
    last = m.index + m[0].length; matched = true;
  }
  if (!matched) return;
  html += esc(text.slice(last));
  const span = document.createElement('span');
  span.innerHTML = html;
  node.parentNode.replaceChild(span, node);
}

function _katexRender(tex, displayMode) {
  try {
    return katex.renderToString(tex, { displayMode: displayMode, throwOnError: false, strict: 'ignore' });
  } catch (e) {
    return esc(displayMode ? '$$' + tex + '$$' : '$' + tex + '$');
  }
}

/* ===== mermaid 图表渲染（Round46 立项）：```mermaid 代码块 → SVG（可选依赖）=====
 * 与 hljs/katex 同一降级哲学：vendor 脚本缺席或渲染失败时原样保留代码块，内容绝不丢。
 * 接入面：renderMarkdown 输出落 DOM 后调用 mermaidEnhance(容器)（编辑器预览/阅读视图，
 * 与 katexEnhance 同一批调用点；只读分享页的代码块无 .code-block 头，本轮不渲染）。
 * 安全评审（2026-11-01）：mermaid.initialize securityLevel:'strict'——标签文本经内置
 * DOMPurify 消毒、禁 click 回调、禁 HTML 注入；渲染输出（SVG）才允许 innerHTML 落 DOM。
 * 5.5MB 体积不进首屏：首次遇到 mermaid 块才注入 vendor 脚本（SW 预缓存兜底离线可用）。 */
let _mermaidLoading = null;
let _mermaidInited = false;

function _mermaidLoad() {
  if (typeof mermaid !== 'undefined') return Promise.resolve();
  if (_mermaidLoading) return _mermaidLoading;
  _mermaidLoading = new Promise(function (resolve, reject) {
    const s = document.createElement('script');
    s.src = 'vendor/mermaid/mermaid.min.js';
    s.onload = resolve;
    s.onerror = function () { _mermaidLoading = null; reject(new Error('mermaid 加载失败')); };
    document.head.appendChild(s);
  });
  return _mermaidLoading;
}

function _mermaidPrefersDark() {
  const t = document.documentElement.getAttribute('data-theme');
  if (t === 'dark') return true;
  if (t === 'light') return false;
  return !!(window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches);
}

function mermaidEnhance(root) {
  if (!root) return;
  const targets = [];
  root.querySelectorAll('.code-block').forEach(function (b) {
    const head = b.querySelector('.code-head span');
    if (head && (head.textContent || '').trim() === 'mermaid' && !b.dataset.mmDone) targets.push(b);
  });
  if (!targets.length) return;
  _mermaidLoad().then(function () {
    if (!_mermaidInited) {
      try {
        mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', theme: _mermaidPrefersDark() ? 'dark' : 'default' });
        _mermaidInited = true;
      } catch (e) { return; }
    }
    targets.forEach(_mermaidRenderBlock);
  }).catch(function () { /* vendor 加载失败：代码块原样保留（离线首装兜底等） */ });
}

function _mermaidRenderBlock(b) {
  if (b.dataset.mmDone) return;
  b.dataset.mmDone = '1';
  const code = b.querySelector('pre code');
  const src = code ? code.textContent : '';
  try {
    mermaid.render('mmd-' + Math.random().toString(36).slice(2), src).then(function (r) {
      const holder = document.createElement('div');
      holder.className = 'mermaid-box';
      holder.innerHTML = r.svg; // strict 模式：SVG 已由 mermaid 内置消毒
      _mermaidHardenLinks(holder);
      b.replaceWith(holder);
    }).catch(function () { b.dataset.mmDone = ''; /* 解析失败还原为代码块，下次可重试 */ });
  } catch (e) { /* 同上：原样保留，内容不丢 */ }
}

function _mermaidHardenLinks(holder) {
  // 2026-11 安全专项自查（低危）：strict 模式拦的是脚本，图节点的普通链接照常可点——
  // 点一下就把当前标签页带到外站。这里统一接管图内链接的点击：只放行 http(s) 与
  // mailto，且新标签页打开并切断对原页的引用（noopener）；其余地址点了无动作。
  // 注意 mermaid 给 click 链接输出的是 SVG 的 xlink:href（不是 HTML 的 href）——真实页面
  // 实测只认 href 会漏掉，点一下照样在当前标签页跳走；标签里的 Markdown 链接才是 href。
  holder.querySelectorAll('a').forEach(function (a) {
    const href = a.getAttribute('href') || a.getAttribute('xlink:href') || '';
    if (!href) return;
    const takeOver = function (e) {
      e.preventDefault();
      e.stopPropagation();
      if (/^(?:https?:|mailto:)/i.test(href)) window.open(href, '_blank', 'noopener,noreferrer');
    };
    a.addEventListener('click', takeOver);    // 左键与键盘回车
    a.addEventListener('auxclick', takeOver); // 中键/侧键：同样新标签页打开，不留 opener
    a.setAttribute('rel', 'noopener noreferrer');
  });
}
