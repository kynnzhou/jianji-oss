'use strict';

/* Round52 守卫（纯 Node + 真实浏览器）：搜索多个词——用空格分开的每个词都要出现，列表里每个词各亮各的。
 * 钉住的不变量：
 *  1. 拆词只有一处（core.js searchTerms）：本地即时过滤、列表高亮、正文内高亮都从它取词；
 *     前端别处不得再各自按整串匹配（render.js 旧的 includes(q) 写法不得复活）；
 *  2. 本地即时过滤（noteMatchesTerms）与服务端同口径：每个词都要出现，一个词在标题 / 正文 / 标签
 *     （含行内标签）任一处即可；限定范围时只看那一处；
 *  3. 高亮按词亮（不分大小写、正则特殊字符按字面、长词优先），没有词时不高亮；正文内代码块不标；
 *  4. 安卓搜索结果卡同一口径（search_terms.dart）；
 *  5. 服务端 _search_notes_db 逐词匹配的接线在场（行为测试在 backend/tests/test_api.py）。 */

const assert = require('node:assert/strict');
const { fe, src, fnSource, buildPage, withPage } = require('./_fixture.cjs');

function wiringChecks() {
  const core = fe('core.js'), render = fe('render.js') + fe('note-preview.js');
  const all = ['shared.js', 'core.js', 'store.js', 'note-preview.js', 'render.js', 'events-list.js', 'events-selection.js',
    'events-panels.js', 'events-status.js', 'events-toolbar.js', 'events-settings.js', 'events-modals.js',
    'history.js', 'history-diff.js', 'ai-exclusion.js', 'ai-instructions.js'].map(fe).join('\n');
  for (const name of ['searchTerms', 'searchTermsRegExp', 'noteMatchesTerms']) {
    assert.equal((all.match(new RegExp('function ' + name + '\\(', 'g')) || []).length, 1, name + ' 只能定义一处（单一数据源）');
    assert.ok(core.includes('function ' + name + '('), name + ' 定义在 core.js');
  }
  // 本地即时过滤 / 列表高亮 / 正文内高亮：三处都从 searchTerms 取词
  assert.match(render, /const terms = searchTerms\(searchQuery\);\n\s*if \(terms\.length\) notes = notes\.filter\(n => noteMatchesTerms\(n, terms, searchScope\)\);/,
    '本地即时过滤必须按词匹配');
  assert.match(render, /function hl\(q, s\) \{[\s\S]*?searchTermsRegExp\(searchTerms\(q\)\)/, '列表高亮必须按词亮');
  assert.match(render, /function applySearchHighlights\(\) \{[\s\S]*?searchTermsRegExp\(searchTerms\(searchHLQuery\)\)/, '正文内高亮必须按词亮');
  // 旧的整串匹配写法不得复活
  assert.ok(!render.includes(".toLowerCase().includes(q)"), 'render.js 不得再按整串 includes(q) 过滤或找文本节点');
  assert.ok(!render.includes("const t = String(q || '').trim();"), 'hl 不得再拿整串当正则');
  // 长词优先 + 没有词返回 null（调用方按「不高亮」处理）
  assert.match(core, /sort\(\(a, b\) => b\.length - a\.length\)/);
  assert.match(core, /parts\.length \? new RegExp\(parts\.join\('\|'\), 'gi'\) : null/);
  // 安卓：搜索结果卡的高亮走 search_terms.dart
  const dart = src('mobile/lib/core/search_terms.dart'), screen = src('mobile/lib/features/search/search_screen.dart');
  for (const name of ['searchTerms', 'searchTermsPattern', 'splitBySearchTerms']) assert.ok(dart.includes(name + '('), 'search_terms.dart 缺 ' + name);
  assert.ok(screen.includes('splitBySearchTerms(hit.snippet, searchTermsPattern(query))'), '安卓搜索结果卡必须按词高亮');
  assert.ok(!screen.includes('indexOf(q)'), '安卓不得再按整串找');
  assert.match(dart, /caseSensitive: false/, '安卓高亮不分大小写（与服务端 LIKE 一致）');
  // 服务端：多个词逐词 LIKE、词间 AND；单个词才走全文索引
  const py = src('backend/main.py');
  assert.match(py, /terms = _search_terms\(q\)\n\s*multi = len\(terms\) > 1/);
  assert.match(py, /match = None if multi else _fts_match_expr\(q\)/, '多词不走 FTS（bigram 会把空白两边的字连起来切）');
  assert.match(py, /cond = " AND "\.join\(f"\(\{field_sql\}\)" for _ in terms\)/, '逐词 AND');
  assert.ok(py.includes('ocr_cond = " AND ".join(["ocr_text LIKE ? ESCAPE \'\\\\\'"] * len(terms))'), '识别文字同口径');
}

/* 纯函数部分：把真实的三个函数（连同它们依赖的 noteTags / inlineTagsOf）截出来在 Node 里跑 */
function pureChecks() {
  const coreCode = fnSource('frontend/core.js', 'function searchTerms(q) {', '(function () {');
  const tagRe = src('frontend/store.js').match(/const INLINE_TAG_RE = .*;/)[0];
  const tagFns = fnSource('frontend/store.js', 'function inlineTagsOf(content) {', '// 从正文中移除一个完全匹配的行内 #标签')
    + fnSource('frontend/store.js', 'function noteTags(note) {', '// 标签筛选命中');
  const api = new Function(coreCode + '\n' + tagRe + '\n' + tagFns
    + '\nreturn { searchTerms, searchTermsRegExp, noteMatchesTerms };')();
  const { searchTerms, searchTermsRegExp, noteMatchesTerms } = api;

  assert.deepEqual(searchTerms('  项目   预算 '), ['项目', '预算']);
  assert.deepEqual(searchTerms('项目'), ['项目']);
  assert.deepEqual(searchTerms(''), []);
  assert.deepEqual(searchTerms('   '), []);
  assert.deepEqual(searchTerms(null), []);

  const n = (id, title, content, tags) => ({ id, title, content, tags });
  const notes = [
    n('a', '项目计划', '下季度的预算明细', []),     // 两个词分在标题和正文
    n('b', '杂记', '项目的预算还没批', []),         // 两个词都在正文、中间隔着字
    n('c', '项目清单', '只有项目没有钱', []),       // 缺「预算」
    n('d', '备忘', '正文里没有那两个字', ['预算']),  // 缺「项目」
    n('e', '项目进展', '顺利推进', ['预算']),        // 一个词在标题、另一个只在标签
    n('i', '纪要', '今天 #工作 安排如下 #工作/周', []),  // 行内标签
    n('j', 'Api 接口说明', '正文', []),                 // 英文不分大小写
  ];
  const ids = (q, scope) => notes.filter((x) => noteMatchesTerms(x, searchTerms(q), scope)).map((x) => x.id);
  assert.deepEqual(ids('项目 预算', 'all'), ['a', 'b', 'e'], '每个词都要出现；标题 / 正文 / 标签任一处即可');
  assert.deepEqual(ids('API 接口', 'all'), ['j'], '英文不分大小写（与服务端 LIKE 一致）');
  assert.deepEqual(ids('项目', 'all'), ['a', 'b', 'c', 'e'], '单个词：与原先的整串过滤结果一致');
  assert.deepEqual(ids('项目 预算 计划', 'all'), ['a'], '三个词');
  assert.deepEqual(ids('项目 预算', 'title'), [], '标题范围：两个词都要在标题里');
  assert.deepEqual(ids('项目 预算', 'body'), ['b'], '正文范围');
  assert.deepEqual(ids('项目 预算', 'tag'), [], '标签范围：没有笔记的标签同时含两个词');
  assert.deepEqual(ids('工作 周', 'tag'), ['i'], '行内标签也算标签');
  assert.deepEqual(ids('  项目  预算 ', 'all'), ['a', 'b', 'e'], '首尾与多余空白不算词');
  assert.deepEqual(ids('', 'all'), ['a', 'b', 'c', 'd', 'e', 'i', 'j'], '没有词 = 不过滤');
  assert.equal(noteMatchesTerms(notes[0], [], 'all'), true);

  const re = searchTermsRegExp(['项目', '项目计划']);
  assert.deepEqual('这是项目计划书'.match(re), ['项目计划'], '长词优先：「项目」不会把「项目计划」只亮一半');
  assert.equal('axb a.b'.match(searchTermsRegExp(['a.b'])).length, 1, '正则特殊字符按字面');
  assert.deepEqual('PROGRESS 项目'.match(searchTermsRegExp(['progress', '项目'])), ['PROGRESS', '项目'], '不分大小写');
  assert.equal(searchTermsRegExp([]), null, '没有词 → null');
}

/* 真实浏览器：整份加载 shared.js / core.js / render.js，验 hl 与 applySearchHighlights（真实 DOM、真实高亮节点）。
 * 夹具页的 init 跑在 <head> 里，body 还不存在——正文容器等 DOMContentLoaded 再放。 */
function setup() {
  document.addEventListener('DOMContentLoaded', () => {
    document.body.insertAdjacentHTML('beforeend',
      '<div id="editorBody"><div class="preview-inner">'
      + '<p>项目的安排</p><p>预算在这里 <code>项目</code></p><p>完全无关的一段</p>'
      + '</div></div><div id="pvJump" hidden><span class="pv-jump-count"></span></div>');
  });
}
const init = '(' + setup.toString() + ')();';

async function browserChecks() {
  await withPage(buildPage({ load: ['shared.js', 'core.js', 'note-preview.js', 'render.js'], init, bare: true }), 'search-terms', async (page) => {
    await page.waitForFunction(() => typeof hl === 'function' && typeof applySearchHighlights === 'function');
    const out = await page.evaluate(() => ({
      multi: hl('项目 预算', '项目的预算 & 计划'),
      one: hl('项目', '项目计划'),
      spaced: hl('  项目   预算  ', '项目的预算 & 计划'),
      upper: hl('PROGRESS', 'progress 顺利'),
      special: hl('a.b 100%', 'axb 100% a.b'),
      empty: hl('', '<x> & y'),
      blank: hl('   ', '<x> & y'),
      // 先匹配后转义：转义产生的实体名（&amp; 里的 amp、&lt; 里的 lt）不算命中，<mark> 不会插进实体里
      entity: hl('amp lt x', '<x> & y'),
      nil: hl('项目', null),
    }));
    assert.equal(out.multi, '<mark>项目</mark>的<mark>预算</mark> &amp; 计划', '两个词各亮各的；其余照常转义');
    assert.equal(out.one, '<mark>项目</mark>计划', '单个词：与原先一致');
    assert.equal(out.spaced, out.multi, '首尾与多余空白不算词');
    assert.equal(out.upper, '<mark>progress</mark> 顺利', '不分大小写');
    assert.equal(out.special, 'axb <mark>100%</mark> <mark>a.b</mark>', '正则特殊字符按字面匹配');
    assert.equal(out.empty, '&lt;x&gt; &amp; y', '没有词：不高亮，只转义');
    assert.equal(out.blank, out.empty, '全是空白 = 没有词');
    assert.equal(out.entity, '&lt;<mark>x</mark>&gt; &amp; y', '转义产生的实体名不算命中，标记不插进实体里');
    assert.equal(out.nil, '', '空值不炸、不高亮');

    const body = (q) => page.evaluate((query) => {
      searchHLQuery = query;
      // 每次都还原成干净的正文再标（applySearchHighlights 会改写文本节点）
      document.querySelector('#editorBody .preview-inner').innerHTML =
        '<p>项目的安排</p><p>预算在这里 <code>项目</code></p><p>完全无关的一段</p>';
      searchHLMarks = [];
      applySearchHighlights();
      return {
        marks: [...document.querySelectorAll('#editorBody .body-hit')].map((m) => m.textContent),
        text: document.querySelector('#editorBody .preview-inner').textContent,
        barHidden: document.getElementById('pvJump').hidden,
        count: document.querySelector('#pvJump .pv-jump-count').textContent,
      };
    }, q);
    const r = await body('项目 预算');
    assert.deepEqual(r.marks, ['项目', '预算'], '正文里两个词各标各的；代码块里的不标');
    assert.equal(r.text, '项目的安排预算在这里 项目完全无关的一段', '标完文字不多不少');
    assert.equal(r.barHidden, false, '跳转条出现');
    assert.equal(r.count, '1/2', '跳转条报总数');
    const single = await body('项目');
    assert.deepEqual(single.marks, ['项目'], '单个词：与原先一致（代码块不标）');
    const none = await body('   ');
    assert.deepEqual(none.marks, [], '没有词：不标');
    assert.equal(none.barHidden, true, '没有词：跳转条收起');
    const miss = await body('预算 不存在的词');
    assert.deepEqual(miss.marks, ['预算'], '找不到的词不碍事，找得到的那一个照标');
  });
}

(async () => {
  wiringChecks();
  pureChecks();
  await browserChecks();
  console.log('SEARCH_TERMS_OK');
})().catch((e) => { console.error(e); process.exit(1); });
