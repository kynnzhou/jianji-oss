'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..', '..');
const FE = path.join(ROOT, 'frontend');
const fe = (f) => fs.readFileSync(path.join(FE, f), 'utf8');

const pasteTable = require(path.join(FE, 'paste-table.js'));
const urlState = require(path.join(FE, 'url-state.js'));

test('接线与 300 行上限守卫（index.html / sw.js / events-editor.js / users.js）', () => {
  const index = fe('index.html');
  const sw = fe('sw.js');
  assert.ok(index.includes('<script src="paste-table.js"></script>'), 'index.html 必须挂载 paste-table.js');
  assert.ok(index.includes('<script src="url-state.js"></script>'), 'index.html 必须挂载 url-state.js');
  assert.ok(
    index.indexOf('<script src="paste-table.js"></script>') < index.indexOf('<script src="events-editor.js"></script>'),
    'paste-table.js 必须在 events-editor.js 之前加载'
  );
  assert.ok(
    index.indexOf('<script src="url-state.js"></script>') < index.indexOf('<script src="events.js"></script>'),
    'url-state.js 必须在 events.js 之前加载'
  );
  assert.ok(sw.includes("'/paste-table.js'") && sw.includes("'/url-state.js'"), 'sw.js 必须预缓存新模块');
  assert.ok(sw.includes('jianji-static-v100'), 'sw.js 版本必须同步升级至 v95');
  assert.ok(pasteTable && fe('paste-table.js').split(/\r?\n/).length <= 300, 'paste-table.js 不得超过 300 行');
  assert.ok(fe('url-state.js').split(/\r?\n/).length <= 300, 'url-state.js 不得超过 300 行');
  assert.ok(fe('events-editor.js').includes('handleEditorTablePaste(e)'), 'events-editor.js 必须接入表格粘贴');
  assert.ok(fe('users.js').includes('urlSyncApply()') && fe('users.js').includes('urlSyncClear()'), 'users.js 必须接入登录应用与登出清理');
});

test('paste-table: cleanTableCell / formatMarkdownTable / TSV / 代码块保护 / 单格不转', () => {
  assert.equal(pasteTable.cleanTableCell('  A\u00a0|B  \n  C  '), 'A \\|B<br>C');
  assert.equal(pasteTable.cleanTableCell('  <br>  '), '');

  // 1×1 单格不转表格
  const singleCellHtml = '<table><tbody><tr><td>只有一个单元格</td></tr></tbody></table>';
  const mockDoc = {
    querySelector: () => ({
      querySelectorAll: () => [{
        closest: () => mockTable,
        children: [{
          tagName: 'TD',
          nodeType: 1,
          closest: () => mockTable,
          getAttribute: () => '1',
          childNodes: [{ nodeType: 3, nodeValue: '只有一个单元格' }],
        }],
      }],
    }),
  };
  const mockTable = mockDoc.querySelector();
  const MockParser = function () { this.parseFromString = () => mockDoc; };
  assert.equal(pasteTable.parseHtmlTable(singleCellHtml, MockParser), null, '单格 Excel 复制不得误转成 1×1 表格');

  // TSV 兜底：2×2 转表格；单行 a\tb 不转
  assert.equal(pasteTable.parseTsvTable('列1\t列2'), null);
  const tsvRows = pasteTable.parseTsvTable('姓名\t部门\n张三\t研发\n李四\t产品\n\n');
  assert.deepEqual(tsvRows, [
    ['姓名', '部门'],
    ['张三', '研发'],
    ['李四', '产品'],
  ]);
  const md = pasteTable.formatMarkdownTable(tsvRows);
  assert.equal(md, '| 姓名 | 部门 |\n| --- | --- |\n| 张三 | 研发 |\n| 李四 | 产品 |');

  // 光标在行中时自动前后加空行；在代码块内跳过转换
  const mid = pasteTable.buildTablePastePayload(tsvRows, '前文后文', { start: 2, end: 2 });
  assert.equal(mid.text, '\n\n' + md + '\n\n');
  assert.equal(mid.rows, 3);
  assert.equal(mid.cols, 2);

  const inCode = pasteTable.buildTablePastePayload(tsvRows, '```js\nconst x = 1;\n', { start: 19, end: 19 });
  assert.equal(inCode, null, '代码块内不得把 Tab 分隔文本转成 Markdown 表格');
});

