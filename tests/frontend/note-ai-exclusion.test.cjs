'use strict';

/* Round51 守卫③（真实浏览器，本机 Edge 无头）：单篇「不参与 AI」的前端——四个入口、一处写入、界面联动说实话。
 * 页面 = 真实 index.html + 真实 CSS，真实加载 shared.js / events-status.js / ai-entry.js / ai-exclusion.js /
 * events-selection.js（右键菜单、多选状态都是真的），外加 render.js 里逐字截出的 buildSelBar / noteRowInnerHtml；
 * 整页重渲染只保留「重画列表 + renderAiExclusion」。apiFetch 换成记录调用的桩。
 * 钉住的不变量：
 *  1. 写入口只有一种请求：PUT /api/notes/{id}/ai-excluded { excluded }——右键 /「更多」/ 多选工具条 / AI 面板「恢复参与」都走它；
 *  2. 设为之后：列表行出标记、「更多」里 AI 摘要禁用并就地写明原因、开关文字翻转、AI 面板出提示条并隐藏「当前笔记」、
 *     格式条 AI 改写入口隐藏；恢复之后全部还原；
 *  3. 提示可撤销，撤销发的是反向请求；
 *  4. 多选：全部已设 = 「恢复参与 AI」，否则「不参与 AI」；只动选中的笔记；
 *  5. 部分失败不吞掉其余篇：成功与失败都如实提示，界面反映真实状态。 */

const assert = require('node:assert/strict');
const { buildPage, fnSource, withPage, until } = require('./_fixture.cjs');

const LOAD = ['shared.js', 'events-status.js', 'ai-entry.js', 'ai-exclusion.js', 'events-selection.js'];
const extra = [
  fnSource('frontend/render.js', 'function buildSelBar() {', '// 单行列表项的内层 HTML'),
  fnSource('frontend/render.js', 'function noteRowInnerHtml(n, showNbName) {', '// 列表行事件改委托'),
  // 真实的换笔记路径：openNote → renderEditor → renderAiExclusion（切笔记不经 renderAll）
  fnSource('frontend/render.js', 'function renderEditor() {', '\nfunction syncPause(ms)'),
  fnSource('frontend/render.js', 'function openNote(id, hlQuery) {', 'function addNote() {'),
].join('\n');

