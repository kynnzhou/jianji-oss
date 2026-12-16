'use strict';

/* Round51 守卫②（真实浏览器，本机 Edge 无头）：历史版本弹窗——每一版「来自哪里」+ 行内增删差异。
 * 页面 = 真实 index.html + 真实 CSS，真实加载 shared.js / events-status.js / history-diff.js / history.js
 * （按 index.html 的顺序）；只读高亮视图 JJEd、整页重渲染等与本题无关的依赖打桩，apiFetch 换成按路径应答的桩。
 * 钉住的不变量：
 *  1. 列表第一项是「当前版本」；每个条目都有一行来源（来自 X / 来源未记录——没记录就不猜）；
 *  2. 版本编号最旧为 1（与迁移前 render.js 一致）；打开即选中最新的历史版本；
 *  3. 差异视图：概况「相比 A，B +x −y 行」一律按时间顺序读；中间 ≥ 6 行未改动折叠、可点开；
 *  4. 「当前版本」没有可比对象：切换条隐藏、回滚禁用；换对比对象即切到差异；
 *  5. 回滚打的是选中那一版；迟到的版本列表回包不能盖掉另一篇笔记的；加载失败如实显示。 */

const assert = require('node:assert/strict');
const { buildPage, withPage, until } = require('./_fixture.cjs');

const LOAD = ['shared.js', 'events-status.js', 'history-diff.js', 'history.js'];

const HEAD7 = ['一', '二', '三', '四', '五', '六', '七'];
const NOTE = {
  id: 'n1', title: '周会记录', updatedAt: 1790000000000,
  content: HEAD7.concat(['第八行（新）', '收尾']).join('\n'),
};
// 接口顺序：新 → 旧。版本 2 来自安卓端；版本 1 没有来源记录（升级前留的）
const REVS = [
  { id: 12, title: '周会记录', content: HEAD7.concat(['第八行（旧）', '收尾']).join('\n'), createdAt: 1790000001000, charLen: 40, source: 'android', sourceText: '安卓端' },
  { id: 11, title: '周会记录（旧名）', content: '第一行\n旧结尾', createdAt: 1790000000000, charLen: 12, source: null, sourceText: '' },
];
const DATA = { note: NOTE, revs: REVS };

/* 页面里的桩与状态（在浏览器里执行，不能引用 Node 这边的变量——数据经 window.__DATA 传入） */
function setup() {
  const D = window.__DATA;
  // 都挂到 window 上：history.js 是另一段经典脚本，按全局名解析这些依赖
  Object.assign(window, {
    state: { notes: [D.note, { id: 'b1', title: '另一篇', content: '乙', updatedAt: 1 }], notebooks: [] },
    currentNoteId: 'n1',
    noteById(id) { return this.state.notes.find((n) => n.id === id) || null; },
    currentNote() { return this.currentNoteId ? this.noteById(this.currentNoteId) : null; },
    relativeTime() { return '3 天前'; },
    markNote(id) { window.__saved.push(id); },
    save() {},
    renderAll() {},
    async uiConfirm(o) { window.__confirmText = o.title; return true; },
    JJEd: { mountReadonly(el, text) { el.textContent = text; } },
  });
  window.__saved = [];
  window.__slow = null; // { path }：这个路径的下一次请求先挂起，等测试放行（模拟迟到回包）
  window.__fail = '';   // 这个路径的下一次请求直接失败
  window.__respond = (rec) => {
    if (window.__slow && rec.path === window.__slow.path && !window.__slow.pending) {
      window.__slow.pending = true;
      return new Promise((resolve) => { window.__slow.resolve = resolve; });
    }
    if (window.__fail && rec.path === window.__fail) { window.__fail = ''; throw new Error('网络异常（测试）'); }
    if (rec.method === 'POST') return { note: Object.assign({}, D.note, { content: D.revs[1].content }) };
    const m = rec.path.match(/^\/api\/notes\/([^/]+)\/revisions(?:\/(\d+))?$/);
    if (!m) throw new Error('未预期的请求：' + rec.path);
    if (m[2]) return { revision: D.revs.find((r) => r.id === Number(m[2])) };
    if (m[1] === 'n1') return { items: D.revs, current: { source: 'web', sourceText: '网页端' } };
    return { items: [], current: { source: 'android', sourceText: '安卓端' } };
  };
  window.__setNote = (id) => { window.currentNoteId = id; };
}

const init = 'window.__DATA = ' + JSON.stringify(DATA) + ';\n(' + setup.toString() + ')();';

const text = (page, sel) => page.locator(sel).textContent();
const prop = (page, js) => page.evaluate(js);
const click = (page, sel) => page.evaluate((s) => document.querySelector(s).click(), sel);

