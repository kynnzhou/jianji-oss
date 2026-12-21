'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..', '..');
const FE = path.join(ROOT, 'frontend');
const fe = (f) => fs.readFileSync(path.join(FE, f), 'utf8');

test('拼音首字母速搜与中英标点纯函数接线、SW 预缓存与 300 行上限守卫', () => {
  const index = fe('index.html');
  const sw = fe('sw.js');
  assert.ok(index.includes('<script src="pinyin.js"></script>'), 'index.html 必须加载 pinyin.js');
  assert.ok(index.includes('<script src="punctuation.js"></script>'), 'index.html 必须加载 punctuation.js');
  assert.ok(sw.includes("'/pinyin.js'"), 'sw.js 必须预缓存 /pinyin.js');
  assert.ok(sw.includes("'/punctuation.js'"), 'sw.js 必须预缓存 /punctuation.js');
  assert.ok(fe('pinyin.js').split(/\r?\n/).length <= 300, 'pinyin.js 不得超过 300 行');
  assert.ok(fe('punctuation.js').split(/\r?\n/).length <= 300, 'punctuation.js 不得超过 300 行');
});

test('pinyinInitials / pinyinMatch 与 noteMatchesTerms 拼音首字母速搜', () => {
  const ctx = { Intl, window: {}, noteTags: (n) => n.tags || [] };
  vm.createContext(ctx);
  vm.runInContext(fe('pinyin.js'), ctx, { filename: 'frontend/pinyin.js' });
  vm.runInContext(fe('core.js'), ctx, { filename: 'frontend/core.js' });

  assert.equal(ctx.pinyinInitials('简记周报'), 'jjzb');
  assert.equal(ctx.pinyinInitials('备份方案'), 'bffa');
  assert.equal(ctx.pinyinMatch('简记周报', 'jj'), true);
  assert.equal(ctx.pinyinMatch('简记周报', 'zb'), true);
  assert.equal(ctx.pinyinMatch('简记周报', 'bf'), false);
  assert.equal(ctx.pinyinMatch('纯中文标题', 'abc'), false);

  const note = { title: '简记备份方案', content: '飞牛系统部署', tags: ['开发文档'] };
  assert.equal(ctx.noteMatchesTerms(note, ['jj'], 'title'), true);
  assert.equal(ctx.noteMatchesTerms(note, ['bf'], 'title'), true);
  assert.equal(ctx.noteMatchesTerms(note, ['fn'], 'body'), true);
  assert.equal(ctx.noteMatchesTerms(note, ['kf'], 'tag'), true);
  assert.equal(ctx.noteMatchesTerms(note, ['jj', 'fn'], 'all'), true);
  assert.equal(ctx.noteMatchesTerms(note, ['jj', 'wx'], 'all'), false);
});

test('convertPunctuation 中英互转并保护代码块、行内代码、链接、URL、小数与千分位', () => {
  const ctx = {};
  vm.createContext(ctx);
  vm.runInContext(fe('punctuation.js'), ctx, { filename: 'frontend/punctuation.js' });

  const md = [
    '你好，世界！（测试）：【重点】《指南》',
    '版本号 v1.0.49，圆周率 3.14，人数 1,000，比例 8:30。',
    '访问 https://example.com/a?x=1&y=2 和 [简记](https://a.com/1,2)。',
    '行内 `a，b（c）` 不改。',
    '```python',
    'print("你好，世界")',
    '```',
  ].join('\n');

  const toEn = ctx.convertPunctuation(md, 'to-en');
  assert.ok(toEn.includes('你好,世界!(测试):[重点]<指南>'));
  assert.ok(toEn.includes('v1.0.49,圆周率 3.14,人数 1,000,比例 8:30.'));
  assert.ok(toEn.includes('https://example.com/a?x=1&y=2'));
  assert.ok(toEn.includes('[简记](https://a.com/1,2)'));
  assert.ok(toEn.includes('`a，b（c）`'));
  assert.ok(toEn.includes('print("你好，世界")'));

  const zhSrc = '第一句,很好!看 3.14 和 v1.0.49 以及 1,000, 比例 8:30.\n'
    + '参考 [简记](https://a.com/a,b) 和 `foo,bar(1)`\n'
    + '```\ncall(1,2)\n```';
  const toZh = ctx.convertPunctuation(zhSrc, 'to-zh');
  assert.ok(toZh.includes('第一句，很好！看 3.14 和 v1.0.49 以及 1,000， 比例 8:30。'));
  assert.ok(toZh.includes('[简记](https://a.com/a,b)'));
  assert.ok(toZh.includes('`foo,bar(1)`'));
  assert.ok(toZh.includes('call(1,2)'));
});
