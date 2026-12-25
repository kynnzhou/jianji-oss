'use strict';

/* 2026-11 安全专项自查修复的前端回归守卫。
 * 钉住的不变量：
 *  1. Markdown 渲染器（shared.js）不得产生属性注入——已知载荷在段落/标题/列表/表格/引用
 *     五种上下文里逐条断言，外加固定种子的模糊样本（真实浏览器解析后的 DOM 为准：
 *     标签白名单 + 每种标签的属性白名单，多一个属性都算失败）；
 *  2. 正常语法（图片/链接/图链/双链/强调/任务/表格）渲染结果不变；
 *  3. safeUrl 拒绝协议相对地址及其变体（// 、/\ 、\\）；
 *  4. 接线：shared.js 公式/图表增强已拆到 markdown-extras.js（单文件 300 行上限），
 *     index.html / share.html 加载顺序正确、SW 预缓存含新模块且版本已升；
 *  5. 右键「复制分享链接」先读现有分享，不再无条件新建（否则限时分享被改成永久）。
 * 浏览器用本机 Edge 无头（与其余前端 DOM 测试同一口径）。 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { chromium } = require('@playwright/test');

const root = path.resolve(__dirname, '..', '..');
const fe = (f) => fs.readFileSync(path.join(root, 'frontend', f), 'utf8');

/* ---------- 页面内探针：渲染 → 落 DOM → 按白名单体检 ---------- */
const PROBE = String.raw`
window.__render = function (md) {
  const c = document.createElement('div');
  c.innerHTML = renderMarkdown(md);
  const allowedTags = new Set(['P', 'BR', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'BLOCKQUOTE', 'TABLE',
    'THEAD', 'TBODY', 'TR', 'TH', 'TD', 'UL', 'OL', 'LI', 'INPUT', 'HR', 'DIV', 'PRE', 'CODE',
    'BUTTON', 'IMG', 'A', 'SPAN', 'STRONG', 'EM', 'DEL', 'MARK']);
  const allowedAttrs = {
    IMG: ['src', 'alt', 'loading', 'decoding'],
    A: ['href', 'target', 'rel', 'class', 'data-lurl'],
    ...Object.fromEntries(['H1','H2','H3','H4','H5','H6'].map(tag => [tag, ['data-heading-line']])),
    SPAN: ['class', 'data-wtitle', 'data-wanchor', 'hidden'],
    INPUT: ['type', 'class', 'data-line', 'disabled', 'checked'],
    MARK: ['class'], LI: ['class'], TABLE: ['class'], DIV: ['class'],
    BUTTON: ['type', 'title', 'class'],
  };
  const bad = [];
  c.querySelectorAll('*').forEach(function (el) {
    if (!allowedTags.has(el.tagName)) bad.push('tag:' + el.tagName);
    const ok = allowedAttrs[el.tagName] || [];
    Array.from(el.attributes).forEach(function (a) {
      if (!ok.includes(a.name)) bad.push(el.tagName + '@' + a.name);
    });
    if (el.tagName === 'A' && !/^(https?:|mailto:|#|\/)/i.test(el.getAttribute('href') || '')) {
      bad.push('A@href=' + el.getAttribute('href'));
    }
  });
  const out = { bad: bad, html: c.innerHTML, text: c.textContent };
  c.remove();
  return out;
};`;

const CONTEXTS = [
  ['段落', (s) => s],
  ['标题', (s) => '# ' + s],
  ['列表', (s) => '- ' + s],
  ['表格', (s) => '| ' + s + ' | b |\n|---|---|\n| c | d |'],
  ['引用', (s) => '> ' + s],
];