/* 页面里的桩与状态（在浏览器里执行，不能引用 Node 这边的变量） */
function setup() {
  const mk = (id, title) => ({ id, title, content: '正文 ' + id, notebookId: 'nb', tags: [], pinned: false, updatedAt: 1, createdAt: 1 });
  function renderNotes() {
    const list = document.getElementById('noteList');
    list.innerHTML = '';
    if (selIds.size) list.appendChild(buildSelBar());
    for (const n of window.state.notes) {
      const el = document.createElement('button');
      el.className = 'note-item' + (n.id === window.currentNoteId ? ' active' : '') + (selIds.size ? ' with-cb' : '');
      el.setAttribute('data-id', n.id);
      el.draggable = !selIds.size;
      el.innerHTML = noteRowInnerHtml(n, false);
      list.appendChild(el);
    }
  }
  window.__all = []; // 全程发过的请求（种类），最后核对「只有一种写请求」
  window.__failPuts = 0; // 接下来这么多个 PUT 失败
  window.__respond = (rec) => {
    window.__all.push(rec.method + ' ' + rec.path.replace(/\/notes\/[^/]+/, '/notes/{id}'));
    if (rec.method === 'PUT' && window.__failPuts > 0) { window.__failPuts -= 1; throw new Error('没有权限（测试）'); }
    return { ok: true };
  };
  Object.assign(window, {
    state: { notes: [mk('a', '薪资表'), mk('b', '会议纪要'), mk('c', '购物清单')], notebooks: [{ id: 'nb', name: '工作' }] },
    currentNoteId: 'a',
    noteById(id) { return window.state.notes.find((n) => n.id === id) || null; },
    currentNote() { return window.currentNoteId ? window.noteById(window.currentNoteId) : null; },
    notebookById(id) { return window.state.notebooks.find((n) => n.id === id) || null; },
    relativeTime() { return '刚刚'; },
    noteSnippet(n) { return String(n.content || '').slice(0, 40); },
    tagHue() { return 200; },
    currentUser: { id: 'u1', role: 'admin' },
    aiServerConfigured: true,
    // 真实 renderEditor / openNote 会碰到的、与本题无关的依赖：全部空实现
    currentNotebookId: 'nb', viewMode: 'edit', searchHLQuery: null, searchHLIdx: 0,
    JJEd: { attach() {}, detach() {} },
    charCount(s) { return String(s || '').length; },
    renderTagChips() {}, updateLinkMeta() {}, markMissingWikiLinks() {}, enrichLinkCards() {},
    katexEnhance() {}, mermaidEnhance() {}, applySearchHighlights() {}, bindScrollSync() {},
    renderMarkdown(s) { return String(s || ''); }, handleEditorDocChange() {},
    sweepEmptyDraft() {}, recordRecentNote() {}, clearSearchHL() {}, renderNotebooks() {}, showMobilePane() {},
    // 与本题无关的动作：只要存在（被右键菜单 / 工具条的闭包引用）
    exitSelection() { selIds.clear(); renderNotes(); },
    selectAllVisible() {}, deleteNotesBatch() {}, addTagToNotes() {}, moveNotesTo() {},
    openNote() {}, copyNoteShareLink() {}, deleteNote() {}, deleteNotebook() {}, renameNotebook() {},
    renameTag() {}, deleteTagEverywhere() {}, uiPrompt: async () => null,
    renderNotes,
    renderAll() { renderNotes(); renderAiExclusion(); },
  });
  // 格式条的「AI 改写」是 events-toolbar 运行时建的，这里放一个同类名元素代表它
  document.addEventListener('DOMContentLoaded', () => {
    const ft = document.createElement('button');
    ft.className = 'ft-ai';
    ft.id = 'ftAiTest';
    ft.textContent = 'AI 改写';
    document.body.appendChild(ft);
  });
}

const init = '(' + setup.toString() + ')();';

const ON_TEXT = '设为「不参与 AI」后，这篇笔记的标题和正文不会再发给 AI，外部应用（MCP / 快捷指令）也读不到；自己的搜索、分享、导出、多端同步不受影响';
const OFF_TEXT = '恢复后，AI 问答、摘要、标签建议、语义检索与外部应用可以重新读取这篇笔记';
const TOAST_ON = '已设为「不参与 AI」：问答、摘要、标签建议、语义检索和周报都不会再读取它';

const prop = (page, js) => page.evaluate(js);
const text = (page, sel) => page.locator(sel).textContent();
const click = (page, sel) => page.evaluate((s) => document.querySelector(s).click(), sel);
const rightClick = (page, id) => prop(page, `document.querySelector('#noteList .note-item[data-id=${id}]')
  .dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 60, clientY: 80 }))`);
