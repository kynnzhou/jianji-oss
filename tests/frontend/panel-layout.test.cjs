'use strict';

/* 守卫（真实浏览器 + 真实 CSS）：2026-11-29 走查发现的三个布局问题，修掉后钉住。
 *  1. AI 面板开着时盖住编辑器右上角的「置顶 / 分享 / 更多」和工具栏靠右的按钮
 *     → 面板开着时编辑器头部与工具栏的右缘贴着面板左侧；放不下就逐行折，不许钻到面板下面；
 *  2. 手机宽度上逛一圈再拉回桌面宽度，笔记本栏 / 笔记列表 / AI 面板按手机上的导航结果保持折叠
 *     → 手机上「当前在哪一栏」只记在 #app[data-m-pane]，不碰桌面端的三个折叠开关；
 *  3. AI 面板头部的状态行在 340px 下被拆成两行 → 固定一行，放不下末尾省略、全文在 title。
 * 页面 = 真实 index.html + 真实 CSS，真实加载 events-panels.js / ai-models.js，chat.js 里的状态行函数逐字截出。 */

const assert = require('node:assert/strict');
const { fe, fnSource, buildPage, withPage } = require('./_fixture.cjs');

const LOAD = ['panel-tabs.js', 'workspace-layout.js', 'events-panels.js', 'ai-models.js'];
const extra = fnSource('frontend/chat-session.js', 'let chatStatusText', 'function updateSendState() {');

function setup() {
  window.renderEditor = () => {};
  window.currentNote = () => null;
  window.aiServerConfigured = true;
  window.__respond = (rec) => (rec.path === '/api/ai/models' ? { items: window.__models || [] } : { ok: true });
  // initPanelBindings 绑定时会引用到的、与本题无关的动作
  window.openGraph = function () {}; window.openReview = function () {}; window.bindBusyClick = function () {};
}

const init = '(' + setup.toString() + ')();';
const prop = (page, js) => page.evaluate(js);
const settle = (page) => page.waitForTimeout(320);   // 面板 / 头部的 0.2s 过渡
const click = (page, sel) => page.evaluate((s) => document.querySelector(s).click(), sel);

/* 面板开着时：头部每个控件与工具栏最后一个按钮都要整个落在面板左侧，且中心点命中自己 */
const MEASURE = `(() => {
  const chat = document.getElementById('paneChat').getBoundingClientRect();
  const tb = document.querySelector('.editor-toolbar');
  tb.scrollLeft = tb.scrollWidth;   // 工具栏横向滚到最右
  const check = (el) => {
    const b = el.getBoundingClientRect();
    const hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
    return { left: b.left, right: b.right, top: b.top, bottom: b.bottom, centerOk: !!(hit && (hit === el || el.contains(hit))), clear: b.right <= chat.left + 0.5 };
  };
  const sels = ['#btnToggleNotes', '#btnToggleChat', '#btnCommandPalette', '#modeSwitch button[data-mode="preview"]',
    '#btnPin', '#btnShare', '#btnEditorMore', '.editor-toolbar .tb:last-of-type'];
  const header = document.querySelector('.editor-header').getBoundingClientRect();
  // 头部折成了几行：按子元素的纵向是否重叠归并（同一行里各控件高度不同、顶边并不对齐）
  const rs = [...document.querySelectorAll('.editor-header > *')].map((e) => e.getBoundingClientRect()).filter((b) => b.width > 0).sort((a, b) => a.top - b.top);
  let rows = 0, bottom = -1;
  for (const b of rs) { if (b.top >= bottom - 0.5) { rows++; bottom = b.bottom; } else bottom = Math.max(bottom, b.bottom); }
  const chatEl = document.getElementById('paneChat'), chatCs = getComputedStyle(chatEl);
  return { editorRight: header.right, chatLeft: chat.left, chatOpen: chat.width > 0 && chat.left < innerWidth && chatCs.visibility !== 'hidden',
    headerH: header.height, headerW: header.width, editorW: document.querySelector('.pane-editor').getBoundingClientRect().width, rows,
    items: sels.map((s) => Object.assign({ s }, check(document.querySelector(s)))) };
})()`;

const PANES = `(() => {
  const app = document.getElementById('app');
  const box = (sel) => { const el = document.querySelector(sel), b = el.getBoundingClientRect();
    return { left: Math.round(b.left), right: Math.round(b.right), width: Math.round(b.width), visibility: getComputedStyle(el).visibility }; };
  return { vw: innerWidth, cls: app.className, mPane: app.dataset.mPane, navOn: [...document.querySelectorAll('#mobileNav button.on')].map((b) => b.dataset.pane),
    notebooks: box('.pane-notebooks'), notes: box('.pane-notes'), chat: box('#paneChat') };
})()`;

