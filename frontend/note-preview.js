'use strict';

// 全文搜索高亮：先转义再包 <mark>，避免把用户内容当 HTML 执行
// 搜索词高亮：查询串按空白拆成词，每个词各亮各的（Round52 起多个词分开亮；此前整串当一个词）
// 先在原文上匹配、再逐段转义：转义后的实体名（&amp; 的 amp）不能被当成命中，否则 <mark> 会插进实体里
function hl(q, s) {
  const raw = String(s == null ? '' : s);
  const re = searchTermsRegExp(searchTerms(q));
  if (!re) return esc(raw);
  let out = '', last = 0, m;
  re.lastIndex = 0;
  while ((m = re.exec(raw))) {
    out += esc(raw.slice(last, m.index)) + '<mark>' + esc(m[0]) + '</mark>';
    last = m.index + m[0].length;
  }
  return out + esc(raw.slice(last));
}

// ---- 第十轮 A2/A3：搜索命中在正文内的高亮 + 跳转 ----
// 从搜索结果点开笔记时带上查询串；预览渲染后把命中词标出来（下划线式），
// 首个命中黄底居中定位，Enter/Shift+Enter 在命中间跳转（监听在 events.js）。
let searchHLQuery = null;
let searchHLMarks = [];
let searchHLIdx = 0;

function applySearchHighlights() {
  const previousIdx = searchHLIdx;
  searchHLMarks = [];
  const bar = document.getElementById('pvJump');
  const p = document.querySelector('#editorBody .preview-inner');
  // Round52：查询串按空白拆成词，每个出现的地方都标出来（带 g 的正则有 lastIndex 状态，每次用前归零）
  const re = searchTermsRegExp(searchTerms(searchHLQuery));
  if (!p || !re) {
    if (bar) bar.hidden = true;
    return;
  }
  const walker = document.createTreeWalker(p, NodeFilter.SHOW_TEXT, null);
  const targets = [];
  while (walker.nextNode()) {
    const n = walker.currentNode;
    if (!n.nodeValue.trim()) continue;
    if (n.parentElement.closest('code, pre')) continue; // 代码块不标，保纯文本观感
    re.lastIndex = 0;
    if (re.test(n.nodeValue)) targets.push(n);
  }
  for (const n of targets) {
    const frag = document.createDocumentFragment();
    const s = n.nodeValue;
    let last = 0, m;
    re.lastIndex = 0;
    while ((m = re.exec(s))) {
      if (m.index > last) frag.appendChild(document.createTextNode(s.slice(last, m.index)));
      const mk = document.createElement('mark');
      mk.className = 'body-hit';
      mk.textContent = m[0];
      frag.appendChild(mk);
      searchHLMarks.push(mk);
      last = m.index + m[0].length;
    }
    if (last < s.length) frag.appendChild(document.createTextNode(s.slice(last)));
    n.parentNode.replaceChild(frag, n);
  }
  if (bar) {
    bar.hidden = !searchHLMarks.length;
    if (searchHLMarks.length) bar.querySelector('.pv-jump-count').textContent = '1/' + searchHLMarks.length;
  }
  if (searchHLMarks.length) {
    // 预览会在切换视图或编辑停顿后重绘；保留用户正在查看的命中位置，
    // 避免 150ms 的补渲染把刚点到“下一处”的位置又重置为第一处。
    searchHLIdx = Math.min(previousIdx, searchHLMarks.length - 1);
    focusSearchHL(searchHLIdx, true);
  }
}

function focusSearchHL(i, scroll) {
  for (const m of searchHLMarks) m.classList.remove('cur');
  const m = searchHLMarks[i];
  if (!m) return;
  m.classList.add('cur');
  if (scroll) m.scrollIntoView({ block: 'center' });
  const bar = document.getElementById('pvJump');
  if (bar) bar.querySelector('.pv-jump-count').textContent = (i + 1) + '/' + searchHLMarks.length;
}