const PAYLOADS = [
  ['图嵌链：旧实现给 <img> 注入 onerror', '![a [b](u)](https://y/onerror=alert(1)//)'],
  ['图嵌链：注入 onmouseover', '![a [b](u)](https://y/onmouseover=alert(1)//)'],
  ['图嵌链：注入 style（全屏覆盖层）', '![a [b](u)](https://y/style=position:fixed;inset:0;z-index:9//)'],
  ['图嵌链：注入 srcset', '![a [b](u)](https://y/srcset=x//)'],
  ['双链嵌图：旧实现给 <span> 注入属性', '[[x ![a](u) y]]'],
  ['双链嵌图 + style', '[[x ![a](u) y style=z]]'],
  ['双链嵌链', '[[x [y](u) z]]'],
  ['双链嵌链 + style', '[[x [y](u) z]]![q [style=z](w)](e)'],
  ['链接地址里藏图', '[x](![a](u))'],
  ['链接地址里藏图 + 属性', '[x onerror=y](![a](u))'],
  ['双链只包一张图', '[[![a](u)]]'],
  ['链文字里嵌双链', '[[![a](u)]] [x [[y](u) z]](https://e.com)'],
  ['伪造占位符（正文里的 NUL 必须先清掉）', '![a](u)\u00000\u0000\u00001\u0000'],
  ['伪造占位符进双链', '[[x \u00000\u0000 y]]'],
  ['链文字反引号包住图', '[`x ![a](u) y`](https://e.com)'],
  ['强调包住图后的残片', '![a [b](u)](https://y/onerror=x//)**加粗**'],
  ['多次嵌套', '![![a [b](u)](https://y/onerror=x//) [c](d)](https://y/style=z//)'],
  ['javascript: 地址', '[x](javascript:alert(1)) ![x](javascript:alert(1))'],
  ['data: 地址', '[x](data:text/html;base64,PHNjcmlwdD4p)'],
  ['原始标签', '<img src=x onerror=alert(1)><script>alert(1)</script><a href="x" onclick="y">z</a>'],
  ['mark 白名单里夹属性', '<mark class="hl-c1" onmouseover="x">y</mark>'],
];

