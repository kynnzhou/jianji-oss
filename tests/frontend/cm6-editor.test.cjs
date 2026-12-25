'use strict';

/* Round35 · B1 CM6 编辑器门禁（stub 全局 + msedge 真浏览器，无服务依赖）。
 * 钉住的不变量：
 *  1. 纯函数单源（cm6-pure.js）：任务空格补全 / 列表续写前缀 / 块缩进 / 行起点；
 *  2. 接线：index.html 四模块入列加载、sw v48 预缓存五新资产、style.css 语法层与
 *     --code-tint 令牌、dark.css 深色提亮、render.js 走 JJEd.attach、
 *     smoke 断言走 JJEd 门面（textarea 断言已退役）；
 *  3. 真浏览器行为：vendor bundle 可加载、attach 进 cm6 模式、Live Preview
 *     装饰（标题行/隐藏标记/任务勾选可点）、官方回车续列表、wrapSel、只读视图。
 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { chromium } = require('@playwright/test');

function loadPure() {
  const root = path.resolve(__dirname, '..', '..');
  const src = fs.readFileSync(path.join(root, 'frontend', 'cm6-pure.js'), 'utf8');
  const sandbox = { window: {} };
  vm.runInNewContext(src, sandbox);
  return sandbox.window.__jjEditorPure;
}

function fixtureHtml(bundleUrl, sharedJs, pureJs, liveJs, taJs, editorJs) {
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><style>
    .jj-hide { display: none; }
    .jj-task.done::after { content: 'v'; }
  </style></head><body>
    <div id="edMount"></div>
    <div id="roBox"></div>
    <script>let state = { notes: [{ title: '已存在', content: '# 概览\\n\\n## 备份' }] };</script>
    <script>window.measureCaretXY = function (ta, pos) {
      var r = ta.getBoundingClientRect();
      return { x: r.left + 4, y: r.top + 20 };
    };</script>
    <script>${sharedJs}</script>
    <script src="${bundleUrl}"></script>
    <script>${pureJs}</script>
    <script>${liveJs}</script>
    <script>${taJs}</script>
    <script>${editorJs}</script>
    <script>
      window.__attach = function (doc) {
        return new Promise((resolve) => {
          JJEd.attach(document.getElementById('edMount'), {
            doc: doc || '',
            placeholder: 'test',
            onChange: function () { window.__changed = (window.__changed || 0) + 1; },
            onMounted: function () { setTimeout(resolve, 50); },
          });
        });
      };
    </script>
  </body></html>`;
}

async function main() {
  const root = path.resolve(__dirname, '..', '..');
  const fe = (f) => fs.readFileSync(path.join(root, 'frontend', f), 'utf8');

  // ---- 1) 纯函数单源 ----
  const P = loadPure();
  assert.equal(P.taskSpaceRep('[x]'), '- [x] ', '任务补全：[x]+空格 → 标准任务');
  assert.equal(P.taskSpaceRep('[]'), '- [ ] ', '任务补全：[] 归一为 [ ]');
  assert.equal(P.taskSpaceRep('xx'), null, '任务补全：非任务行首不触发');
  assert.equal(P.listContPrefix('- 项目'), '- ', '列表续写：无序');
  assert.equal(P.listContPrefix('3. 第三'), '4. ', '列表续写：有序自增');
  assert.equal(P.listContPrefix('- [x] 完成项'), '- [ ] ', '列表续写：任务续行复位为未完成');
  assert.equal(P.listContPrefix('普通文本'), null, '列表续写：非列表行普通换行');
  assert.equal(P.listContPrefix('- '), '', '列表续写：空列表项退出（清前缀）');
  assert.equal(P.indentBlock('a\nb', false), '  a\n  b', '块缩进');
  assert.equal(P.indentBlock('  a\nb', true), 'a\nb', '块反缩进');
  assert.equal(P.lineStartOf('ab\ncd', 4), 3, '行起点');

  // ---- 2) 接线断言 ----
  const bundlePath = path.join(root, 'frontend', 'vendor', 'cm6', 'cm6.bundle.js');
  assert.ok(fs.existsSync(bundlePath), 'vendor/cm6/cm6.bundle.js 必须入库提交');
  const bundle = fs.readFileSync(bundlePath, 'utf8');
  assert.ok(bundle.includes('JJCM6Lib'), 'bundle 必须暴露 JJCM6Lib 全局');
  assert.ok(bundle.includes('insertNewlineContinueMarkup'), 'bundle 必须含官方回车续列表命令');
  assert.ok(fs.statSync(bundlePath).size < 900 * 1024, 'bundle 体积异常膨胀（>900KB），检查导出面');

  const indexHtml = fe('index.html');
  for (const f of ['cm6-pure.js', 'cm6-live.js', 'cm6-ta.js', 'cm6-editor.js'])
    assert.ok(indexHtml.includes(`<script src="${f}"></script>`), `index.html 必须入列加载 ${f}`);
  const sw = fe('sw.js');
  assert.ok(sw.includes('jianji-static-v100'), '资产改动必须升 SW 缓存版本（此钉随每次 SW bump 同步更新）');
  for (const a of ["'/cm6-pure.js'", "'/cm6-live.js'", "'/cm6-ta.js'", "'/cm6-editor.js'", "'/vendor/cm6/cm6.bundle.js'"])
    assert.ok(sw.includes(a), `sw.js 预缓存必须含 ${a}`);
  const styleCss = fe('style.css');
  for (const cls of ['jj-hd1', 'jj-codeblock', 'jj-task', 'jj-hide', 'jj-wikilink'])
    assert.ok(styleCss.includes(cls), `style.css 必须有语法层 ${cls}`);
  assert.ok(styleCss.includes('--code-tint: #d6336c'), 'style.css :root 必须有 --code-tint 浅色令牌');
  assert.ok(!styleCss.includes('#d6336c;\n') || styleCss.match(/#d6336c/g).length === 1, '行内代码硬编码必须令牌化收口');
  const darkCss = fe('dark.css');
  assert.equal((darkCss.match(/--code-tint: #ff7eb0/g) || []).length, 2, 'dark.css 两个暗色块都必须提亮 --code-tint');
  const renderJs = fe('render.js');
  assert.ok(renderJs.includes('JJEd.attach('), 'render.js 必须走 JJEd.attach 挂载');
  assert.ok(!renderJs.includes('id="noteEditor"'), 'render.js 不得再静态拼 textarea（宿主 id 由门面挂）');
  assert.ok(!fe('events-editfmt.js').includes('document.execCommand'), 'events-editfmt.js 不得再直写 DOM（写入收编后端）');
  const smoke = fs.readFileSync(path.join(root, 'tests', 'e2e', 'smoke.test.cjs'), 'utf8');
  assert.ok(smoke.includes('JJEd.getText()'), 'smoke 编辑器断言必须走 JJEd 门面');
  assert.ok(!smoke.includes("toHaveValue(/端到端速记内容/)"), 'smoke 不得再用 textarea toHaveValue 断言');

  // ---- 3) 真浏览器行为（msedge，无服务） ----
  const tmp = path.join(os.tmpdir(), `cm6-editor-${process.pid}-${Date.now()}.html`);
  const bundleUrl = 'file:///' + bundlePath.replace(/\\/g, '/');
  fs.writeFileSync(tmp, fixtureHtml(bundleUrl, fe('shared.js') + '\n' + fe('wikilinks.js'), fe('cm6-pure.js'), fe('cm6-live.js'), fe('cm6-ta.js'), fe('cm6-editor.js')));

  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    const page = await browser.newPage();
    await page.goto('file:///' + tmp.replace(/\\/g, '/'));
    const libOk = await page.evaluate(() => !!window.JJCM6Lib && !!window.JJEd);
    assert.ok(libOk, 'bundle 与门面必须都就位');

    await page.evaluate(() => window.__attach('# 甲标题\n\n- [x] 已完成\n- 待办\n\n看 **加粗** 和 `代码` 与 [[已存在]] [[已存在#备份|看备份]] [[不存在]]'));
    await page.waitForFunction(() => JJEd.mode() === 'cm6', null, { timeout: 10000 });
    const doc0 = await page.evaluate(() => JJEd.getText());
    assert.ok(doc0.includes('# 甲标题'), 'CM6 文档内容就位');

    // Live Preview：标题行类 + 隐藏标记 + 任务勾选框 + 内链着色
    await page.waitForFunction(() => document.querySelectorAll('#noteEditor .cm-line').length > 3);
    const deco = await page.evaluate(() => ({
      hd: !!document.querySelector('#noteEditor .cm-line.jj-hd1'),
      hidden: document.querySelectorAll('#noteEditor .jj-hide').length,
      task: !!document.querySelector('#noteEditor .jj-task.done'),
      wl: document.querySelectorAll('#noteEditor .jj-wikilink').length,
      wlMissing: document.querySelectorAll('#noteEditor .jj-wikilink-missing').length,
    }));
    assert.ok(deco.hd, '标题行必须有 jj-hd1 装饰');
    assert.ok(deco.hidden > 0, '非光标行的 Markdown 标记必须隐藏');
    assert.ok(deco.task, '已完成任务必须渲染可点勾选框');
    assert.equal(deco.wl, 2, '已存在标题的普通链接和章节别名都必须判为已连接');
    assert.equal(deco.wlMissing, 1, '不存在的 wikilink 必须标 missing');

    // 官方命令：回车续列表（光标放在「- 待办」行末）
    await page.evaluate(() => {
      JJEd.focus();
      const lb = JJEd.lineBounds(3); // 0:# 甲标题 1:空 2:- [x] 已完成 3:- 待办
      JJEd.setSel(lb.end, lb.end);
    });
    await page.keyboard.press('Enter');
    const doc1 = await page.evaluate(() => JJEd.getText());
    assert.ok(/- 待办\n- \n/.test(doc1), `回车必须续列表（实际：${JSON.stringify(doc1.slice(10, 24))}）`);

    // 门面写路径：wrapSel + onChange 触发
    await page.evaluate(() => { window.__changed = 0; JJEd.setSel(0, 4); JJEd.wrapSel('**', '**'); });
    const doc2 = await page.evaluate(() => ({ t: JJEd.getText().slice(0, 8), c: window.__changed }));
    assert.ok(doc2.t.startsWith('**# 甲'), `wrapSel 必须包裹选区（实际 ${JSON.stringify(doc2.t)}）`);
    assert.ok(doc2.c >= 1, '门面写入必须触发 onChange');

    // 任务勾选框点击 → 源码翻转
    const before = await page.evaluate(() => JJEd.getText().includes('[x] 已完成'));
    await page.click('#noteEditor .jj-task.done');
    const after = await page.evaluate(() => JJEd.getText().includes('[ ] 已完成'));
    assert.ok(before && after, '点击勾选框必须翻转源码任务标记');

    // 只读视图（历史版本弹窗）
    await page.evaluate(() => JJEd.mountReadonly(document.getElementById('roBox'), '# 版本标题\n\n正文 `code`'));
    const ro = await page.evaluate(() => ({
      hd: !!document.querySelector('#roBox .cm-line.jj-hd1'),
      editable: document.querySelector('#roBox .cm-content').getAttribute('contenteditable'),
    }));
    assert.ok(ro.hd, '只读视图必须有标题装饰');
    assert.equal(ro.editable, 'false', '只读视图必须不可编辑');

    // ta 后备 caretRect 必须返回门面形状 {top,bottom,left}（复核 P1 回归钉：
    // 曾直接透传 measureCaretXY 的 {x,y}，降级模式下浮动格式条/标签补全定位 NaN）
    const taShape = await page.evaluate(() => {
      const host = document.createElement('div');
      document.body.appendChild(host);
      const b = window.__jjTaBackend();
      b.mount(host, { doc: 'abc\ndef', onChange() {}, onMounted() {} });
      const r = b.caretRect(0);
      b.destroy();
      host.remove();
      return r;
    });
    assert.ok(taShape && [taShape.top, taShape.bottom, taShape.left].every(Number.isFinite),
      `ta 后备 caretRect 必须返回 {top,bottom,left} 数值（实际 ${JSON.stringify(taShape)}）`);

    console.log('CM6_EDITOR_OK');
  } finally {
    await browser.close();
    fs.rmSync(tmp, { force: true });
  }
}

main().catch((e) => { console.error(e && e.message ? e.message : e); process.exit(1); });
