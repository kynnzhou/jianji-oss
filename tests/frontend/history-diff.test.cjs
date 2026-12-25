'use strict';

/* Round51 守卫①（纯 Node，不开浏览器）：
 *  A. 版本历史的行级差异算法（history-diff.js，纯函数，Node 里直接 require）；
 *  B. 本轮四个新模块的接线与收口不变量（AGENTS 12：写入口 / 读状态 / 界面联动各只有一处，
 *     新写的第 7 个调用点如果绕开它，这里必须红）。 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const { fe, src } = require('./_fixture.cjs');
const JJDiff = require('../../frontend/history-diff.js');

/* ---------------- A. 差异算法 ---------------- */
function diffChecks() {
  const D = JJDiff.diffLines;
  // 完全相同：全是未改动行
  assert.deepEqual(D('a\nb', 'a\nb'), [['ctx', 'a'], ['ctx', 'b']]);
  // 中间一行被改写 = 删一行 + 加一行，顺序是先删后加
  assert.deepEqual(D('a\nb\nc', 'a\nB\nc'), [['ctx', 'a'], ['del', 'b'], ['add', 'B'], ['ctx', 'c']]);
  // 插入两行
  assert.deepEqual(D('l1\nl2\nl5', 'l1\nl3\nl4\nl2\nl5'),
    [['ctx', 'l1'], ['add', 'l3'], ['add', 'l4'], ['ctx', 'l2'], ['ctx', 'l5']]);
  // 删除一行
  assert.deepEqual(D('l1\nl2\nl3', 'l1\nl3'), [['ctx', 'l1'], ['del', 'l2'], ['ctx', 'l3']]);
  // 空值与空串都按「一行空文本」处理，不抛错
  assert.deepEqual(D(null, undefined), [['ctx', '']]);
  assert.deepEqual(D('', ''), [['ctx', '']]);
  // 对称性：a→b 的新增行 = b→a 的删除行，未改动行数相同
  const a = 'x\ny\nz\nw', b = 'x\nZ\nw\nv';
  assert.deepEqual(D(b, a).filter(o => o[0] === 'del').map(o => o[1]), D(a, b).filter(o => o[0] === 'add').map(o => o[1]));
  assert.equal(JJDiff.counts(D(b, a)).same, JJDiff.counts(D(a, b)).same);
  // 公共头尾很长时中间段照常按行比对（掐头尾只是省算力，不能改变答案）：
  // 300 行公共头 + [m1, m2→M2, m3, +m4] + 2 行公共尾
  const big = (mid) => Array.from({ length: 300 }, (_, i) => 'head' + i).concat(mid, ['tail1', 'tail2']);
  const viaTrim = D(big(['m1', 'm2', 'm3']).join('\n'), big(['m1', 'M2', 'm3', 'm4']).join('\n'));
  assert.deepEqual(viaTrim.slice(300, 305),
    [['ctx', 'm1'], ['del', 'm2'], ['add', 'M2'], ['ctx', 'm3'], ['add', 'm4']]);
  assert.equal(viaTrim.length, 300 + 5 + 2);

  // segments：相邻同类行并成段
  assert.deepEqual(JJDiff.segments([['ctx', 'a'], ['ctx', 'b'], ['add', 'c'], ['del', 'd'], ['add', 'e']]),
    [['ctx', ['a', 'b']], ['add', ['c']], ['del', ['d']], ['add', ['e']]]);
  // counts
  assert.deepEqual(JJDiff.counts(D('a\nb\nc', 'a\nB\nc')), { add: 1, del: 1, same: 2 });
  assert.deepEqual(JJDiff.counts(D('a', 'a\nb\nc')), { add: 2, del: 0, same: 1 });

  // 超出 LCS 表格上限：退化为「中间整段替换」（先全部删、再全部加），不卡死也不抛错
  const n = 2001, m = 2000; // 2001 × 2000 = 4,002,000 > MAX_DP_CELLS（4,000,000）
  assert.ok(n * m > JJDiff.MAX_DP_CELLS, '本用例必须落在退化区间');
  const huge = JJDiff.counts(D(Array.from({ length: n }, (_, i) => 'A' + i).join('\n'),
    Array.from({ length: m }, (_, i) => 'B' + i).join('\n')));
  assert.deepEqual(huge, { add: m, del: n, same: 0 });
  // 上限之内必须逐行比对：千行笔记在首、中、尾各改一行（公共头尾掐不掉，表格是满的 1000 × 1000），
  // 只能报出改动的这几行——上限被调小（哪怕只调到 30 万）就会退化成「整段替换」，这里要红
  const K = 1000, kA = Array.from({ length: K }, (_, i) => '行' + i), kB = kA.slice();
  kB[0] = '首行（新）'; kB[500] = '中间（新）'; kB[K - 1] = '末行（新）';
  assert.deepEqual(JJDiff.counts(JJDiff.diffLines(kA.join('\n'), kB.join('\n'))), { add: 3, del: 3, same: K - 3 },
    '上限之内必须逐行比对');

  // ---- 渲染 ----
  const lines = (arr, kind) => arr.map((t) => [kind, t]);
  const six = ['1', '2', '3', '4', '5', '6'];
  const collapsed = JJDiff.renderDiffHtml([['del', '旧'], ...lines(six, 'ctx'), ['add', '新']], false);
  assert.ok(collapsed.startsWith('<div class="diff-view">'), '差异视图必须有 .diff-view 容器');
  assert.equal((collapsed.match(/class="dl-skip"/g) || []).length, 1, '中间 ≥ 6 行未改动必须折叠成一个按钮');
  assert.ok(collapsed.includes('data-n="6"') && collapsed.includes('中间 6 行未改动，点开查看'), '折叠按钮要写明折叠了几行');
  assert.equal((collapsed.match(/class="dl ctx"/g) || []).length, 0, '折叠时未改动行不逐行输出');
  const expanded = JJDiff.renderDiffHtml([['del', '旧'], ...lines(six, 'ctx'), ['add', '新']], true);
  assert.equal((expanded.match(/class="dl-skip"/g) || []).length, 0, '点开后不再折叠');
  assert.equal((expanded.match(/class="dl ctx"/g) || []).length, 6, '点开后 6 行未改动全部显示');
  const five = JJDiff.renderDiffHtml(lines(six.slice(0, 5), 'ctx'), false);
  assert.equal((five.match(/class="dl-skip"/g) || []).length, 0, '不足 6 行不折叠');
  assert.equal((five.match(/class="dl ctx"/g) || []).length, 5);
  // 行首记号不靠颜色单独传达：+ / − / 空格
  const marked = JJDiff.renderDiffHtml([['add', 'x'], ['del', 'y'], ['ctx', 'z']], false);
  assert.match(marked, /class="g" aria-hidden="true">\+<\/span>/);
  assert.match(marked, /class="g" aria-hidden="true">−<\/span>/);
  assert.match(marked, /class="g" aria-hidden="true"> <\/span>/);
  // 正文一律转义（历史版本里可能有 <script> 之类的文本）；空行用 &nbsp; 撑出高度
  const safe = JJDiff.renderDiffHtml([['add', '<script>alert(1)</script>'], ['del', '']], false);
  assert.equal(safe.includes('<script>'), false, '差异里的正文不得当成 HTML 执行');
  assert.ok(safe.includes('&lt;script&gt;alert(1)&lt;/script&gt;'));
  assert.ok(/class="txt">&nbsp;<\/span>/.test(safe), '空行要有高度');
  // 没有改动时输出空容器（不显示记号行）
  assert.equal(JJDiff.renderDiffHtml([], false), '<div class="diff-view"></div>');
}