async function rendererChecks(page) {
  for (const [cname, wrap] of CONTEXTS) {
    for (const [label, payload] of PAYLOADS) {
      const r = await page.evaluate((md) => window.__render(md), wrap(payload));
      assert.deepEqual(r.bad, [], `[${cname}] ${label}：DOM 里出现了白名单之外的标签/属性\n${r.html}`);
    }
  }

  // 两条原始攻击载荷的精确结果（防止「没注入但渲染成别的东西」这类静默漂移）
  const p1 = await page.evaluate(() => window.__render('![a [b](u)](https://y/onerror=alert(1)//)'));
  assert.equal(p1.html, '<p><img src="#" alt="a [b" loading="lazy" decoding="async">](https://y/onerror=alert(1)//)</p>');
  const p2 = await page.evaluate(() => window.__render('[[x ![a](u) y]]'));
  assert.equal(p2.html, '<p>[[x <img src="#" alt="a" loading="lazy" decoding="async"> y]]</p>');

  // 固定种子模糊：随机拼接标记与攻击片段，任何样本都不得越出白名单
  const TOKENS = ['![', '[', ']', '(', ')', '[[', ']]', 'u', 'https://y/onerror=alert(1)//', 'javascript:alert(1)',
    '"', "'", '<', '>', ' style=x', '`', '*', '**', '~~', '==', '&quot;', '<mark class="hl-c1">', '</mark>',
    '\u0000', '1', 'data-lurl="x', 'alt="x" onerror="y', ' ', '\\', '//', '&lt;', '&amp;', '#', '|', 'https://e.com/p', '- ', '> ', '\n'];
  let seed = 20261124;
  const rnd = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
  const samples = [];
  for (let i = 0; i < 6000; i++) {
    const n = 3 + Math.floor(rnd() * 14);
    let s = '';
    for (let k = 0; k < n; k++) s += TOKENS[Math.floor(rnd() * TOKENS.length)];
    const ctx = CONTEXTS[i % CONTEXTS.length][1];
    samples.push(ctx(s));
  }
  for (let i = 0; i < samples.length; i += 500) {
    const rs = await page.evaluate((list) => list.map((md) => window.__render(md)), samples.slice(i, i + 500));
    rs.forEach((r, k) => {
      assert.deepEqual(r.bad, [], `模糊样本 #${i + k} 越出白名单：${JSON.stringify(samples[i + k])}\n${r.html}`);
      assert.ok(!/<(script|iframe|svg|style|object|embed|form|math|video|audio|base|link|meta)\b/i.test(r.html),
        `模糊样本 #${i + k} 出现了原始标签：${JSON.stringify(samples[i + k])}\n${r.html}`);
    });
  }

  // 正常语法渲染结果不变（与修复前逐字一致）
  const expect = async (md, html) => {
    const r = await page.evaluate((m) => window.__render(m), md);
    assert.equal(r.html, html, '正常语法渲染漂移：' + JSON.stringify(md));
  };
  await expect('![替代文字](https://e.com/a.png)',
    '<p><img src="https://e.com/a.png" alt="替代文字" loading="lazy" decoding="async"></p>');
  await expect('[链接文字](https://e.com/a?b=1&c=2)',
    '<p><a href="https://e.com/a?b=1&amp;c=2" target="_blank" rel="noopener">链接文字</a></p>');
  // 序列化里的 &amp; 只解一层：DOM 属性值必须是可点的原始地址（&amp;amp; 才是二次转义）
  assert.equal(await page.evaluate(() => {
    const c = document.createElement('div');
    c.innerHTML = renderMarkdown('[链接文字](https://e.com/a?b=1&c=2)');
    const href = c.querySelector('a').getAttribute('href');
    c.remove();
    return href;
  }), 'https://e.com/a?b=1&c=2', '链接地址不得被二次转义');
  await expect('[![图片](https://e.com/p.png)](https://e.com/target)',
    '<p><a href="https://e.com/target" target="_blank" rel="noopener"><img src="https://e.com/p.png" alt="图片" loading="lazy" decoding="async"></a></p>');
  await expect('[[双链笔记]] 与 [[带 空格 的标题]]',
    '<p><span class="wikilink" data-wtitle="双链笔记">双链笔记</span> 与 <span class="wikilink" data-wtitle="带 空格 的标题">带 空格 的标题</span></p>');
  await expect('[[部署手册#备份|查看备份]]',
    '<p><span class="wikilink" data-wtitle="部署手册" data-wanchor="备份">查看备份</span></p>');
  assert.deepEqual(await page.evaluate(() => parseWikiLink(' 部署手册#备份|查看 备份 ')),
    { title: '部署手册', anchor: '备份', label: '查看 备份' });
  await expect('- **粗体** *斜体* ~~删除~~ ==高亮== `代码`',
    '<ul><li><strong>粗体</strong> <em>斜体</em> <del>删除</del> <mark class="jj-hlm jj-hl">高亮</mark> <code>代码</code></li></ul>');
  await expect('- [x] 已完成任务 [链接](https://e.com)',
    '<ul><li class="task done"><input type="checkbox" class="task-cb" data-line="0" checked=""> 已完成任务 <a href="https://e.com" target="_blank" rel="noopener">链接</a></li></ul>');
  await expect('[**加粗链接**](https://e.com)',
    '<p><a href="https://e.com" target="_blank" rel="noopener"><strong>加粗链接</strong></a></p>');
  await expect('[m](mailto:a@b.com) [h](#锚点) [r](/relative/path?q=1)',
    '<p><a href="mailto:a@b.com" target="_blank" rel="noopener">m</a> <a href="#锚点" target="_blank" rel="noopener">h</a> <a href="/relative/path?q=1" target="_blank" rel="noopener">r</a></p>');

  // safeUrl：协议相对地址及其变体一律拒绝，站内相对路径与 http(s) 照常
  const urls = await page.evaluate((list) => list.map((u) => safeUrl(u)), [
    '//evil.example', '/\\evil.example', '\\\\evil.example', '\\evil.example', ' javascript:alert(1)',
    '\u0001//evil.example', 'javascript:alert(1)', 'data:text/html,x', 'HTTPS://ok.example/a', '/ok/path', '#f', 'mailto:a@b']);
  assert.deepEqual(urls.slice(0, 8).map((u) => u === '#'), [true, true, true, true, true, true, true, true],
    '协议相对地址与脚本协议必须被拒：' + JSON.stringify(urls));
  assert.deepEqual(urls.slice(8), ['HTTPS://ok.example/a', '/ok/path', '#f', 'mailto:a@b']);
}

