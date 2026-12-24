/* =========================================================================
 * 简记 —— 跨页面共享原语（R7 审计 D3-002 收口）
 * 谁在用：index.html（主应用）/ share.html（公开分享页）/ admin.html（管理台）。
 * 收编此前散落三处的手抄镜像：esc / safeUrl / fmtDate·fmtTime·fmtDateTime /
 * markdown 渲染全家（inlineRest/renderInline/renderMarkdown）。
 * 历史：三份镜像已实际漂移过——share 页表格与代码块渲染缺失、净化规则三处各自维护，
 * 安全修复漏改最暴露的分享页只是时间问题；现在唯一实现源在这里。
 *
 * 渲染器约定（renderMarkdown(src, ctx)）：
 *  - ctx.topLevel：引用块递归时为 false（任务勾选 data-line 对不上源码行 → -1）。
 *  - ctx.readonly：公开只读渲染（分享页）——任务框 disabled 无 data-line、代码块
 *    不带复制头（无 JS 消费）、裸链接不渲染成卡片（无 enrich 消费方）。语法集与
 *    交互模式同一套实现，只差交互开关。
 * 依赖顺序：本文件不依赖任何其它脚本；hljs 仅在存在时用于代码高亮（可选）。
 * ========================================================================= */
'use strict';

// 公开发布页（各端安装包都在这里）的唯一出处：「关于与更新」的退路链接（update.js / update-docker.js）、
// 设置里的「手机上用」卡片（mobile-entry.js）、扫码落地页（mobile.html 挂的 mobile.js）三处共用。
const UPD_RELEASES_URL = 'https://github.com/kynnzhou/jianji-release/releases';