const menuText = (page) => prop(page, '[...document.querySelectorAll(".ctx-menu .ctx-it")].map((r) => r.textContent.trim()).join("|")');
const puts = (page) => prop(page, '__calls.filter((c) => c.method === "PUT").map((c) => c.path.slice(11, -12) + "=" + c.body.excluded)');
/* 界面状态快照：列表标记 / 「更多」菜单 / AI 面板 / 格式条入口 */
const snap = (page) => prop(page, `({
  marked: [...document.querySelectorAll('#noteList .note-item')].filter((r) => r.querySelector('.no-ai-mark')).map((r) => r.dataset.id),
  markText: (document.querySelector('#noteList .no-ai-mark') || {}).textContent || '',
  assistDisabled: document.getElementById('btnAiAssist').disabled,
  hintHidden: document.getElementById('aiExcludeHint').hidden,
  hintText: document.getElementById('aiExcludeHint').textContent,
  toggle: document.getElementById('btnAiExclude').textContent,
  toggleTitle: document.getElementById('btnAiExclude').title,
  barHidden: document.getElementById('chatNoteOff').hidden,
  barText: document.getElementById('chatNoteOff').textContent.trim().replace(/\\s+/g, ' '),
  ctxRowHidden: document.getElementById('chatCtxRow').hidden,
  ftAiHidden: document.getElementById('ftAiTest').hidden,
})`);
const BASE = {
  markText: '', hintText: '已设为「不参与 AI」，这篇笔记不会发给 AI',
  barText: '当前笔记不参与 AI，提问不会带上它 恢复参与',
};
const OFF = Object.assign({}, BASE, { marked: [], assistDisabled: false, hintHidden: true, toggle: '不参与 AI',
  toggleTitle: ON_TEXT, barHidden: true, ctxRowHidden: false, ftAiHidden: false });
const ON = Object.assign({}, BASE, { marked: ['a'], markText: '不参与 AI', assistDisabled: true, hintHidden: false, toggle: '恢复参与 AI',
  toggleTitle: OFF_TEXT, barHidden: false, ctxRowHidden: true, ftAiHidden: true });