async function main() {
  // ---- 接线断言（真实文件，防「函数对但没接上」）----
  const indexHtml = fe('index.html');
  const order = (html, a, b) => html.indexOf(a) !== -1 && html.indexOf(a) < html.indexOf(b);
  assert.ok(order(indexHtml, '<script src="shared.js"></script>', '<script src="markdown-extras.js"></script>'),
    'index.html：markdown-extras.js 必须在 shared.js 之后加载（依赖其 esc）');
  const shareHtml = fe('share.html');
  assert.ok(order(shareHtml, 'shared.js?v=', 'markdown-extras.js?v=') && order(shareHtml, 'markdown-extras.js?v=', 'share.js?v='),
    'share.html：加载顺序须为 shared → markdown-extras → share');
  const extras = fe('markdown-extras.js');
  for (const fn of ['function katexEnhance(', 'function mermaidEnhance(', 'function _mermaidHardenLinks('])
    assert.ok(extras.includes(fn), `markdown-extras.js 必须含 ${fn}`);
  assert.ok(!fe('shared.js').includes('function mermaidEnhance('), '公式/图表增强不得回流水 shared.js（单文件 300 行上限）');
  const sw = fe('sw.js');
  assert.ok(sw.includes("'/markdown-extras.js'") && sw.includes("'/clip-bridge.js'"), 'sw.js 预缓存必须含新拆/新增模块');
  assert.ok(sw.includes('jianji-static-v100'), '资产改动必须升 SW 缓存版本（此钉随每次 SW bump 同步更新）');
  const lines = (f) => fe(f).split(/\r?\n/).length;
  assert.ok(lines('shared.js') <= 300, `shared.js 超过 300 行（${lines('shared.js')}），必须先拆`);
  assert.ok(lines('markdown-extras.js') <= 300, 'markdown-extras.js 超过 300 行');
  assert.ok(lines('clip-bridge.js') <= 300, 'clip-bridge.js 超过 300 行');

  // ---- 渲染器 DOM 断言 ----
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    const page = await browser.newPage();
    await page.setContent('<!DOCTYPE html><html><body></body></html>');
    await page.addScriptTag({ content: fe('shared.js') });
    await page.addScriptTag({ content: fe('markdown-extras.js') });
    await page.addScriptTag({ content: PROBE });
    await rendererChecks(page);

    // ---- 图表内链接接管：mermaid 的 click 链接输出的是 xlink:href，标签里的 Markdown 链接才是 href ----
    const mm = await page.evaluate(() => {
      const holder = document.createElement('div');
      holder.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">' +
        '<a id="xl" xlink:href="https://example.com/xlink"><text>x</text></a>' +
        '<a id="h" href="https://example.com/href" target="_blank"><text>y</text></a>' +
        '<a id="js" xlink:href="javascript:alert(1)"><text>z</text></a>' +
        '<a id="none"><text>w</text></a></svg>';
      _mermaidHardenLinks(holder);
      const opened = [];
      window.open = (u, t, f) => { opened.push([u, t, f]); return null; };
      const fire = (id, type) => {
        const ev = new MouseEvent(type, { bubbles: true, cancelable: true, button: type === 'auxclick' ? 1 : 0 });
        holder.querySelector('#' + id).dispatchEvent(ev);
        return ev.defaultPrevented;
      };
      return {
        xlinkClick: fire('xl', 'click'), hrefClick: fire('h', 'click'), jsClick: fire('js', 'click'),
        midClick: fire('xl', 'auxclick'), jsMid: fire('js', 'auxclick'), opened,
        rel: holder.querySelector('#h').getAttribute('rel'),
      };
    });
    assert.ok(mm.xlinkClick && mm.hrefClick && mm.midClick, '图内链接的点击必须被接管（否则当前标签页会被带走）');
    assert.ok(mm.jsClick && mm.jsMid, '脚本协议的图内链接必须拦下');
    assert.deepEqual(mm.opened, [
      ['https://example.com/xlink', '_blank', 'noopener,noreferrer'],
      ['https://example.com/href', '_blank', 'noopener,noreferrer'],
      ['https://example.com/xlink', '_blank', 'noopener,noreferrer'],
    ], '只放行 http(s)，且一律新标签页 + noopener；javascript: 一个都不开');
    assert.equal(mm.rel, 'noopener noreferrer');
    assert.equal(page.url(), 'about:blank', '接管后页面自身不得发生跳转');
  } finally {
    await browser.close();
  }
  console.log('  [渲染器] 已知载荷 %d 条 × %d 种上下文 + 模糊 6000 样本 + 正常语法基线 + safeUrl + 图内链接接管：通过',
    PAYLOADS.length, CONTEXTS.length);

  // ---- 右键「复制分享链接」：先读后建 ----
  await shareCopyChecks();
  console.log('  [分享链接] 右键复制先读现有分享、未分享才新建：通过');

  // ---- 更新下载/安装：仅管理员可见可用 ----
  await browserChecks(async (page) => { await updateGatingChecks(page); });
  console.log('  [更新入口] 普通成员无下载与自动升级入口、管理员照常：通过');

  // ---- 剪藏书签：书签代码 → 地址 → 捕获框 全链路 ----
  await browserChecks(async (page) => { await clipBridgeChecks(page); });
  console.log('  [剪藏书签] 书签代码不含令牌、内容经地址带进捕获框等本人确认：通过');
}