/* ---------------- B. 接线与收口 ---------------- */
/* 扫描前先去掉注释：头部说明里会提到函数名（「界面联动只有 renderAiExclusion()」），那不是调用点。
 * 只去块注释与整行注释，免得误伤字符串里的 //（如 https://） */
function stripComments(t) {
  return t.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^[ \t]*\/\/.*$/gm, '');
}

function wiringChecks() {
  const all = fs_list().sort()
    .filter((f) => !f.startsWith('vendor/'))
    .map((f) => ({ f, t: stripComments(fe(f)) }));
  const text = (f) => fe(f);

  // 1. 「不参与 AI」写入口只有 setAiExcluded；接口路径只许出现在 ai-exclusion.js
  assert.equal(all.filter((x) => x.t.includes('async function setAiExcluded(')).map((x) => x.f).join(), 'ai-exclusion.js');
  assert.deepEqual(all.filter((x) => x.t.includes('/ai-excluded')).map((x) => x.f), ['ai-exclusion.js'],
    '「不参与 AI」只能经 setAiExcluded 写入，接口路径不得在别处再出现');
  // 2. 读状态只有 noteAiExcluded / allAiExcluded（字段名不得在 ai-exclusion.js 之外被直接读）
  assert.deepEqual(all.filter((x) => /\.aiExcluded\b/.test(x.t)).map((x) => x.f), ['ai-exclusion.js'],
    '笔记的 aiExcluded 字段只能在 ai-exclusion.js 里读；别处一律走 noteAiExcluded()');
  // 3. 调用点：ai-exclusion.js 自己（撤销）之外只有多选工具条与右键菜单，文字都取自 selAiExcludeLabel
  const callers = all.filter((x) => /setAiExcluded\(/.test(x.t) && x.f !== 'ai-exclusion.js');
  assert.deepEqual(callers.map((x) => x.f), ['events-selection.js', 'render.js']);
  for (const { f, t } of callers) {
    for (const m of t.matchAll(/setAiExcluded\(([^)]*)\)/g)) {
      assert.match(m[0], /!noteAiExcluded\(note\)|!allAiExcluded\(ids\)/, `${f} 的 setAiExcluded 调用必须按当前状态取反`);
    }
    assert.ok(t.includes('selAiExcludeLabel('), `${f} 的开关文字必须取自 selAiExcludeLabel（随状态翻转）`);
  }
  // 4. 界面联动只有 renderAiExclusion 一个驱动点，由 renderEditor() 末尾调用——openNote 只重画列表与编辑器、
  //    不经 renderAll，挂在 renderAll 上会漏掉「切到另一篇笔记」（真实实例上实测到：切过去后提示条不出现）
  assert.equal(all.filter((x) => x.t.includes('function renderAiExclusion(')).map((x) => x.f).join(), 'ai-exclusion.js');
  const renderJs = text('render.js');
  const editorFn = renderJs.slice(renderJs.indexOf('function renderEditor() {'), renderJs.indexOf('function renderEditorBody() {'));
  assert.match(editorFn, /^function renderEditor\(\) \{\n  renderEditorBody\(\);\n  if \(typeof renderAiExclusion === 'function'\) renderAiExclusion\(\);\n  renderSaveBadge\(\);\n\}/,
    'renderEditor() = 重画编辑器 + renderAiExclusion() + renderSaveBadge()，且是唯一入口');
  assert.match(renderJs, /function openNote\(id, hlQuery\) \{[\s\S]*?currentNoteId = id;[\s\S]*?renderEditor\(\);/, 'openNote 换笔记后必须经 renderEditor()');
  assert.deepEqual(all.filter((x) => /(?<!function )renderAiExclusion\(\)/.test(x.t)).map((x) => x.f), ['render.js'],
    'renderAiExclusion() 只能由 renderEditor() 调用（切笔记、开关变化都会走到）');
  // 5. AI 改写入口的隐藏走 applyAiEntryState（唯一驱动点），判断用 noteAiExcluded
  const entryJs = text('ai-entry.js');
  assert.ok(entryJs.includes('noteAiExcluded(currentNote())') && entryJs.includes('el.hidden = off || noteOff'),
    '格式条 AI 改写入口必须在 applyAiEntryState 里按「当前笔记不参与 AI」隐藏');
  // 6. 列表行的标记来自 aiExcludedMark（noteRowData 是列表行单一数据源）；多选工具条有开关
  assert.match(renderJs, /function noteRowData\(n, showNbName, search = false\) \{[\s\S]*?aiExcludedMark\(n\)/);
  assert.match(renderJs, /function buildSelBar\(\) \{[\s\S]*?data-a="ai"[\s\S]*?selAiExcludeLabel\(\[\.\.\.selIds\]\)/);

  // 7. 版本历史：差异算法只住在 history-diff.js；弹窗逻辑只住在 history.js
  assert.equal(renderJs.includes('histRevs'), false, 'render.js 不得再留版本历史逻辑（已迁出到 history.js）');
  assert.deepEqual(all.filter((x) => x.t.includes('histRevs')).map((x) => x.f), ['history.js']);
  assert.deepEqual(all.filter((x) => /JJDiff\.diffLines\(/.test(x.t)).map((x) => x.f), ['history.js'],
    '差异算法只许 history.js 调用');
  // 8. 个人 AI 指令：回填与提交各一处挂钩，提交发生在 PUT /api/ai/prefs 之前；输入框上限与服务端一致
  const chatJs = text('chat.js');
  const prefsFn = chatJs.slice(chatJs.indexOf('async function loadAiPrefs() {'), chatJs.indexOf('function closeChatSettings() {'));
  assert.ok(prefsFn.includes('renderAiInstructions(d)'), 'loadAiPrefs 必须回填个人 AI 指令');
  const saveFn = chatJs.slice(chatJs.lastIndexOf('async function saveChatSettings()'));
  assert.ok(saveFn.indexOf('collectAiInstructions()') > 0 &&
    saveFn.indexOf('collectAiInstructions()') < saveFn.indexOf("apiFetch('/api/ai/prefs'"),
    'saveChatSettings 必须在提交偏好前收集个人 AI 指令');
  assert.deepEqual(all.filter((x) => /(?<!function )renderAiInstructions\(/.test(x.t)).map((x) => x.f), ['chat.js'],
    'renderAiInstructions 只能由 loadAiPrefs 回填时调用');
  assert.deepEqual(all.filter((x) => /(?<!function )collectAiInstructions\(\)/.test(x.t)).map((x) => x.f), ['chat.js'],
    'collectAiInstructions 只能由 saveChatSettings 提交前调用');
  const insJs = text('ai-instructions.js');
  const feMax = Number(insJs.match(/AI_INSTRUCTIONS_MAX = (\d+)/)[1]);
  const pyMax = Number(src('backend/main.py').match(/AI_CUSTOM_INSTRUCTIONS_MAX = (\d+)/)[1]);
  assert.equal(feMax, pyMax, '前端与服务端的个人 AI 指令字数上限必须一致');
  // 9. 同步请求带客户端标记（网页端）；安卓端标记由 mobile/test/sync_client_marker_test.dart 钉
  assert.match(text('note-sync.js'), /client: 'web'/);

  // 10. index.html：四个新模块入列且顺序正确；挂载点齐全
  const indexHtml = require('./_fixture.cjs').settingsMarkup();
  const at = (name) => {
    const i = indexHtml.indexOf(`<script src="${name}"></script>`);
    assert.ok(i > 0, `index.html 必须入列加载 ${name}`);
    return i;
  };
  assert.ok(at('render.js') < at('history-diff.js') && at('history-diff.js') < at('history.js'), 'history-diff.js 必须先于 history.js 加载');
  assert.ok(at('ai-entry.js') < at('ai-exclusion.js'), 'ai-exclusion.js 必须在 ai-entry.js 之后（ai-entry 运行时才读 noteAiExcluded）');
  assert.ok(at('ai-admin-limits.js') < at('ai-instructions.js'), 'ai-instructions.js 必须在 chat.js / ai-admin-limits.js 之后');
  for (const id of ['btnAiExclude', 'aiExcludeHint', 'btnAiExcludedResume', 'chatNoteOff', 'aiCustomInstructions',
    'aiCustomInstructionsCount', 'revViewSeg', 'revBase', 'revSum', 'revToolbar'])
    assert.ok(indexHtml.includes(`id="${id}"`), `index.html 必须有 #${id}`);
  assert.match(indexHtml, /<div class="chat-note-off" id="chatNoteOff" hidden>[\s\S]{0,400}id="btnAiExcludedResume"/,
    'AI 面板的「当前笔记不参与 AI」提示条里必须有「恢复参与」按钮');
  assert.match(indexHtml, /id="aiExcludeHint" hidden/, '「更多」菜单里的原因说明默认隐藏（设为不参与 AI 后才显示）');
  // 11. sw.js 预缓存含四个新模块
  const sw = text('sw.js');
  for (const name of ['history-diff.js', 'history.js', 'ai-exclusion.js', 'ai-instructions.js'])
    assert.ok(sw.includes(`'/${name}'`), `sw.js 预缓存必须含 ${name}`);
  // 12. 新模块守 300 行上限
  const lines = (f) => text(f).split(/\r?\n/).length;
  for (const f of ['history.js', 'history-diff.js', 'ai-exclusion.js', 'ai-instructions.js'])
    assert.ok(lines(f) <= 300, `${f} 超过 300 行（${lines(f)}），必须先拆`);
}

function fs_list() {
  return fs.readdirSync(path.join(__dirname, '..', '..', 'frontend')).filter((f) => f.endsWith('.js'));
}

diffChecks();
wiringChecks();
console.log('HISTORY_DIFF_OK');
