'use strict';
/* Round64 前端守卫：令牌笔记本范围选择与徽标、MCP 最近改动一键还原面板（含 409 冲突确认）、
 * 思源/Joplin 导入源入口、SW v88 预缓存与 300 行上限。 */

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { fe, src, buildPage, withPage } = require('./_fixture.cjs');

test('tokenNotebookOptions & tokenNotebookBadgeHtml single-source helpers', () => {
  const ctx = {
    esc: (s) => String(s || ''),
    notebookAiExcluded: (nb) => !!nb.aiHidden,
  };
  vm.createContext(ctx);
  vm.runInContext(fe('mcp-safety.js'), ctx);

  const opts = ctx.tokenNotebookOptions([
    { id: 'nb1', name: 'AI 协作区', aiHidden: false },
    { id: 'nb2', name: '私人财务', aiHidden: true },
    { id: 'nb3', name: '工作笔记' },
  ]);
  assert.deepEqual(JSON.parse(JSON.stringify(opts)), [
    { value: '', label: '全部笔记本' },
    { value: 'nb1', label: '仅限：AI 协作区' },
    { value: 'nb3', label: '仅限：工作笔记' },
  ]);

  assert.equal(ctx.tokenNotebookBadgeHtml({ notebookId: '' }), '');
  assert.match(ctx.tokenNotebookBadgeHtml({ notebookId: 'nb1', notebookName: 'AI 协作区' }), /仅限：AI 协作区/);
  assert.match(ctx.tokenNotebookBadgeHtml({ notebookId: 'nb1', notebookMissing: true }), /原笔记本已删/);
});

test('wiring: script order, SW v88, 300-line ceiling, and SiYuan/Joplin import sources', () => {
  const index = require('./_fixture.cjs').settingsMarkup();
  const sw = fe('sw.js');
  const imp = fe('import.js');
  assert.ok(index.includes('<script src="mcp-write-log.js"></script>'), 'index.html 必须加载 mcp-write-log.js');
  const order = ['users.js', 'mcp-safety.js', 'mcp-write-log.js', 'events-settings.js']
    .map((n) => index.indexOf(`<script src="${n}"></script>`));
  assert.ok(order.every((i) => i > 0) && order.every((v, i) => i === 0 || v > order[i - 1]),
    `mcp-write-log.js 加载顺序错误：${order}`);
  assert.ok(sw.includes("'/mcp-write-log.js'"), 'sw.js 必须预缓存 /mcp-write-log.js');
  assert.ok(sw.includes('jianji-static-v100'), 'sw.js 版本必须同步升级至 v95');
  assert.ok(fe('mcp-write-log.js').split(/\r?\n/).length <= 300, 'mcp-write-log.js 必须不超过 300 行');
  assert.ok(fe('mcp-safety.js').split(/\r?\n/).length <= 300, 'mcp-safety.js 必须不超过 300 行');
  for (const id of ['mcpWriteLogWrap', 'mcpWriteLogList', 'btnMcpLogRefresh']) {
    assert.ok(index.includes(`id="${id}"`), `index.html 缺少 #${id}`);
  }
  assert.ok(index.includes('data-source="siyuan"') && index.includes('data-source="joplin"'),
    '导入中心必须提供思源笔记与 Joplin 来源');
  assert.ok(imp.includes('jex'), 'import.js IMPORT_ACCEPTED 必须放行 .jex');
});

test('real browser: MCP write log render, undo, 409 conflict force undo, and logout clear', async () => {
  const html = buildPage({
    load: ['shared.js', 'mcp-safety.js', 'mcp-write-log.js'],
    init: `
      window.__apiState = { forceTried: false, undone: false };
      window.uiConfirm = async () => true;
      window.toast = () => {};
      window.load = () => {};
      window.relativeTime = () => '刚刚';
      window.__respond = function (rec) {
        if (rec.path.indexOf('/api/tokens/write-log') === 0 && rec.method === 'GET') {
          return {
            ok: true,
            items: [
              { id: 'log1', action: 'replace', actionText: '局部替换', noteId: 'n1', noteTitle: '季度复盘',
                notebookName: 'AI 协作区', tokenName: 'Claude', createdAt: Date.now() - 60000, undoneAt: null },
              { id: 'log2', action: 'create', actionText: '新建笔记', noteId: 'n2', noteTitle: '已撤草稿',
                notebookName: 'AI 协作区', tokenName: 'Claude', createdAt: Date.now() - 120000, undoneAt: Date.now() - 30000 },
            ],
          };
        }
        if (rec.path === '/api/tokens/write-log/log1/undo' && rec.body && rec.body.force === false) {
          const err = new Error('这篇笔记在这之后又被修改过');
          err.status = 409;
          throw err;
        }
        if (rec.path === '/api/tokens/write-log/log1/undo' && rec.body && rec.body.force === true) {
          window.__apiState.forceTried = true;
          window.__apiState.undone = true;
          return { ok: true };
        }
        return { ok: true };
      };
    `,
  });
  await withPage(html, 'round64-safety', async (page) => {
    const res = await page.evaluate(async () => {
      await loadMcpWriteLog();
      const beforeRows = document.querySelectorAll('#mcpWriteLogList .mcp-log-row').length;
      const undoBtn = document.querySelector('#mcpWriteLogList button[data-undo-id="log1"]');
      await undoMcpWrite('log1', undoBtn);
      clearMcpWriteLogUi();
      const afterClear = document.querySelector('#mcpWriteLogList').innerHTML;
      return {
        beforeRows,
        forceTried: window.__apiState.forceTried,
        undone: window.__apiState.undone,
        afterClear,
      };
    });
    assert.equal(res.beforeRows, 2);
    assert.equal(res.forceTried, true, '409 冲突确认后必须发送 force=true 重试还原');
    assert.equal(res.undone, true);
    assert.equal(res.afterClear, '', '登出必须清空改动列表 DOM');
  });
});