const STATUS = `(() => {
  const el = document.getElementById('chatStatus'), b = el.getBoundingClientRect(), cs = getComputedStyle(el);
  const lh = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.4;
  return { text: el.textContent, title: el.title, lines: el.getClientRects().length, height: b.height, lineHeight: lh,
    cut: el.scrollWidth > el.clientWidth + 1, selHidden: document.getElementById('chatModelSel').hidden };
})()`;

async function browserChecks() {
  await withPage(buildPage({ load: LOAD, init, extra }), 'panel-layout', async (page) => {
    await page.waitForFunction(() => typeof showMobilePane === 'function' && typeof setChatStatus === 'function');
    await prop(page, 'initPanelBindings();');
    await page.setViewportSize({ width: 1440, height: 900 });
    await settle(page);

    // ---- 1. 面板开着：头部的按钮与工具栏都在面板左侧，点得到 ----
    const closed = await prop(page, MEASURE);
    assert.equal(closed.chatOpen, false, '默认 AI 面板收起');
    assert.equal(closed.headerW, closed.editorW, '面板收起时头部占满编辑器宽度（不让位）');
    for (const w of [1440, 1280, 1100, 1024]) {
      await page.setViewportSize({ width: w, height: 900 });
      await click(page, '#btnToggleChat');
      await settle(page);
      const m = await prop(page, MEASURE);
      assert.equal(m.chatOpen, true, w + '：点了切换按钮面板要打开');
      assert.equal(m.headerW, m.editorW, w + '：并排布局的头部占满编辑器');
      assert.equal(m.editorRight, m.chatLeft, w + '：正文和助手并排，头部右缘贴着面板');
      assert.equal(m.chatLeft, w - 340, w + '：助手保留完整输入宽度');
      const bad = m.items.filter((i) => !(i.clear && i.centerOk));
      assert.deepEqual(bad.map((i) => `${i.s} right=${i.right} panel=${m.chatLeft} ${i.centerOk ? '' : '中心点被盖'}`), [],
        w + '：面板开着时头部控件与工具栏最后一个按钮都必须整个在面板左侧且点得到');
      assert.ok(m.rows >= 1 && m.rows <= 3, w + '：头部可折行，不能挤占正文');
      await click(page, '#btnToggleChat');
      await settle(page);
    }
    // 收起后头部回到原样；专注模式下面板不显示，头部不让位
    await page.setViewportSize({ width: 1440, height: 900 });
    await settle(page);
    const back = await prop(page, MEASURE);
    assert.equal(back.headerW, back.editorW, '面板收起后头部恢复占满');
    assert.ok(Math.abs(back.items[6].right - (1440 - 16)) < 1, '「更多」回到编辑器右上角');
    await prop(page, "document.getElementById('app').classList.add('focus-mode'); document.getElementById('btnToggleChat').click();");
    await settle(page);
    const focus = await prop(page, MEASURE);
    assert.equal(focus.chatOpen, false, '专注模式下面板不显示');
    assert.equal(focus.headerW, 760, '专注模式下头部与正文居中对齐');
    await prop(page, "document.getElementById('app').classList.remove('focus-mode');");
    await settle(page);   // 回到默认：AI 面板收起

    // ---- 2. 手机宽度往返：桌面端的三个折叠开关不被改动 ----
    await click(page, '#btnToggleNotebooks');   // 桌面端把笔记本栏折起来（用户的桌面布局偏好）
    await settle(page);
    const desktopCls = await prop(page, 'document.getElementById("app").className');
    assert.equal(desktopCls, 'app chat-hidden left-hidden');
    await page.setViewportSize({ width: 390, height: 844 });
    await settle(page);
    // 刚到手机宽度、还没记过在哪一栏：只显示编辑器（三栏都在屏幕外）
    const fresh = await prop(page, PANES);
    assert.equal(fresh.mPane, undefined, '没记过在哪一栏');
    assert.deepEqual([fresh.notebooks.right <= 0, fresh.notes.right <= 0, fresh.chat.left >= fresh.vw], [true, true, true],
      '手机上没记过在哪一栏时只显示编辑器');
    // 真实的三个折叠按钮 + 面板上的收起按钮（手机语义：切到 / 切回那一栏）
    await click(page, '#btnToggleNotes'); await settle(page);
    assert.equal((await prop(page, PANES)).mPane, 'mid', '手机上点「显示/隐藏笔记列表」：从编辑器切到笔记列表');
    assert.equal((await prop(page, PANES)).notes.left, 0);
    await click(page, '#btnToggleNotes'); await settle(page);
    assert.equal((await prop(page, PANES)).mPane, 'editor', '再点一次：回到编辑器');
    await prop(page, "showMobilePane('notebooks')");
    await settle(page);
    const nb = await prop(page, PANES);
    assert.equal(nb.mPane, 'notebooks');
    assert.equal(nb.cls, desktopCls, '手机导航只写 data-m-pane，不碰桌面端的折叠开关');
    assert.deepEqual([nb.notebooks.left, nb.notebooks.width, nb.notes.right <= 0, nb.chat.left >= nb.vw], [0, 390, true, true], '手机上一次只显示一栏：笔记本栏');
    assert.deepEqual(nb.navOn, ['notebooks'], '底部导航高亮当前这一栏');
    await click(page, '#btnToggleNotes'); await settle(page);
    assert.equal((await prop(page, PANES)).mPane, 'mid', '从笔记本栏点「显示/隐藏笔记列表」：切到笔记列表');
    await click(page, '#btnToggleNotes'); await settle(page);
    assert.equal((await prop(page, PANES)).mPane, 'editor');
    await click(page, '#btnToggleChat'); await settle(page);
    const chatOn = await prop(page, PANES);
    assert.equal(chatOn.mPane, 'chat', '手机上点「显示/隐藏 AI 助手」：切到 AI 面板');
    assert.deepEqual([chatOn.chat.left, chatOn.chat.visibility, chatOn.notes.right <= 0], [0, 'visible', true], '手机上打开 AI 面板：整栏显示，笔记列表让开');
    await click(page, '#btnToggleChat'); await settle(page);
    assert.equal((await prop(page, PANES)).mPane, 'editor', '再点一次：回到编辑器');
    await click(page, '#btnToggleChat'); await settle(page);
    await click(page, '#btnChatClose'); await settle(page);
    assert.equal((await prop(page, PANES)).mPane, 'editor', '面板上的收起按钮在手机上 = 回到编辑器');
    assert.equal((await prop(page, PANES)).cls, desktopCls, '全程不改桌面端的折叠开关');
    await page.setViewportSize({ width: 1440, height: 900 });
    await settle(page);
    await prop(page, "showMobilePane('chat')");   // 桌面宽度下是空操作
    const home = await prop(page, PANES);
    assert.equal(home.cls, desktopCls, '拉回桌面宽度：折叠开关原样（笔记本栏仍是用户折起的状态）');
    assert.equal(home.mPane, 'editor', '桌面宽度下 showMobilePane 不生效');
    assert.deepEqual([home.notebooks.width, home.notes.left, home.notes.width, home.chat.left >= home.vw], [0, 0, 280, true],
      '拉回桌面宽度：笔记列表照常显示、AI 面板照常收起');
    // 桌面上打开的 AI 面板，手机上逛一圈回来还开着
    await click(page, '#btnToggleNotebooks');
    await click(page, '#btnToggleChat');
    await settle(page);
    const openCls = await prop(page, 'document.getElementById("app").className');
    await page.setViewportSize({ width: 390, height: 844 });
    await prop(page, "showMobilePane('editor')");
    await page.setViewportSize({ width: 1440, height: 900 });
    await settle(page);
    const backHome = await prop(page, PANES);
    assert.equal(backHome.cls, openCls, '桌面上开着的 AI 面板不因手机导航被关掉');
    assert.deepEqual([backHome.notebooks.width, backHome.chat.left], [232, 1100], '笔记本栏 232px 照常、AI 面板停在右侧 340px 处');
    await click(page, '#btnToggleChat');
    await settle(page);

    // ---- 3. 状态行固定一行 ----
    await click(page, '#btnToggleChat');
    await settle(page);
    await prop(page, 'setChatStatus();');
    assert.equal((await prop(page, STATUS)).text, '服务端检索 · 默认模型 · 流式', '没有模型下拉时状态行写明模型');
    await prop(page, "aiSessionModel = 'glm-5.3-flash-with-a-very-long-model-name'; setChatStatus();");
    const long = await prop(page, STATUS);
    assert.equal(long.text, '服务端检索 · glm-5.3-flash-with-a-very-long-model-name · 流式');
    assert.equal(long.lines, 1, '模型名再长也只占一行');
    assert.ok(long.height <= long.lineHeight + 1, '状态行高度 = 一行');
    assert.equal(long.cut, true, '放不下时省略');
    assert.equal(long.title, long.text, '全文放 title，悬停可看');
    await prop(page, "window.__models = ['shared-glm']; aiSessionModel = 'shared-glm';");
    await prop(page, 'void loadAiModels()');
    await page.waitForFunction(() => !document.getElementById('chatModelSel').hidden);
    const withSel = await prop(page, STATUS);
    assert.equal(withSel.selHidden, false);
    assert.equal(withSel.text, '服务端检索 · 流式', '模型下拉可见时状态行不再重复模型名（下拉里已有）');
    assert.equal(withSel.cut, false, '这时一行放得下，不省略');
    assert.equal(withSel.title, withSel.text);
    await prop(page, "setChatStatus('最近会话读取失败，当前显示本机历史');");
    assert.equal((await prop(page, STATUS)).lines, 1, '长提示也只占一行');
    await prop(page, "aiSessionModel = ''; window.__loaded = 0; window.__respond = function (rec) { if (rec.path === '/api/ai/models') window.__loaded++; return { items: ['shared-glm'] }; }; void loadAiModels();");
    await page.waitForFunction(() => window.__loaded === 1 && !document.getElementById('chatModelSel').hidden);
    assert.equal(await prop(page, 'document.getElementById("chatStatus").textContent'), '最近会话读取失败，当前显示本机历史',
      '模型列表刷新不冲掉正在显示的提示');
    await prop(page, 'setChatStatus()');
    assert.equal((await prop(page, STATUS)).text, '服务端检索 · 流式');
    await prop(page, 'aiServerConfigured = false; setChatStatus();');
    assert.equal((await prop(page, STATUS)).text, '服务端未配置 AI · 请联系管理员', '未配置 AI 的提示不变');
  });
}