function clearSearchHL() {
  searchHLQuery = null;
  searchHLIdx = 0;
  for (const m of searchHLMarks.splice(0)) {
    if (m.parentNode) m.parentNode.replaceChild(document.createTextNode(m.textContent), m);
  }
  const bar = document.getElementById('pvJump');
  if (bar) bar.hidden = true;
}

// 链接预览卡片富化（第三批）：.link-card[data-lurl] 未加载的异步补 OG 元数据（内存缓存）
const lpCache = {};

function enrichLinkCards() {
  if (!document.querySelectorAll) return; // 测试环境（node vm）DOM mock 兜底
  document.querySelectorAll('#editorBody .link-card[data-lurl]:not([data-loaded])').forEach((card) => {
    const url = card.dataset.lurl;
    card.setAttribute('data-loaded', '1');
    const fill = (d) => {
      if (!d) return;
      if (d.title) {
        const t = card.querySelector('.lc-title');
        if (t) t.textContent = d.title;
      }
      if (d.description) {
        const s = card.querySelector('.lc-desc');
        if (s) { s.textContent = d.description; s.hidden = false; }
      }
      if (d.image) {
        // 服务端来源的 URL 写入 backgroundImage 前过协议白名单（审计安全纵深）；
        // 协议相对 //host 会沿用本页协议跳外站，一并拒（对齐 core.js safeUrl）
        const img = String(d.image);
        if (/^(https?:|\/)/i.test(img) && !img.startsWith('//')) {
          const im = card.querySelector('.lc-img');
          if (im) {
            im.hidden = false;
            im.style.backgroundImage = 'url("' + img.replace(/"/g, '%22') + '")';
          }
        }
      }
    };
    if (lpCache[url] !== undefined) { fill(lpCache[url]); return; }
    apiFetch('/api/linkpreview', { method: 'POST', body: { url: url } })
      .then(d => { lpCache[url] = d; fill(d); })
      .catch(() => { lpCache[url] = null; }); // 失败静默：卡片保持纯链接形态仍可点
  });
}

/* ================= 阶段二：双向链接 / 反链（2026-09-11） ================= */

// meta 行链接统计 + 反链 tab 内容（fire-and-forget；失败按无反链显示，不静默假成功也不阻塞编辑）
function updateLinkMeta(note) {
  if (!note) return;
  const links = (String(note.content || '').match(/\[\[([^\[\]]+?)\]\]/g) || []).length;
  const panel = $('#backlinkPanel');
  if (panel) panel.textContent = '正在查找反链…';
  apiFetch('/api/notes/' + note.id + '/backlinks').then(d => {
    // 迟到响应守卫：快速切笔记后 A 的反链响应不得写进 B 的 meta 行（审计 R4 #16）
    const cur = currentNote();
    if (!cur || cur.id !== note.id) return;
    const items = d.items || [];
    const ml = $('#metaLinks');
    if (ml) ml.textContent = links + ' 链接 · ' + items.length + ' 反链';
    if (!panel) return;
    panel.innerHTML = items.length
      ? items.map(it =>
          '<button type="button" class="backlink-item" data-id="' + esc(it.id) + '"><div class="t"><svg class="ic ic-in"><use href="#i-folder"/></svg> ' + esc(it.title) + '</div>' +
          (it.line ? '<div class="s">' + esc(it.line) + '</div>' : '') + '</button>').join('')
      : '<div class="backlink-empty">还没有笔记引用本文</div>';
    // Round31 W2：反链 tab 徽标 + 图谱统计卡
    if (typeof setCtxBadge === 'function') setCtxBadge('backlinks', items.length);
    const gb = $('#gsBacklinks');
    if (gb) gb.textContent = String(items.length);
    const go = $('#gsOutgoing');
    if (go) go.textContent = String(links);
  }).catch(() => {
    if (currentNote()?.id !== note.id) return;
    if (panel) panel.textContent = '反链加载失败，请重新打开笔记';
    if (typeof setCtxBadge === 'function') setCtxBadge('backlinks', 0);
  });
}