async function browserChecks(fn) {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    const page = await browser.newPage();
    await fn(page);
  } finally {
    await browser.close();
  }
}

/* update.js：stub apiFetch，断言普通成员与管理员看到的「关于与更新」卡片差异。 */
async function updateGatingChecks(page) {
  const r = { ok: true, updateAvailable: true, latest: '9.9.9', notes: '新版本说明', serverPlatform: 'fnos',
    publishedAt: '2026-11-24T00:00:00Z',
    files: { windows_setup: { urls: ['u'] }, fnos_fpk: { urls: ['u'] } } };
  // about:blank 下 localStorage 不可用，给个虚拟 http 源让「自动升级」开关能真实读写
  await page.route('http://upd.test/**', (route) => route.fulfill({ contentType: 'text/html; charset=utf-8',
    body: '<!DOCTYPE html><html><body><span id="updBadge"></span><span id="updCurVer"></span>' +
      '<div id="updBody"></div><button id="btnUpdCheck">检查更新</button></body></html>' }));
  await page.goto('http://upd.test/');
  await page.addScriptTag({ content: `
    function $(sel) { return document.querySelector(sel); }
    var currentUser = null;
    var __calls = [];
    function apiFetch(p, o) { __calls.push(p); return Promise.resolve({ ok: true }); }
  ` });
  await page.addScriptTag({ content: fe('update-docker.js') });
  await page.addScriptTag({ content: fe('update.js') });
  // 本机留着「自动升级」开关（管理员此前打开过）：普通成员登录同一台电脑时也不得触发下载
  await page.evaluate(() => updSetAutoInstall(true));

  await page.evaluate((res) => { currentUser = { id: 'u1', role: 'user' }; updRender(res); }, r);
  const member = await page.evaluate(() => ({
    dl: document.querySelectorAll('[data-upd-key]').length,
    auto: !!document.getElementById('updAutoInstallChk'),
    hint: document.getElementById('updBody').textContent.includes('升级由管理员'),
    notes: document.getElementById('updBody').textContent.includes('新版本说明'),
    calls: __calls.slice(),
  }));
  assert.equal(member.dl, 0, '普通成员不得看到服务器代下载按钮（后端已限管理员）');
  assert.equal(member.auto, false, '普通成员不得看到自动升级开关');
  assert.deepEqual(member.calls, [], '普通成员渲染更新卡片不得触发下载（哪怕本机留有自动升级开关）');
  assert.equal(member.notes, true, '普通成员仍应看得到新版本说明');
  assert.equal(member.hint, true, '普通成员应被告知升级由管理员进行');

  await page.evaluate((res) => { currentUser = { id: 'a1', role: 'admin' }; updRender(res); }, r);
  const admin = await page.evaluate(() => ({
    dl: document.querySelectorAll('[data-upd-key]').length,
    auto: !!document.getElementById('updAutoInstallChk'),
    calls: __calls.slice(),
  }));
  assert.equal(admin.dl, 2, '管理员应看到两个下载按钮');
  assert.equal(admin.auto, true, '管理员应看到自动升级开关');
  assert.deepEqual(admin.calls, ['/api/update/download'], '管理员开了自动升级：渲染即自动开始下载（行为不变）');
}