async function browserChecks() {
  await withPage(buildPage({ load: LOAD, init, extra }), 'note-ai-exclusion', async (page) => {
    await page.waitForFunction(() => typeof setAiExcluded === 'function' && typeof noteRowInnerHtml === 'function');
    await prop(page, 'renderAll(); bindContextMenus();');
    assert.deepEqual(await snap(page), OFF, '没设过的笔记：入口照常、无标记');
    assert.deepEqual(await prop(page, `[!!document.querySelector('#btnAiExclude svg use[href="#i-shield"]'),
      !!document.querySelector('#chatNoteOff svg')]`), [true, true], '开关与提示条带盾牌图标（图标 + 文字，不裸用图标）');

    // ---- 2c. 切笔记：界面联动跟着「当前是哪篇」走（走真实的 openNote → renderEditor） ----
    await prop(page, 'setAiExcluded(["b"], true)');   // 当前仍是 a
    assert.equal((await snap(page)).assistDisabled, false, 'b 被设为，不影响当前笔记 a 的界面');
    await prop(page, "openNote('b')");
    const onB = await snap(page);
    assert.deepEqual([onB.marked, onB.assistDisabled, onB.hintHidden, onB.toggle, onB.barHidden, onB.ctxRowHidden, onB.ftAiHidden],
      [['b'], true, false, '恢复参与 AI', false, true, true], '切到 b：AI 摘要禁用、原因可见、开关翻转、AI 面板提示条、改写入口隐藏');
    await prop(page, "openNote('a')");
    const backA = await snap(page);
    assert.deepEqual([backA.marked, backA.assistDisabled, backA.hintHidden, backA.toggle, backA.barHidden, backA.ctxRowHidden, backA.ftAiHidden],
      [['b'], false, true, '不参与 AI', true, false, false], '切回 a：入口恢复（标记仍留在 b 上）');
    await prop(page, "setAiExcluded(['b'], false); openNote('a'); window.__calls.length = 0;");

    // ---- 1+2. 右键菜单：设为 ----
    await rightClick(page, 'a');
    assert.match(await menuText(page), /^打开\|置顶\|不参与 AI\|/, '右键菜单有「不参与 AI」一项');
    await click(page, '.ctx-menu .ctx-it:nth-child(3)');
    await until(page, () => document.getElementById('btnAiAssist').disabled, null, '设为后的界面联动');
    assert.deepEqual(await puts(page), ['a=true'], '只发一条请求：PUT /api/notes/a/ai-excluded { excluded: true }');
    assert.deepEqual(await snap(page), ON, '设为后：列表标记、AI 摘要禁用 + 原因、开关文字翻转、AI 面板提示条、改写入口隐藏');
    assert.equal(await text(page, '#toast > span'), TOAST_ON, '提示要说明哪些功能不再读取它');
    assert.equal(await text(page, '#toast .toast-act'), '撤销', '误触低成本：提示带撤销');
    assert.equal(await prop(page, 'document.getElementById("toast").classList.contains("show")'), true);
    assert.match(await prop(page, 'document.querySelector("#noteList .no-ai-mark").title'), /外部应用也读不到/, '列表标记悬停有说明');
    assert.equal(await prop(page, 'document.activeElement === document.querySelector("#noteList .note-item[data-id=a]")'), false,
      '设为「不参与 AI」不改变当前所在（不抢焦点）');

    // ---- 3. 撤销：发反向请求，界面还原 ----
    await click(page, '#toast .toast-act');
    await until(page, () => window.__calls.filter((c) => c.method === 'PUT').length === 2, null, '撤销发出请求');
    assert.deepEqual(await puts(page), ['a=true', 'a=false'], '撤销发的是反向请求');
    await until(page, () => !document.getElementById('btnAiAssist').disabled, null, '撤销后的界面联动');
    assert.deepEqual(await puts(page), ['a=true', 'a=false']);
    assert.deepEqual(await snap(page), OFF, '撤销后全部还原');
    assert.equal(await text(page, '#toast > span'), '已恢复参与 AI');

    // ---- 2. 右键菜单文字随状态翻转 ----
    await prop(page, 'setAiExcluded(["a"], true)');
    await rightClick(page, 'a');
    assert.match(await menuText(page), /^打开\|置顶\|恢复参与 AI\|/, '已设为的笔记，右键项变为「恢复参与 AI」');
    await prop(page, 'ctxClose()');

    // ---- 2. 「更多」菜单里的开关：鼠标点得到，文字随状态翻转 ----
    await prop(page, 'window.__calls.length = 0;');
    await click(page, '#btnAiExclude');
    await until(page, () => document.getElementById('chatNoteOff').hidden, null, '更多菜单：恢复参与');
    assert.deepEqual(await puts(page), ['a=false']);
    assert.deepEqual(await snap(page), OFF);
    await click(page, '#btnAiExclude');
    await until(page, () => document.getElementById('chatNoteOff').hidden === false, null, '更多菜单：不参与 AI');
    assert.deepEqual(await puts(page), ['a=false', 'a=true']);

    // ---- 2. AI 面板提示条上的「恢复参与」 ----
    await click(page, '#btnAiExcludedResume');
    await until(page, () => document.getElementById('chatNoteOff').hidden, null, 'AI 面板：恢复参与');
    assert.deepEqual(await puts(page), ['a=false', 'a=true', 'a=false']);
    assert.deepEqual(await snap(page), OFF);

    // ---- 4. 多选工具条 ----
    await prop(page, 'toggleSelId("a"); toggleSelId("b");');
    const aiBtn = '.selbar [data-a="ai"]';
    assert.equal(await text(page, aiBtn), '不参与 AI');
    assert.match(await prop(page, 'document.querySelector(".selbar [data-a=ai]").title'), /外部应用也读不到/);
    await click(page, aiBtn);
    await until(page, () => document.querySelectorAll('#noteList .no-ai-mark').length === 2, null, '两篇都设为');
    assert.deepEqual(await puts(page).then((x) => x.slice(-2)), ['a=true', 'b=true'], '只动选中的两篇');
    assert.deepEqual((await snap(page)).marked, ['a', 'b']);
    assert.match(await text(page, '#toast > span'), /^已把 2 篇设为「不参与 AI」/);
    assert.equal(await text(page, aiBtn), '恢复参与 AI', '全部已设 → 按钮文字翻转');
    await click(page, aiBtn);
    await until(page, () => document.querySelectorAll('#noteList .no-ai-mark').length === 0, null, '两篇都恢复');
    assert.deepEqual(await puts(page).then((x) => x.slice(-2)), ['a=false', 'b=false']);
    await click(page, '.selbar [data-a="cancel"]');
    assert.equal(await prop(page, 'document.querySelectorAll(".selbar").length'), 0, '取消后退出多选');

    // ---- 4b. 部分已设：按钮仍是「不参与 AI」，再点整批提交，没选的 c 不动 ----
    await prop(page, 'setAiExcluded(["b"], true); toggleSelId("a"); toggleSelId("b");');
    assert.equal(await text(page, aiBtn), '不参与 AI');
    await click(page, aiBtn);
    await until(page, () => document.querySelectorAll('#noteList .no-ai-mark').length === 2, null, '补齐剩下的那篇');
    assert.deepEqual(await puts(page).then((x) => x.slice(-2)), ['a=true', 'b=true']);
    await prop(page, 'exitSelection()');

    // ---- 5. 部分失败：成功的照常生效并提示，失败的如实报出，界面反映真实状态（此刻 a、b 都已设为） ----
    await prop(page, 'window.__calls.length = 0; window.__failPuts = 1;');
    assert.equal(await prop(page, 'setAiExcluded(["a", "b"], false)'), true, '有一篇成功就算成功');
    assert.deepEqual(await puts(page), ['a=false', 'b=false'], 'a 失败、b 成功');
    assert.deepEqual(await prop(page, 'state.notes.map((n) => n.id + "=" + !!n.aiExcluded)'), ['a=true', 'b=false', 'c=false']);
    assert.deepEqual((await snap(page)).marked, ['a'], '界面反映真实状态：只有 a 仍是「不参与 AI」');
    assert.equal(await text(page, '#toast > span'), '已恢复 1 篇参与 AI；另有 1 篇没能恢复（没有权限（测试））', '成功与失败都要说');
    assert.equal(await text(page, '#toast .toast-act'), '撤销', '撤销只针对成功的那篇');
    await click(page, '#toast .toast-act');
    await until(page, () => window.__calls.filter((c) => c.method === 'PUT').length === 3, null, '撤销只针对成功的那篇');
    assert.deepEqual(await puts(page), ['a=false', 'b=false', 'b=true'], '撤销只针对成功的那篇（b）；失败的那篇（a）不动');
    assert.equal(await prop(page, 'document.getElementById("btnAiAssist").disabled'), true, '当前笔记 a 仍是「不参与 AI」');

    // ---- 5b. 全部失败：只报错，本地状态不动，不给撤销 ----
    await prop(page, 'window.__calls.length = 0; window.__failPuts = 2;');
    assert.equal(await prop(page, 'setAiExcluded(["b", "c"], false)'), false);
    assert.equal(await text(page, '#toast'), '有 2 篇没能恢复：没有权限（测试）', '多篇失败：报篇数与原因');
    assert.equal(await prop(page, 'document.querySelector("#toast .toast-act")'), null, '没有成功的篇，不给撤销');
    assert.deepEqual(await prop(page, 'state.notes.map((n) => n.id + "=" + !!n.aiExcluded)'), ['a=true', 'b=true', 'c=false']);
    await prop(page, 'window.__failPuts = 1;');
    assert.equal(await prop(page, 'setAiExcluded(["b"], false)'), false);
    assert.equal(await text(page, '#toast'), '没有权限（测试）', '单篇失败直接显示原因');

    // 全程只发过这一种请求
    assert.deepEqual(await prop(page, '[...new Set(window.__all)]'), ['PUT /api/notes/{id}/ai-excluded']);
  });
}

browserChecks().then(() => console.log('NOTE_AI_EXCLUSION_OK')).catch((e) => { console.error(e); process.exit(1); });