function esc(s) {
  return String(s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// YYYY-MM-DD / HH:MM 的唯一实现源（审计 R4 收口：此前 7 处手写同构拼串散布各文件）
function fmtDate(d) {
  d = (d instanceof Date) ? d : new Date(d);
  return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
}

function fmtTime(d) {
  d = (d instanceof Date) ? d : new Date(d);
  return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
}

function fmtDateTime(d) {
  d = (d instanceof Date) ? d : new Date(d);
  return fmtDate(d) + ' ' + fmtTime(d);
}

// 双链目标/章节/显示名的唯一解析源。只读分享页无笔记库，按语法拆分。
function parseWikiLink(raw, resolve = typeof wikiTitleBoundary === 'function' ? wikiTitleBoundary : null) {
  const value = String(raw || '').trim(), pipe = value.indexOf('|');
  const target = (pipe < 0 ? value : value.slice(0, pipe)).trim();
  let hash = target.indexOf('#');
  if (hash > 0) hash = hash === target.length - 1 ? -1 : resolve ? resolve(target, hash) : hash;
  const title = (hash < 0 ? target : target.slice(0, hash)).trim();
  return { title, anchor: (hash < 0 ? '' : target.slice(hash + 1)).trim(), label: (pipe < 0 ? target : value.slice(pipe + 1).trim()) || target };
}

function markdownFenceOpen(line) { return line.match(/^```[ \t]*([\w+-]*)\s*$/); }

// 注意：传进来的 url 已被 renderInline 的 esc() 转义过（& → &amp;、" → &quot;），
// 这里**不能再 esc 一次** —— 二次转义会把 ?a=1&b=2 写成 &amp;amp;，链接直接打不开。
// 属性值里已无裸引号，原样内联是安全的。
function safeUrl(url) {
  // 拒绝协议相对 URL（//evil.com 会沿用当前页协议跳外站，审计 R4 #18）；站内相对路径放行。
  // 浏览器把 /\ 和 \\ 也归一成 //（反斜杠在 http(s) 这类特例协议里等同斜杠），所以
  // 「以 / 或 \ 开头、第二个字符还是 / 或 \」一律按协议相对地址拒绝（2026-11 安全专项自查）。
  const s = String(url);
  if (/^[\\/]{2}/.test(s)) return '#';
  return /^(https?:|mailto:|#|\/)/i.test(s) ? s : '#';
}

// 处理已经转义过的文本中的行内语法
function inlineRest(s) {
  s = s.replace(/`([^`\n]+)`/g, '<code>$1</code>');
  s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/(^|[^*])\*([^*\s][^*]*)\*/g, '$1<em>$2</em>');
  s = s.replace(/~~([^~]+)~~/g, '<del>$1</del>');
  // Round42 六色高亮：转义后的 <mark class="hl-cN"> 白名单还原（类名仅 hl-c1..6，无样式注入面；
  // 与工具栏色板/CM6 装饰同款类名），其余 HTML 保持转义
  s = s.replace(/&lt;mark class=&quot;(hl-c[1-6])&quot;&gt;([\s\S]*?)&lt;\/mark&gt;/g,
    '<mark class="jj-hlm $1">$2</mark>');
  // ==高亮==：琥珀底（Marked/Obsidian 系通行语法）
  s = s.replace(/==([^=\n]+)==/g, '<mark class="jj-hlm jj-hl">$1</mark>');
  return s;
}

function renderInline(text) {
  // 2026-11 安全专项自查 #2：生成好的标签必须对后续处理「不可见」。
  // 旧写法三遍正则依次跑在同一条字符串上：图片先生成 <img>，链接/双链正则再扫到标签内部的
  // 引号与尖括号，把它们当成自己的捕获组重新拼进属性——![a [b](u)](https://y/onerror=…//)
  // 能给 <img> 注入 onerror/style，[[x ![a](u) y]] 能给 <span> 注入属性（CSP 拦得住脚本，
  // 拦不住 style 全屏覆盖层）。现在每生成一个标签就换成占位符 \x00序号\x00，全部处理完再还原：
  //  · 占位符只可能由本函数写入——正文里的 NUL 进来前先清掉（笔记正文本就存不下 NUL）；
  //  · 会进属性值的捕获组（链接地址、双链标题）显式排除 NUL：含占位符的构造不被识别，
  //    按原样文字输出，占位符永远还原不到属性值里；
  //  · 还原按序号从大到小：外层标签序号必然更大，先外后内一次到位（图链 [![a](u)](href)）。
  // 守卫：tests/frontend/security-hardening.test.cjs（真实浏览器 DOM 断言 + 种子模糊）。
  const tags = [];
  const stash = (html) => { tags.push(html); return '\x00' + (tags.length - 1) + '\x00'; };
  let s = esc(String(text).replace(/\x00/g, ''));
  // 图片（alt 与 url 都来自已转义的 s，不再二次转义）
  s = s.replace(/!\[([^\]]*)\]\(([^)\s\x00]+)(?:\s+"[^"]*")?\)/g, (m, alt, url) =>
    stash('<img src="' + safeUrl(url) + '" alt="' + alt + '" loading="lazy" decoding="async">'));
  // 链接（分享页有 <meta name="referrer" content="no-referrer"> 页级兜底，令牌不外泄）
  s = s.replace(/\[([^\]]+)\]\(([^)\s\x00]+)(?:\s+"[^"]*")?\)/g, (m, txt, url) =>
    stash('<a href="' + safeUrl(url) + '" target="_blank" rel="noopener">' + inlineRest(txt) + '</a>'));
  // 双向链接（阶段二）：[[标题]] → 内链 span；目标不存在时由渲染方补 .missing 类；
  // 分享页无消费 JS，data-wtitle 属性原样保留但不可点（CSS 降级为纯文字色）。
  s = s.replace(/\[\[([^\[\]\x00\r\n]+?)\]\]/g, (m, raw) => {
    // 只还原 esc 生成的一层实体供原文标题匹配，组装标签时逐字段转义。
    const link = parseWikiLink(raw.replace(/&#39;/g, "'").replace(/&quot;/g, '"')
      .replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&'));
    if (!link.title && !link.anchor) return m;
    return stash('<span class="wikilink" data-wtitle="' + esc(link.title) + '"' + (link.anchor ? ' data-wanchor="' + esc(link.anchor) + '"' : '') + '>' + esc(link.label) + '</span>');
  });
  s = inlineRest(s);
  for (let i = tags.length - 1; i >= 0; i--) s = s.split('\x00' + i + '\x00').join(tags[i]);
  return s;
}

function renderMarkdown(src, _ctx) {
  const lines = String(src || '').replace(/\r\n/g, '\n').split('\n');
  const out = [];
  const blockStart = /^(#{1,6}\s|```|(-{3,}|\*{3,}|_{3,})\s*$|>\s?|\[[ xX]\]\s|[-*+]\s|\d+\.\s|\|)/;
  // 任务清单（阶段1）：可勾选。data-line 指向源码行号（顶层），点击时按行号写回 [x]；
  // 引用块内部递归渲染的行号对不上源码 → data-line="-1"，点击降级为不可写。
  const ctx = _ctx || { topLevel: true };
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    if (line.trim() === '') { i++; continue; }

    // 围栏代码块
    const fence = markdownFenceOpen(line);
    if (fence) {
      const lang = fence[1];
      const buf = [];
      i++;
      while (i < lines.length && !/^```/.test(lines[i].trim())) { buf.push(lines[i]); i++; }
      i++; // 跳过结束围栏
      const raw = buf.join('\n');
      let inner = esc(raw), langShown = lang;
      // 语法高亮（阶段1）：本地 vendor/hljs.min.js；未加载/语言不识别时安全退化为纯转义
      if (lang && typeof hljs !== 'undefined') {
        try {
          if (hljs.getLanguage(lang)) {
            inner = hljs.highlight(raw, { language: lang, ignoreIllegals: true }).value;
            langShown = hljs.getLanguage(lang).name || lang;
          }
        } catch (e) { /* 高亮失败不影响内容展示 */ }
      }
      if (ctx.readonly) {
        // 公开只读页：无复制按钮 JS 消费方，输出朴素代码块（share.html 自带 .body pre 样式）
        out.push('<pre><code>' + inner + '</code></pre>');
        continue;
      }
      out.push('<div class="code-block">' +
        '<div class="code-head"><span>' + esc(langShown || 'text') + '</span>' +
        '<button class="code-copy" type="button" title="复制代码">复制</button></div>' +
        '<pre><code>' + inner + '</code></pre></div>');
      continue;
    }

    // 分割线
    if (/^(-{3,}|\*{3,}|_{3,})\s*$/.test(line.trim())) { out.push('<hr>'); i++; continue; }

    // 标题
    const h = line.match(/^(#{1,6})\s+(.*)$/);
    if (h) {
      const source = ctx.topLevel && !ctx.readonly ? ' data-heading-line="' + i + '"' : '';
      out.push('<h' + h[1].length + source + '>' + renderInline(h[2]) + '</h' + h[1].length + '>');
      i++;
      continue;
    }

    // 引用
    if (/^>\s?/.test(line)) {
      const buf = [];
      while (i < lines.length && /^>\s?/.test(lines[i])) { buf.push(lines[i].replace(/^>\s?/, '')); i++; }
      out.push('<blockquote>' + renderMarkdown(buf.join('\n'), { topLevel: false, readonly: ctx.readonly }) + '</blockquote>');
      continue;
    }

    // 表格（阶段1）：管道表，第二行必须是 |---|---| 分隔行
    if (/^\s*\|/.test(line)) {
      const tbl = [];
      while (i < lines.length && /^\s*\|/.test(lines[i])) { tbl.push(lines[i].trim()); i++; }
      const isSep = (s) => /^(\|?\s*:?-{2,}:?\s*\|)+\s*:?-{0,}:?\s*\|?\s*$/.test(s) && s.includes('-');
      if (tbl.length >= 2 && isSep(tbl[1])) {
        const cells = (s) => s.replace(/^\|/, '').replace(/\|\s*$/, '').split('|').map(c => c.trim());
        let html = '<table class="md-table"><thead><tr>' +
          cells(tbl[0]).map(c => '<th>' + renderInline(c) + '</th>').join('') + '</tr></thead><tbody>';
        for (let r = 2; r < tbl.length; r++) {
          html += '<tr>' + cells(tbl[r]).map(c => '<td>' + renderInline(c) + '</td>').join('') + '</tr>';
        }
        out.push(html + '</tbody></table>');
      } else {
        // 不构成表格（缺分隔行）→ 按段落原样输出
        out.push('<p>' + renderInline(tbl.join('\n')).replace(/\n/g, '<br>') + '</p>');
      }
      continue;
    }

    // 列表（无序 / 有序 / 任务）
    const lm = line.match(/^([-*+]|\d+\.)\s+(.*)$/);
    if (lm) {
      const kind = /^\d+\.$/.test(lm[1]) ? 'ol' : 'ul';
      const items = [];
      while (i < lines.length) {
        const m = lines[i].match(/^([-*+]|\d+\.)\s+(.*)$/);
        if (!m) break;
        const k = /^\d+\.$/.test(m[1]) ? 'ol' : 'ul';
        if (k !== kind) break;
        items.push({ txt: m[2], line: i });
        i++;
      }
      const tag = kind === 'ol' ? 'ol' : 'ul';
      out.push('<' + tag + '>' + items.map(function (it) {
        const task = it.txt.match(/^\[([ xX])\]\s+(.*)$/);
        if (task) {
          const checked = task[1].toLowerCase() === 'x';
          // 只读页：勾选框纯展示（disabled），不挂 data-line（无写回消费方）
          const ln = (ctx.topLevel && !ctx.readonly) ? it.line : -1;
          const ro = ctx.readonly ? ' disabled' : '';
          return '<li class="task' + (checked ? ' done' : '') + '">' +
            '<input type="checkbox" class="task-cb" data-line="' + ln + '"' + ro + (checked ? ' checked' : '') + '> ' +
            renderInline(task[2]) + '</li>';
        }
        return '<li>' + renderInline(it.txt) + '</li>';
      }).join('') + '</' + tag + '>');
      continue;
    }

    // 段落（连续行合并，软换行渲染为 <br>）
    const buf = [line];
    i++;
    while (i < lines.length) {
      const l = lines[i];
      if (l.trim() === '' || blockStart.test(l)) break;
      buf.push(l);
      i++;
    }
    // 第三批：整段只有一个链接（裸 URL 或 [url](url)）→ 渲染成预览卡片（富化由渲染方异步补；
    // 只读页无 enrich 消费方，退回普通段落）
    if (buf.length === 1 && !ctx.readonly) {
      const only = buf[0].trim();
      let cardUrl = '';
      if (/^https?:\/\/\S+$/i.test(only)) cardUrl = only;
      else {
        const lm2 = only.match(/^\[([^\]]+)\]\(([^)\s]+)\)$/);
        if (lm2 && lm2[1] === lm2[2]) cardUrl = lm2[2];
      }
      if (cardUrl) {
        out.push('<a class="link-card" href="' + safeUrl(esc(cardUrl)) + '" target="_blank" rel="noopener" data-lurl="' + esc(cardUrl) + '">' +
          '<span class="lc-img" hidden></span><span class="lc-main"><span class="lc-title">' + esc(cardUrl) + '</span>' +
          '<span class="lc-desc" hidden></span></span></a>');
        continue;
      }
    }
    out.push('<p>' + renderInline(buf.join('\n')).replace(/\n/g, '<br>') + '</p>');
  }
  return out.join('\n');
}

/* ===== 光标像素测量（Round28 W1 收口：原 efficiency.js 的 tagAcCaretXY 泛化为任意位置，
 * 标签补全与编辑器浮层共用；镜像 div 测法，textarea 内部滚动已扣除，返回视口坐标） ===== */
function measureCaretXY(ta, pos) {
  const div = document.createElement('div');
  const st = getComputedStyle(ta);
  ['fontFamily', 'fontSize', 'fontWeight', 'lineHeight', 'letterSpacing', 'tabSize',
   'paddingTop', 'paddingLeft', 'paddingRight', 'borderWidth', 'boxSizing'].forEach(k => { div.style[k] = st[k]; });
  div.style.position = 'absolute';
  div.style.visibility = 'hidden';
  div.style.whiteSpace = 'pre-wrap';
  div.style.wordWrap = 'break-word';
  div.style.width = ta.clientWidth + 'px';
  div.textContent = String(ta.value).slice(0, pos);
  const span = document.createElement('span');
  span.textContent = '\u200b';
  div.appendChild(span);
  document.body.appendChild(div);
  const rect = ta.getBoundingClientRect();
  const xy = {
    x: rect.left - ta.scrollLeft + span.offsetLeft,
    y: rect.top - ta.scrollTop + span.offsetTop + (parseFloat(st.lineHeight) || 20),
  };
  div.remove();
  return xy;
}

/* Round41 登录名/显示名分离：显示名的唯一取值源。
 * u.displayName 为空（未设置/空白）时回退登录名 u.name——
 * index.html 账号中心与 admin.html 管理台两页共用。 */
function displayNameOf(u) {
  if (!u) return '';
  const dn = (u.displayName || '').trim();
  return dn || u.name || '';
}