/* 剪藏书签全链路：在「来源网页」里执行书签代码 → 截获它要打开的地址 → 在「简记」里打开该地址 → 捕获框内容。 */
async function clipBridgeChecks(page) {
  // ① 生成书签代码（桩掉确认框与网络；apiFetch 设为必败——生成书签不该发任何请求）
  await page.setContent('<!DOCTYPE html><html><body><div id="newTokenBox" hidden></div></body></html>');
  await page.addScriptTag({ content: `
    function $(sel) { return document.querySelector(sel); }
    var currentUser = { id: 'u1', role: 'user' };
    var API_BASE = '';
    function uiConfirm() { return Promise.resolve(true); }
    function toast(m) { (window.__toasts = window.__toasts || []).push(m); }
    async function copyText() { return true; }
    function apiFetch(p) { throw new Error('生成书签不应发请求：' + p); }
    function loadTokens() { throw new Error('生成书签不应动令牌'); }
  ` });
  await page.addScriptTag({ content: fe('events-capture.js') });
  await page.evaluate(() => genClipBookmark());
  const code = await page.evaluate(() => document.querySelector('#newTokenBox textarea').value);
  assert.ok(/^javascript:\(function\(\)\{/.test(code), '书签代码须是一段 javascript: 地址');
  assert.ok(code.includes("/?clip='"), '书签代码应打开简记自身的 ?clip= 入口');
  for (const s of ['X-Access-Token', '/api/', 'fetch(']) assert.ok(!code.includes(s), `书签代码不得再含 ${s}`);
  assert.ok(!/["']sk-|[A-Za-z0-9_-]{24,}["']/.test(code.replace("javascript:(function(){var n=6000,full=String(window.getSelection()),s=full.slice(0,n);", ''), ''),
    '书签代码里不得出现任何像令牌的长随机串');

  // ② 在「来源网页」执行书签代码，截获它要打开的地址
  await page.route('http://src.test/**', (route) => route.fulfill({ contentType: 'text/html; charset=utf-8',
    body: '<!DOCTYPE html><html><head><title>示例网页「标题」 & 特殊字符</title></head><body><p id="sel">被选中的中文文字 <b>加粗</b> "引号"</p></body></html>' }));
  await page.goto('http://src.test/article?id=7');
  const opened = await page.evaluate((src) => {
    window.__opened = null;
    window.open = (u) => { window.__opened = u; return null; };
    const range = document.createRange();
    range.selectNodeContents(document.getElementById('sel'));
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    (0, eval)(src);
    return window.__opened;
  }, code);
  assert.ok(opened && opened.includes('/?clip='), '书签代码应新开标签页打开简记入口：' + opened);

  // ③ 在「简记」里打开该地址
  const appHtml = '<!DOCTYPE html><html><body><div id="quickCapture"><textarea id="qcText"></textarea></div>' +
    '<div id="app"></div></body></html>';
  await page.route('http://notes.test/**', (route) => route.fulfill({ contentType: 'text/html; charset=utf-8', body: appHtml }));
  await page.goto('http://notes.test' + opened);
  await page.addScriptTag({ content: `
    var currentUser = null;
    window.__toasts = [];
    function toast(m) { window.__toasts.push(m); }
    window.__grown = 0;
    function autoGrowQuickCapture() { window.__grown++; }
    function showMobilePane(p) { window.__pane = p; }
  ` });
  await page.addScriptTag({ content: fe('clip-bridge.js') });

  // 未登录：不消费（内容留在地址栏，登录后再处理）
  assert.equal(await page.evaluate(() => clipApplyPending()), false, '未登录时不得消费剪藏');
  assert.equal(await page.evaluate(() => document.getElementById('qcText').value), '');
  assert.ok((await page.url()).includes('clip='), '未登录时地址栏里的剪藏必须原样保留');

  await page.evaluate(() => { currentUser = { id: 'u1', role: 'user' }; });
  assert.equal(await page.evaluate(() => clipApplyPending()), true);
  const applied = await page.evaluate(() => ({
    value: document.getElementById('qcText').value,
    search: location.search,
    kept: sessionStorage.getItem('jianji.clip.pending'),
    toasts: window.__toasts,
    grown: window.__grown,
    focused: document.activeElement && document.activeElement.id,
  }));
  assert.equal(applied.value,
    '剪藏：示例网页「标题」 & 特殊字符\n\n> 来源：http://src.test/article?id=7\n\n被选中的中文文字 加粗 "引号"\n\n#剪藏',
    '捕获框内容应与旧版剪藏同一版式（标题/来源/选中文字/剪藏标签）');
  assert.equal(applied.search, '', '剪藏取出后必须从地址栏抹掉（否则刷新会再带一遍）');
  assert.equal(applied.kept, null);
  assert.deepEqual(applied.toasts, ['已带入剪藏内容，确认后点「记下」保存']);
  assert.ok(applied.grown >= 1, '回填后应自适应高度');
  assert.equal(applied.focused, 'qcText', '回填后焦点应落在捕获框');

  // 再调一次不会重复带入；捕获框已有内容时接在后面而不是覆盖
  assert.equal(await page.evaluate(() => clipApplyPending()), false);
  assert.equal(await page.evaluate(() => document.getElementById('qcText').value), applied.value);
  const b64url = (obj) => Buffer.from(JSON.stringify(obj), 'utf8').toString('base64').replace(/\+/g, '-').replace(/\//g, '_');
  await page.evaluate((q) => { history.replaceState(null, '', '/?clip=' + q); },
    b64url({ u: 'javascript:alert(1)', t: '第二个', s: '' }));
  assert.equal(await page.evaluate(() => clipApplyPending()), true);
  const second = await page.evaluate(() => document.getElementById('qcText').value);
  assert.ok(second.startsWith(applied.value + '\n\n剪藏：第二个\n\n> 来源：（未记录地址）\n\n（未选中文字，仅存链接）\n\n#剪藏'),
    '非 http(s) 来源不得写进正文；已有内容应保留在前');

  // 坏地址不抛错、不带入
  await page.goto('http://notes.test/?clip=%E4%B8%AD%E6%96%87%E6%B2%A1%E6%9C%89&x=1');
  await page.addScriptTag({ content: 'var currentUser = { id: "u1" }; window.__toasts = []; function toast(m) { window.__toasts.push(m); }' });
  await page.addScriptTag({ content: fe('clip-bridge.js') });
  assert.equal(await page.evaluate(() => clipApplyPending()), false, '解不出来的 clip 必须当作没有剪藏');
  assert.deepEqual(await page.evaluate(() => [document.getElementById('qcText') && document.getElementById('qcText').value, window.__toasts, location.search]),
    ['', [], ''], '坏地址：不带入、不提示，但地址栏要清干净');
}

/* 用桩在 vm 里跑 events-selection.js 的 copyNoteShareLink（不依赖浏览器与服务）。 */
async function shareCopyChecks() {
  const src = fe('events-selection.js');
  async function run(getResult) {
    const calls = [];
    const notices = [];
    const ctx = vm.createContext({
      saveEpoch: 0, currentNoteId: 'different',
      noteById: id => ({ id }),
      openListNote: id => { ctx.currentNoteId = id; },
      openShareModal: () => { calls.push('确认公开范围 ' + ctx.currentNoteId); },
      apiFetch: async (url, opt) => {
        calls.push((opt && opt.method) || 'GET');
        return getResult;
      },
      toast: (m) => notices.push(m),
      copyText: async () => true,
      location: { origin: 'https://notes.example' },
    });
    vm.runInContext(src + '\n;globalThis.__copy = copyNoteShareLink;', ctx);
    await vm.runInContext('__copy("n1")', ctx);
    return { calls, notices };
  }
  let r = await run({ shared: true, token: 'T', expiresAt: Date.now() + 86400000, hasPassword: false });
  assert.deepEqual(r.calls, ['GET'], '已分享的笔记：必须只读不建，否则限时分享会被改成永久');
  assert.deepEqual(r.notices, ['分享链接已复制']);
  r = await run({ shared: true, token: 'T', expiresAt: Date.now() - 1000, hasPassword: true });
  assert.deepEqual(r.calls, ['GET']);
  assert.match(r.notices[0], /已过期/, '复制一个已过期的分享必须如实告知');
  r = await run({ shared: false });
  assert.deepEqual(r.calls, ['GET', '确认公开范围 n1'], '首次复制打开目标笔记的既有确认窗口，不能自动创建公开链接');
  assert.deepEqual(r.notices, [], '尚未创建时不提示复制成功');
}

main().then(() => {
  console.log('security-hardening 测试通过');
}, (e) => {
  console.error(e && e.stack || e);
  process.exit(1);
});
