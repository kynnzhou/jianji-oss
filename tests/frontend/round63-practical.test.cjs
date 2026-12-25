'use strict';
/* Round63 前端纯函数与结构守卫：
 *  1. cm6-pure.js codeBlockEnter（围栏代码块回车自动续缩进 + { / : 额外缩进 + 块外返回 null）
 *  2. smart-views.js svSortNotes / svSortLabel（默认序不变 + 更新/创建/标题升降序 + 确定性平手序）
 *  3. update-safety.js updSafetyNoteHtml（四端升级前确认与恢复边界，不虚报自动备份）
 *  4. mcp-safety.js tokenExpiryState / tokenExpiryBadgeHtml（短期令牌剩余天数/已过期/长期兼容）
 *  5. SW v87 预缓存与 300 行文件体量门禁
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { fe } = require('./_fixture.cjs');

test('cm6-pure codeBlockEnter: fenced block auto-indent & guard', () => {
  const ctx = { window: {} };
  ctx.globalThis = ctx;
  vm.runInNewContext(fe('cm6-pure.js'), ctx);
  const { codeBlockEnter } = ctx.window.__jjEditorPure;

  // 普通正文不在代码块内 → null
  assert.equal(codeBlockEnter('普通文本', 4), null);

  // ```js 块内：保持缩进；遇到 { 或 : 多缩进 2 空格
  const doc = '```js\n  const a = {\n    x: 1\n```';
  const inBlockPlain = doc.indexOf('const a');
  assert.equal(codeBlockEnter(doc, inBlockPlain + '  const a'.length).indent, '  ');
  const afterBrace = doc.indexOf('{') + 1;
  assert.equal(codeBlockEnter(doc, afterBrace).indent, '    ');

  // 闭合围栏行本身不续缩进
  const onFence = doc.indexOf('```', 5);
  assert.equal(codeBlockEnter(doc, onFence + 3), null);

  // 闭合围栏之后恢复普通正文
  const afterClose = '```js\n  x = 1\n```\n普通行';
  assert.equal(codeBlockEnter(afterClose, afterClose.length), null);
});

test('smart-views svSortNotes: shared deterministic sorting for board & table', () => {
  const ctx = {
    window: {},
    document: { getElementById: () => null },
    localStorage: { getItem: () => null, setItem: () => {} },
    allNotesSorted: () => [],
  };
  vm.runInNewContext(fe('smart-views.js'), ctx);
  const { svSortNotes, svSortLabel } = ctx;

  const sample = [
    { id: 'n2', title: 'Beta', updatedAt: 200, createdAt: 500 },
    { id: 'n1', title: 'Alpha', updatedAt: 300, createdAt: 100 },
    { id: 'n3', title: 'Gamma', updatedAt: 200, createdAt: 300 },
  ];
  const ids = (arr) => Array.from(arr, n => n.id);

  // default 保持原序
  assert.deepEqual(ids(svSortNotes(sample, { sortBy: 'default' })), ['n2', 'n1', 'n3']);
  assert.equal(svSortLabel({ sortBy: 'default' }), '');

  // updatedAt desc：n1(300) -> n2/n3(200) — 同时间戳按原相对顺序稳定排列
  assert.deepEqual(ids(svSortNotes(sample, { sortBy: 'updatedAt', sortDir: 'desc' })), ['n1', 'n2', 'n3']);
  // updatedAt asc：n2/n3(200) -> n1(300)
  assert.deepEqual(ids(svSortNotes(sample, { sortBy: 'updatedAt', sortDir: 'asc' })), ['n2', 'n3', 'n1']);
  // createdAt desc：n2(500) -> n3(300) -> n1(100)
  assert.deepEqual(ids(svSortNotes(sample, { sortBy: 'createdAt', sortDir: 'desc' })), ['n2', 'n3', 'n1']);
  // title asc：Alpha -> Beta -> Gamma
  assert.deepEqual(ids(svSortNotes(sample, { sortBy: 'title', sortDir: 'asc' })), ['n1', 'n2', 'n3']);
  // title desc：Gamma -> Beta -> Alpha
  assert.deepEqual(ids(svSortNotes(sample, { sortBy: 'title', sortDir: 'desc' })), ['n3', 'n2', 'n1']);
  assert.match(svSortLabel({ sortBy: 'title', sortDir: 'asc' }), /按标题/);
});

test('update-safety: platform-specific backup and recovery boundaries', () => {
  const ctx = { window: {} };
  vm.runInNewContext(fe('update-safety.js'), ctx);
  for (const p of ['windows_setup', 'docker', 'fnos_fpk', 'android_apk']) {
    const html = ctx.updSafetyNoteHtml(p);
    assert.match(html, /upd-safety/);
    assert.match(html, /备份/);
    assert.doesNotMatch(html, /已自动为您备份/);
  }
  assert.match(ctx.updSafetyNoteHtml('docker'), /挂载/);
  assert.match(ctx.updSafetyNoteHtml('fnos_fpk'), /应用中心/);
  assert.match(ctx.updSafetyNoteHtml('android_apk'), /APK/);
});

test('mcp-safety tokenExpiryState & badge html', () => {
  const code = fe('mcp-safety.js');
  const a = code.indexOf('const SAFETY_COPY');
  const b = code.indexOf('function initMcpSafetyText');
  const api = new Function(code.slice(a, b) +
    '\nreturn { tokenExpiryState, tokenExpiryBadgeHtml };')();
  const now = 1_700_000_000_000;
  assert.equal(api.tokenExpiryState({ expiresAt: null }, now).kind, 'permanent');
  assert.equal(api.tokenExpiryBadgeHtml({ expiresAt: null }, now), '');
  assert.equal(api.tokenExpiryState({ expiresAt: now - 1000 }, now).kind, 'expired');
  assert.match(api.tokenExpiryBadgeHtml({ expiresAt: now - 1000 }, now), /已过期/);
  assert.equal(api.tokenExpiryState({ expiresAt: now + 3 * 86400000 }, now).kind, 'soon');
  assert.match(api.tokenExpiryBadgeHtml({ expiresAt: now + 3 * 86400000 }, now), /剩 3 天/);
  assert.equal(api.tokenExpiryState({ expiresAt: now + 30 * 86400000 }, now).kind, 'active');
});

test('SW v88 precache and 300-line ceiling on touched UI modules', () => {
  const sw = fe('sw.js');
  assert.ok(sw.includes('jianji-static-v100'));
  for (const asset of ['/ai-embeddings.js', '/ai-test.js', '/update-safety.js', '/smart-view-editor.js']) {
    assert.ok(sw.includes(`'${asset}'`), `sw.js ASSETS 缺少 ${asset}`);
  }
  for (const file of ['ai-embeddings.js', 'ai-test.js', 'update-safety.js', 'update.js', 'smart-views.js', 'smart-view-editor.js', 'mcp-safety.js', 'ai-exclusion.js']) {
    const lines = fe(file).split(/\r?\n/).length;
    assert.ok(lines <= 300, `${file} 超过 300 行上限（当前 ${lines} 行）`);
  }
});