test('paste-table: 真实 DOMParser 解析 Excel/WPS HTML（含 colspan/rowspan、空尾行列、<br>、|）', async () => {
  let chromium;
  try { ({ chromium } = require('playwright')); } catch { return; }
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    const page = await browser.newPage();
    await page.addScriptTag({ content: fe('paste-table.js') });
    const result = await page.evaluate(() => {
      const excelHtml = `
        <html><body><!--StartFragment-->
        <table>
          <tr><th rowspan="2">分组</th><th colspan="2">指标</th></tr>
          <tr><th>数量</th><th>备注</th></tr>
          <tr><td>A|1</td><td>42</td><td>第一行<br>第二行&nbsp;补充</td></tr>
          <tr><td></td><td></td><td><br></td></tr>
        </table>
        <!--EndFragment--></body></html>`;
      const rows = parseHtmlTable(excelHtml);
      const single = parseHtmlTable('<table><tr><td>solo</td></tr></table>');
      const hugeRows = Array.from({ length: 505 }, (_, i) => `<tr><td>${i}</td><td>x</td></tr>`).join('');
      const huge = parseHtmlTable('<table>' + hugeRows + '</table>');
      return { rows, single, huge };
    });
    assert.equal(result.single, null);
    assert.equal(result.huge, null);
    assert.deepEqual(result.rows, [
      ['分组', '指标', ''],
      ['', '数量', '备注'],
      ['A\\|1', '42', '第一行<br>第二行 补充'],
    ]);
  } finally {
    await browser.close();
  }
});

test('url-state: 解析与构造 hash、未登录不写、保留 ?clip=/?invite=、登出清理', () => {
  assert.deepEqual(urlState.urlParseHash(''), { kind: 'home', value: '' });
  assert.deepEqual(urlState.urlParseHash('#note=n_123'), { kind: 'note', value: 'n_123' });
  assert.deepEqual(urlState.urlParseHash('#nb=nb%202'), { kind: 'nb', value: 'nb 2' });
  assert.deepEqual(urlState.urlParseHash('#tag=%E5%B7%A5%E4%BD%9C'), { kind: 'tag', value: '工作' });
  assert.deepEqual(urlState.urlParseHash('#view=sv_9'), { kind: 'view', value: 'sv_9' });
  assert.deepEqual(urlState.urlParseHash('#all'), { kind: 'all', value: '' });

  const baseEnv = {
    currentUser: { id: 'u1' },
    svActiveId: null,
    currentNoteId: 'n1',
    noteById: (id) => (id === 'n1' ? { id: 'n1', notebookId: 'nb2' } : null),
    activeTag: null,
    showAllNotes: false,
    currentNotebookId: 'nb2',
    notebooks: [{ id: 'nb1' }, { id: 'nb2' }],
    svById: (id) => (id === 'sv1' ? { id: 'sv1' } : null),
  };
  assert.equal(urlState.urlBuildHash(baseEnv), '#note=n1');
  assert.equal(urlState.urlBuildHash({ ...baseEnv, currentNoteId: null }), '#nb=nb2');
  assert.equal(urlState.urlBuildHash({ ...baseEnv, currentNoteId: null, currentNotebookId: 'nb1' }), '');
  assert.equal(urlState.urlBuildHash({ ...baseEnv, currentNoteId: null, activeTag: '工作' }), '#tag=%E5%B7%A5%E4%BD%9C');
  assert.equal(urlState.urlBuildHash({ ...baseEnv, currentNoteId: null, showAllNotes: true }), '#all');
  assert.equal(urlState.urlBuildHash({ ...baseEnv, svActiveId: 'sv1' }), '#view=sv1');
  assert.equal(urlState.urlBuildHash({ ...baseEnv, currentUser: null }), '', '未登录态绝不泄露笔记或标签到 URL');
});