async function browserChecks() {
  await withPage(buildPage({ load: LOAD, init }), 'note-history', async (page) => {
    await page.waitForFunction(() => typeof openHistoryModal === 'function');

    // ---- 1+2. 打开：三项、每项有来源行；默认选中最新的历史版本（版本 2），内容视图、可回滚 ----
    await page.evaluate(() => openHistoryModal());
    const items = await page.locator('#revList .rev-item').allTextContents();
    assert.equal(items.length, 3, '当前版本 + 两个历史版本');
    assert.match(items[0], /当前版本/, '列表第一项是当前版本');
    assert.match(items[0], /来自 网页端/, '当前版本的来源来自接口的 current.sourceText');
    assert.match(items[1], /版本 2[\s\S]*来自 安卓端/, '最新历史版本编号最大，来源如实显示');
    assert.match(items[2], /版本 1[\s\S]*来源未记录/, '最旧的版本编号为 1；没记录来源就不猜');
    assert.equal(await page.locator('#revList .rev-item .src.unknown').count(), 1, '只有没记录来源的那一项带 unknown 样式');
    assert.equal(await text(page, '#revList .rev-item.active .v'), '版本 2', '打开即选中最新的历史版本');
    assert.match(await text(page, '#revPreview'), /^周会记录\n\n一\n二/, '默认是内容视图，显示所选版本全文');
    assert.equal(await prop(page, 'document.getElementById("btnHistRestore").disabled'), false, '选中历史版本后可回滚');
    assert.equal(await page.locator('#revPreview .diff-view').count(), 0, '默认不显示差异');
    // 记住的偏好（默认「当前版本」）经 histBaseOf 换成实际生效的对比对象；换不出来「差异」按钮就是灰的
    assert.equal(await prop(page, 'document.querySelector("#revViewSeg [data-view=diff]").disabled'), false,
      '历史版本的「差异」可以点：实际生效的对比对象（默认 = 当前版本）必须取得到');
    assert.equal(await text(page, '#revSum'), '', '内容视图下概况为空');

    // ---- 3. 切到差异：概况按时间顺序；开头 9 行未改动（标题、空行、正文前 7 行）折叠成一个按钮 ----
    await click(page, '#revViewSeg [data-view="diff"]');
    await until(page, () => document.getElementById('revSum').textContent !== '', null, '差异概况');
    // 记住的偏好（默认「当前版本」）经 histBaseOf 换成实际生效的对比对象；换不出来就没有差异可画
    assert.equal(await page.locator('#revPreview .diff-view').count(), 1,
      '默认对比当前版本：实际生效的对比对象必须取得到、差异视图要画出来（概况：' + (await text(page, '#revSum')) + '）');
    assert.equal(await prop(page, 'document.getElementById("revBase").value'), 'cur', '下拉如实显示实际生效的对比对象');
    assert.equal(await text(page, '#revSum'), '相比版本 2，当前版本 +1 −1 行', '较早的在前、较晚的在后，行数如实');
    assert.equal(await page.locator('#revPreview .dl.add').count(), 1);
    assert.equal(await page.locator('#revPreview .dl.del').count(), 1);
    assert.match(await text(page, '#revPreview .dl.add .txt'), /第八行（新）/, '新增的行来自较晚的那一版（方向不能反）');
    assert.match(await text(page, '#revPreview .dl.del .txt'), /第八行（旧）/);
    assert.equal(await page.locator('#revPreview .dl-skip').count(), 1, '中间 ≥ 6 行未改动折叠成一个按钮');
    assert.equal(await page.locator('#revPreview .dl-skip').getAttribute('data-n'), '9', '按钮写明折叠了几行');
    assert.equal(await page.locator('#revPreview .dl').count(), 3, '折叠时只画 1 删 + 1 增 + 1 行收尾');
    assert.equal(await prop(page, 'document.querySelector("#revViewSeg [data-view=diff]").classList.contains("on")'), true,
      '切换条高亮「差异」');
    await click(page, '#revPreview .dl-skip');
    await until(page, () => document.querySelectorAll('#revPreview .dl').length === 12, null, '点开后的 12 行');
    assert.equal(await page.locator('#revPreview .dl-skip').count(), 0, '点开后不再折叠');
    assert.equal(await page.locator('#revPreview .dl.ctx').count(), 10, '9 行开头 + 1 行收尾');

    // ---- 4. 换对比对象：版本 1 → 版本 2；「较新一版」对版本 2 不存在，选项禁用 ----
    await page.selectOption('#revBase', 'older');
    await until(page, () => document.getElementById('revSum').textContent.indexOf('相比版本 1，版本 2') === 0, null, '换对比对象后的概况');
    // 版本 1 = [周会记录（旧名）, 空, 第一行, 旧结尾] → 版本 2 = [周会记录, 空, 一..七, 第八行（旧）, 收尾]：
    // 只有标题下面那个空行相同，删 3 增 10
    assert.equal(await text(page, '#revSum'), '相比版本 1，版本 2 +10 −3 行');
    assert.equal(await page.locator('#revPreview .dl.add').count(), 10);
    assert.equal(await page.locator('#revPreview .dl.del').count(), 3);
    assert.deepEqual(await page.locator('#revPreview .dl.del .txt').allTextContents(),
      ['周会记录（旧名）', '第一行', '旧结尾'], '标题的改动也出现在差异里');
    assert.equal(await page.locator('#revPreview .dl.add .txt').first().textContent(), '周会记录');
    assert.equal(await prop(page, 'document.querySelector("#revBase option[value=newer]").disabled'), true,
      '版本 2 的「较新一版」就是当前版本（重复项），不提供');
    assert.equal(await prop(page, 'document.querySelector("#revBase option[value=older]").disabled'), false);

    // ---- 4a. 记住的对比对象对所选版本不适用时退回「当前版本」：选版本 1（没有更旧的一版） ----
    await click(page, '#revList .rev-item:last-child');
    await until(page, () => document.getElementById('btnHistRestore').disabled === false, null, '选中版本 1'); // 渲染完成的信号
    assert.equal(await prop(page, 'document.getElementById("revBase").value'), 'cur',
      '记住的对比对象不适用时必须退回「当前版本」（实际生效的对比对象 = 当前版本，下拉如实显示）');
    assert.equal(await text(page, '#revSum'), '相比版本 1，当前版本 +10 −3 行', '退回当前版本后的概况');
    assert.equal(await prop(page, 'document.querySelector("#revBase option[value=older]").disabled'), true, '最旧一版没有「较旧一版」');
    assert.equal(await prop(page, 'document.querySelector("#revBase option[value=newer]").disabled'), false);
    // 行数核对：当前版本 = [周会记录, 空, 一..七, 第八行（新）, 收尾]（11 行），与版本 1 只有空行相同 → 删 3 增 10
    const sumA = await text(page, '#revSum');
    assert.ok(/相比版本 1，当前版本 \+10 −3 行/.test(sumA), '行数如实：' + sumA);
    assert.equal(await page.locator('#revPreview .dl.add').count(), 10);
    assert.equal(await page.locator('#revPreview .dl.del').count(), 3);

    // ---- 4b. 选「当前版本」：没有可比对象 ----
    await click(page, '#revList .rev-item:first-child');
    await until(page, () => document.getElementById('revViewSeg').hidden, null, '当前版本隐藏切换条');
    assert.equal(await prop(page, 'document.getElementById("btnHistRestore").disabled'), true, '当前版本不可回滚');
    assert.equal(await text(page, '#revSum'), '');
    assert.equal(await prop(page, 'document.getElementById("revBase").disabled'), true, '对比对象下拉禁用');

    // ---- 5a. 回滚打的是选中的那一版 ----
    await click(page, '#revList .rev-item:last-child');
    await until(page, () => !document.getElementById('btnHistRestore').disabled, null, '选中版本 1 后可回滚');
    await page.evaluate(() => restoreRevision());
    const post = await prop(page, '__calls.filter((c) => c.method === "POST").map((c) => c.path)');
    assert.deepEqual(post, ['/api/notes/n1/revisions/11/restore'], '回滚请求必须指向选中的版本 1');
    assert.equal(await prop(page, 'document.getElementById("historyModal").hidden'), true, '回滚成功后关闭弹窗');
    assert.equal(await text(page, '#toast'), '已回滚；回滚前的内容已存为历史版本');
    assert.deepEqual(await prop(page, '__saved'), ['n1'], '回滚后本地这篇笔记要重新标脏同步');

    // ---- 5b. 迟到的版本列表回包不得盖掉另一篇笔记的弹窗 ----
    await prop(page, 'window.__slow = { path: "/api/notes/n1/revisions" }');
    await page.evaluate(() => { openHistoryModal(); }); // n1 的列表请求被挂起
    await prop(page, 'window.__setNote("b1")');
    await page.evaluate(() => openHistoryModal());     // 期间切到 b1 并重新打开：立即返回「还没有历史版本」
    assert.equal(await text(page, '#histNoteTitle'), '另一篇');
    assert.match(await text(page, '#revList'), /还没有历史版本/);
    await prop(page, 'window.__slow.resolve({ items: window.__DATA.revs, current: { sourceText: "网页端" } })');
    await page.waitForTimeout(150);
    assert.match(await text(page, '#revList'), /还没有历史版本/, 'n1 迟到的列表不得渲染进 b1 的弹窗');
    assert.equal(await text(page, '#histNoteTitle'), '另一篇');

    // ---- 5c. 加载失败如实显示（不是「没有历史版本」） ----
    await prop(page, 'window.__fail = "/api/notes/b1/revisions"');
    await page.evaluate(() => openHistoryModal());
    assert.match(await text(page, '#revList'), /加载失败：网络异常（测试）/);
  });
}

browserChecks().then(() => console.log('NOTE_HISTORY_OK')).catch((e) => { console.error(e); process.exit(1); });