function wiringChecks() {
  // 手机导航的唯一写入点只写 data-m-pane；三个折叠类名不再出现在它的函数体里
  const fn = fnSource('frontend/events-panels.js', 'function showMobilePane(pane) {', 'function closeEditorMore() {');
  assert.doesNotMatch(fn, /left-hidden|mid-hidden|chat-hidden/, 'showMobilePane 不得再改桌面端的折叠开关');
  assert.match(fn, /dataset\.mPane = pane/, 'showMobilePane 只记 #app[data-m-pane]');
  const panels = fe('events-panels.js');
  // 三个类名在 events-panels.js 里只剩桌面端的切换开关（都在 else 分支里：手机分支走 showMobilePane）
  assert.deepEqual(panels.match(/\$\('#app'\)\.classList\.(?:toggle|add|remove)\('[a-z-]+'\)/g),
    ["$('#app').classList.toggle('left-hidden')", "$('#app').classList.toggle('mid-hidden')", "$('#app').classList.toggle('chat-hidden')", "$('#app').classList.add('chat-hidden')"],
    '三个折叠类名只许用于桌面端的切换开关');
  for (const call of ["else $('#app').classList.toggle('left-hidden');", "else $('#app').classList.toggle('mid-hidden');",
    "else $('#app').classList.toggle('chat-hidden');", "else $('#app').classList.add('chat-hidden');"])
    assert.ok(panels.includes(call), '折叠开关只能挂在桌面分支：' + call);
  // 手机端的 CSS 按 data-m-pane 显示对应的那一栏，不再按三个折叠类
  const css = fe('style.css');
  const mobile = css.slice(css.indexOf('@media (max-width: 768px) {', css.indexOf('移动端 ≤768px')));
  for (const pane of ['notebooks', 'mid', 'chat']) assert.match(mobile, new RegExp(`\\.app\\[data-m-pane="${pane}"\\] \\.pane-`), `手机端 CSS 必须按 data-m-pane="${pane}" 显示对应栏`);
  assert.doesNotMatch(mobile, /\.app:not\(\.(left|mid|chat)-hidden\)/, '不再用「没有某个折叠类」来表达手机上显示哪一栏');
  // 状态行：setChatStatus 同步写 title；模型下拉重画后跟着重画
  const chat = fnSource('frontend/chat-session.js', 'let chatStatusText', 'function updateSendState() {');
  assert.match(chat, /el\.title = el\.textContent/, 'setChatStatus 必须把全文写进 title');
  assert.match(fnSource('frontend/ai-models.js', 'function renderModelSelects() {', 'async function loadAiModels() {'), /refreshChatStatus\(\)/,
    'renderModelSelects 必须让状态行跟着重画');
  assert.match(css, /\.chat-header-text span \{[\s\S]{0,200}white-space: nowrap; overflow: hidden; text-overflow: ellipsis;/, '状态行固定一行、放不下省略');
  assert.ok(fe('workflow.css').includes('#app:not(.chat-hidden) .pane-chat { position: static;'), '桌面面板并排布局');

}

wiringChecks();
browserChecks().then(() => console.log('PANEL_LAYOUT_OK')).catch((e) => { console.error(e); process.exit(1); });