test('url-state: 浏览器历史 push/replace、刷新恢复、前进后退不重复入栈与保留查询串', () => {
  const historyLog = [];
  const listeners = {};
  let curHash = '';
  const curSearch = '?clip=title&url=https%3A%2F%2Fexample.com';
  const fakeWindow = {
    history: {
      pushState(_s, _t, url) {
        const u = new URL(url, 'http://localhost');
        assert.equal(u.search, curSearch, 'pushState 必须保留原 search 参数');
        curHash = u.hash;
        historyLog.push({ op: 'push', url });
      },
      replaceState(_s, _t, url) {
        const u = new URL(url, 'http://localhost');
        assert.equal(u.search, curSearch, 'replaceState 必须保留原 search 参数');
        curHash = u.hash;
        historyLog.push({ op: 'replace', url });
      },
    },
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
  };
  const ctx = {
    window: fakeWindow,
    location: { pathname: '/', search: curSearch, get hash() { return curHash; } },
    URL,
    encodeURIComponent,
    decodeURIComponent,
    currentUser: { id: 'u1' },
    state: { notebooks: [{ id: 'nb1' }, { id: 'nb2' }] },
    currentNotebookId: 'nb1',
    currentNoteId: null,
    activeTag: null,
    showAllNotes: false,
    svActiveId: null,
    smartViews: [{ id: 'sv1', name: '本周' }],
    noteById(id) { return id === 'nA' || id === 'nB' ? { id, notebookId: 'nb1' } : null; },
    notebookById(id) { return id === 'nb1' || id === 'nb2' ? { id } : null; },
    svById(id) { return id === 'sv1' ? { id: 'sv1' } : null; },
    openNote(id) { ctx.currentNoteId = id; ctx.urlSyncPush(); },
    svOpen(id) { ctx.svActiveId = id; ctx.urlSyncPush(); },
    svClose() { ctx.svActiveId = null; ctx.urlSyncPush(); },
    renderAll() { ctx.urlSyncAfterRender(); },
    resetSearch() {},
    toast() {},
  };
  vm.createContext(ctx);
  vm.runInContext(fe('url-state.js'), ctx);
  ctx.urlSync = ctx;

  ctx.initUrlStateBindings();

  // 1) 打开笔记 A → push #note=nA；打开笔记 B → push #note=nB
  ctx.openNote('nA');
  ctx.openNote('nB');
  assert.equal(curHash, '#note=nB');
  assert.equal(historyLog.filter((x) => x.op === 'push').length, 2);

  // 2) 模拟 F5 刷新恢复：urlSyncApply 不新增 push，恢复 currentNoteId='nB'
  ctx.currentNoteId = null;
  ctx.urlSyncApply();
  assert.equal(ctx.currentNoteId, 'nB');
  assert.equal(historyLog.filter((x) => x.op === 'push').length, 2);

  // 3) 模拟点击浏览器后退回到 #note=nA：popstate 恢复 A 且不触发额外 push
  curHash = '#note=nA';
  ctx.currentNoteId = 'nB';
  listeners.popstate.forEach((fn) => fn());
  assert.equal(ctx.currentNoteId, 'nA');
  assert.equal(historyLog.filter((x) => x.op === 'push').length, 2, 'popstate 恢复不得产生重复 push');

  // 4) 标记 push + renderAll（如切换笔记本/新建笔记）走 pushState
  ctx.currentNoteId = null;
  ctx.currentNotebookId = 'nb2';
  ctx.urlSyncMarkPush();
  ctx.renderAll();
  assert.equal(curHash, '#nb=nb2');
  assert.equal(historyLog.filter((x) => x.op === 'push').length, 3);

  // 5) 登出清理 hash，保留 ?clip= 查询串，且再 renderAll 不写回任何 hash
  ctx.urlSyncClear();
  assert.equal(curHash, '');
  assert.equal(historyLog[historyLog.length - 1].url, '/' + curSearch);
  ctx.currentUser = null;
  ctx.renderAll();
  assert.equal(curHash, '');
});
