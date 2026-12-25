'use strict';

/* Round50 回归：「个人 AI 服务限制」管理员卡
 * （tests/fixtures/design/round50-personal-ai-private-switch.html 方案 A）。
 * 钉住的不变量：
 *  1. 卡在管理员区（#aiAdminSection）内、「对话服务」卡之后 → 普通成员看不到；标记与文案
 *     与设计稿逐字一致；
 *  2. 回填：管理员读到服务端值；读取失败时如实说明，且保存时不碰这个字段
 *     （绝不用控件默认值把服务端的「已允许」覆盖成关）；
 *  3. 拨动开关：说明文字与「注意」配色联动（浅色/深色都要生效）；
 *  4. 保存：只提交真正改过的值；成员视角不提交；
 *  5. 保存时序：个人 AI 服务在管理员配置保存成功之后才提交——「允许填服务器本机地址」
 *     开关要先生效，同一次保存里填的本机地址才过得了我方校验；管理员配置失败时个人服务
 *     不提交、弹窗不关、如实提示；
 *  6. 接线：index.html 挂卡与脚本、sw.js 预缓存含新模块且版本已升、style.css 有提醒配色、
 *     chat.js 的回填与保存都带上开关、后端拒绝提示指向开关而不是配置文件。
 * 页面用真实 index.html + 真实 CSS（页面脚本不加载），再内联真实的 ai-admin-limits.js 与
 * chat.js 的 saveChatSettings；apiFetch 换成可控制先后的桩。浏览器用本机 Edge 无头。 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('@playwright/test');

const root = path.resolve(__dirname, '..', '..');
const fe = (f) => fs.readFileSync(path.join(root, 'frontend', f), 'utf8');
const lines = (s) => s.split(/\r?\n/).length;

/* 取出「个人 AI 服务限制」这张卡的完整 <section>（真实页面与设计稿共用同一截取口径） */
function cardIn(html) {
  const i = html.indexOf('<h4>个人 AI 服务限制</h4>');
  assert.ok(i > 0, '页面里必须有「个人 AI 服务限制」卡');
  const start = html.lastIndexOf('<section class="settings-card', i);
  return html.slice(start, html.indexOf('</section>', i) + '</section>'.length);
}

function wiringChecks() {
  const indexHtml = require('./_fixture.cjs').settingsMarkup();
  const adminOpen = indexHtml.indexOf('<div id="aiAdminSection" hidden>');
  const adminClose = indexHtml.indexOf('<div class="settings-note">检索与调用均在服务器完成', adminOpen);
  const card = cardIn(indexHtml);
  const cardAt = indexHtml.indexOf(card);
  assert.ok(adminOpen > 0 && cardAt > adminOpen && cardAt < adminClose,
    '卡必须落在管理员区（#aiAdminSection）内——普通成员看不到');
  const chatCardAt = indexHtml.indexOf('<h4>对话服务</h4>');
  assert.ok(chatCardAt > 0 && cardAt > chatCardAt && cardAt - chatCardAt < 2400, '卡必须紧跟在「对话服务」卡之后');
  assert.ok(card.includes('settings-admin-badge'), '卡头要带「管理员」徽章');

  // 与设计稿（方案 A）逐字一致：只允许比稿内多一句初始占位（稿内由脚本立即填充）
  const draft = fs.readFileSync(path.join(root, 'tests', 'fixtures', 'design', 'round50-personal-ai-private-switch.html'), 'utf8');
  const norm = (s) => s.replace(/\r\n/g, '\n');   // 工作区行尾混杂（LF / CRLF 都有），只比内容
  const draftCard = norm(cardIn(draft)).replace(' data-variant-only="A"', '');
  assert.equal(norm(card).replace('>读取中…</div>', '></div>'), draftCard, '卡的标记与文案必须与设计稿方案 A 逐字一致');

  assert.ok(indexHtml.includes('<script src="ai-admin-limits.js"></script>'), 'ai-admin-limits.js 必须入列加载');
  assert.ok(indexHtml.indexOf('<script src="chat.js"></script>') < indexHtml.indexOf('<script src="ai-admin-limits.js"></script>'),
    'ai-admin-limits.js 在 chat.js 之后加载（挂钩由 chat.js 运行时调用）');
  const sw = fe('sw.js');
  assert.ok(sw.includes("'/ai-admin-limits.js'"), 'sw.js 预缓存必须含 ai-admin-limits.js');
  assert.ok(sw.includes('jianji-static-v100'), '资产改动必须升 SW 缓存版本（此钉随每次 SW bump 同步更新）');
  assert.ok(fe('style.css').includes('.settings-note-warn'), 'style.css 必须有打开后的提醒配色');
  const chatJs = fe('chat.js');
  assert.ok(/function renderAiSettingsMeta\(d\) \{[\s\S]*?renderAiAdminLimits\(d && d\.canEdit \? d : null\)/.test(chatJs),
    'chat.js 回填管理员卡时必须带上开关，且非管理员不回填');
  assert.ok(/async function saveChatSettings\(\) \{[\s\S]*?collectAiAdminLimits\(\)/.test(chatJs),
    'chat.js 保存时必须带上开关的改动');
  const limits = fe('ai-admin-limits.js');
  assert.ok(lines(limits) <= 300, `ai-admin-limits.js 超过 300 行（${lines(limits)}），必须先拆`);

  // 后端拒绝提示指向设置里的开关，不再让人去改配置文件
  const py = fs.readFileSync(path.join(root, 'backend', 'main.py'), 'utf8');
  const msg = (py.match(/_PERSONAL_UPSTREAM_LOOPBACK_MSG = \(([\s\S]*?")\)/) || [])[1];
  assert.ok(msg && msg.includes('请管理员打开「允许填服务器本机地址」'), '后端的本机地址拒绝提示必须指向设置里的开关');
  assert.ok(msg && !msg.includes('config.yaml'), '拒绝提示不该再让成员去改配置文件');
  assert.ok(/personalAllowPrivate: Optional\[bool\] = None/.test(py), '后端 /api/ai/config 必须接受 personalAllowPrivate');
}

/* 真实 index.html：样式指向真实文件，页面脚本保持相对路径（临时目录下不存在 → 不会加载、不会执行）；
 * 末尾内联真实 ai-admin-limits.js 与 chat.js 的 saveChatSettings，外加可控制先后的 apiFetch 桩 */
function fixture() {
  const indexHtml = require('./_fixture.cjs').settingsMarkup();
  const chatJs = fe('chat.js');
  const saveFn = chatJs.slice(chatJs.lastIndexOf('async function saveChatSettings()'));
  assert.ok(saveFn.startsWith('async function saveChatSettings()'), 'chat.js 里必须找得到 saveChatSettings');
  assert.equal(/\n(?:async )?function /.test(saveFn.slice(1)), false,
    'saveChatSettings 之后的源码不该再含别的函数声明（本测试整段内联它）');
  const abs = (m, href) => m.replace(href, 'file:///' + path.join(root, 'frontend', href).replace(/\\/g, '/'));
  const html = indexHtml.replace(/<link rel="stylesheet" href="([^"]+)">/g, abs);
  const k = html.lastIndexOf('</body>');
  return html.slice(0, k) + `<script>
    var __calls = [], __gates = {}, __toasts = [];
    function $(sel) { return document.querySelector(sel); }
    function apiFetch(p, opts) {
      __calls.push({ path: p, method: (opts && opts.method) || 'GET', body: opts && opts.body });
      const g = __gates[p];
      return g ? g.promise : Promise.resolve({ ok: true });
    }
    function toast(m) { __toasts.push(String(m)); }
    function setChatStatus() {}
    async function loadAiServerConfig() {}
    function closeChatSettings() { $('#userManageModal').hidden = true; }
    var collectAiPersonal = function () { return null; };
${fe('ai-admin-limits.js')}
${saveFn}
    window.__gate = function (p) {
      var g = {};
      g.promise = new Promise(function (res, rej) { g.resolve = res; g.reject = rej; });
      __gates[p] = g;
      return g;
    };
    window.__state = function () {
      var sw = $('#aiPersonalAllowPrivate'), meta = $('#aiPersonalAllowMeta');
      return { checked: sw.checked, metaClass: meta.className, metaText: meta.textContent, collect: collectAiAdminLimits() };
    };
    window.__tick = function () { return new Promise(function (r) { setTimeout(r, 40); }); };
    window.__paths = function () { return __calls.map(function (c) { return c.path; }); };
    window.__look = function () {
      var meta = $('#aiPersonalAllowMeta'), cs = getComputedStyle(meta), b = meta.querySelector('b');
      return { bg: cs.backgroundColor, border: cs.borderTopColor, bold: b ? getComputedStyle(b).color : '' };
    };
  </script>
` + html.slice(k);
}

const META_OFF = '已关闭（默认）：成员不能把个人 AI 服务填成服务器本机地址。模型服务和简记装在同一台机器上时再打开。';
const META_ON = '已允许：任何成员都可以让简记服务器去访问本机上的服务。只在对成员都信任时打开。';
const META_UNKNOWN = '未能读取当前状态，这次保存不会改动它；请关闭设置后重新打开。';

/* 页面必须从磁盘上的 file:// 打开：内联页面（about:blank）不允许加载本地样式文件，
 * 真实 CSS 不生效，配色断言就无从比起。临时文件放在系统临时目录——页面里各脚本的相对
 * 路径在那儿都不存在，于是不会加载、不会执行。 */
async function browserChecks(html) {
  const tmp = path.join(os.tmpdir(), `ai-admin-limits-${process.pid}-${Date.now()}.html`);
  fs.writeFileSync(tmp, html);
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.goto('file:///' + tmp.replace(/\\/g, '/'));
    await page.waitForFunction(() => typeof saveChatSettings === 'function');

    // ---- 1. 成员看不到：卡随管理员区一起隐藏；管理员打开管理员区后才可见 ----
    // 「看得到」= 实际渲染出盒子（祖先隐藏时元素自身的 display 计算值并不会变成 none）
    const vis = await page.evaluate(() => {
      const shown = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
      $('#userManageModal').hidden = false;
      $('#acAi').hidden = false;                       // 真实页面由 acSwitchTab('ai') 打开 AI 页签
      const sw = $('#aiPersonalAllowPrivate');
      const box = () => [sw.closest('.switch'), $('#aiPersonalAllowMeta')].map(shown);   // 原生复选框本身被样式隐藏，量可视部分
      const asMember = box().some(Boolean);
      $('#aiAdminSection').hidden = false;
      return { asMember, asAdmin: box().every(Boolean) };
    });
    assert.equal(vis.asMember, false, '普通成员看不到这张卡（它在管理员区内，随管理员区隐藏）');
    assert.equal(vis.asAdmin, true, '管理员能看到这张卡（开关与说明都渲染出来）');

    // ---- 2 + 3. 回填与联动（浅色）：关 → 开 → 关 ----
    const light = await page.evaluate(() => {
      renderAiAdminLimits({ canEdit: true, personalAllowPrivate: false });
      const off = Object.assign(__state(), { look: __look() });
      $('#aiPersonalAllowPrivate').click();
      const on = Object.assign(__state(), { look: __look() });
      $('#aiPersonalAllowPrivate').click();
      return { off, on, back: __state() };
    });
    assert.equal(light.off.checked, false);
    assert.equal(light.off.metaClass, 'modal-info');
    assert.equal(light.off.metaText, META_OFF);
    assert.deepEqual(light.off.collect, null, '没改动就不提交');
    assert.equal(light.on.checked, true);
    assert.equal(light.on.metaClass, 'modal-info settings-note-warn', '打开后说明换成提醒样式');
    assert.equal(light.on.metaText, META_ON);
    assert.deepEqual(light.on.collect, { personalAllowPrivate: true }, '改动了才提交，且只提交这一个字段');
    assert.notEqual(light.on.look.bg, light.off.look.bg, '打开后说明底色必须是提醒色');
    assert.notEqual(light.on.look.border, light.off.look.border, '打开后说明边框必须是提醒色');
    assert.ok(light.on.look.bold, '「已允许」三个字要加粗强调');
    assert.deepEqual([light.back.checked, light.back.metaClass, light.back.collect], [false, 'modal-info', null], '拨回去一切复原');

    // ---- 3b. 深色主题下提醒配色同样生效 ----
    const dark = await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'dark');
      renderAiAdminLimits({ canEdit: true, personalAllowPrivate: false });
      const off = __look();
      $('#aiPersonalAllowPrivate').click();
      const on = __look();
      $('#aiPersonalAllowPrivate').click();
      document.documentElement.setAttribute('data-theme', 'light');
      return { off, on };
    });
    assert.notEqual(dark.on.bg, dark.off.bg, '深色主题下打开后底色也必须是提醒色');
    assert.notEqual(dark.on.border, dark.off.border, '深色主题下打开后边框也必须是提醒色');

    // ---- 2b. 服务端已是「已允许」：原样回填 ----
    const on = await page.evaluate(() => { renderAiAdminLimits({ canEdit: true, personalAllowPrivate: true }); return __state(); });
    assert.deepEqual([on.checked, on.metaClass, on.metaText, on.collect], [true, 'modal-info settings-note-warn', META_ON, null],
      '服务端已允许时开关为开、说明为提醒文案，且不产生提交');

    // ---- 2c. 读取失败：如实说明；拨动后保存也不碰这个字段 ----
    const unknown = await page.evaluate(() => {
      renderAiAdminLimits(null);
      const a = __state();
      $('#aiPersonalAllowPrivate').click();
      const b = __state();
      return { a, b };
    });
    assert.equal(unknown.a.checked, false);
    assert.equal(unknown.a.metaClass, 'modal-info');
    assert.equal(unknown.a.metaText, META_UNKNOWN);
    assert.deepEqual(unknown.b.collect, null, '没读到服务端值时绝不提交（否则会把服务端的「已允许」覆盖成关）');

    // ---- 5. 保存时序：开关 + 本机地址同一次保存 ----
    const flow = await page.evaluate(async () => {
      $('#userManageModal').hidden = false;
      $('#aiAdminSection').hidden = false;
      renderAiAdminLimits({ canEdit: true, personalAllowPrivate: false });
      __calls.length = 0; __toasts.length = 0;
      $('#aiPersonalAllowPrivate').click();                                  // 打开开关
      collectAiPersonal = () => ({ mode: 'custom', baseUrl: 'http://127.0.0.1:11434/v1', model: 'm' });
      const g = __gate('/api/ai/config');                                    // 管理员配置先悬着
      const done = saveChatSettings();
      await __tick();
      const before = __paths();
      const cfg = __calls.filter((c) => c.path === '/api/ai/config')[0];
      g.resolve({ ok: true });
      await done;
      return { before, after: __paths(), cfgBody: cfg && cfg.body, toasts: __toasts.slice(), modalHidden: $('#userManageModal').hidden };
    });
    assert.deepEqual(flow.before, ['/api/ai/prefs', '/api/ai/config'], '管理员配置保存完成前，个人服务不得提交');
    assert.deepEqual(flow.after, ['/api/ai/prefs', '/api/ai/config', '/api/ai/personal'], '个人服务必须在管理员配置之后提交');
    assert.equal(flow.cfgBody.personalAllowPrivate, true, '开关的改动要随管理员配置一起提交');
    assert.deepEqual(flow.toasts, ['设置已保存']);
    assert.equal(flow.modalHidden, true, '保存成功后关闭设置');

    // ---- 5b. 管理员配置失败：个人服务不提交、弹窗不关、如实提示 ----
    const failed = await page.evaluate(async () => {
      __calls.length = 0; __toasts.length = 0;
      $('#userManageModal').hidden = false;
      renderAiAdminLimits({ canEdit: true, personalAllowPrivate: false });
      $('#aiPersonalAllowPrivate').click();
      collectAiPersonal = () => ({ mode: 'custom', baseUrl: 'http://127.0.0.1:11434/v1', model: 'm' });
      const g = __gate('/api/ai/config');
      const done = saveChatSettings();
      await __tick();
      const reason = '这项设置没能写入配置文件，本次没有生效（请检查 config.yaml 是否可写）';
      g.reject(new Error(reason));
      await done;
      return { paths: __paths(), toasts: __toasts.slice(), modalHidden: $('#userManageModal').hidden };
    });
    assert.deepEqual(failed.paths, ['/api/ai/prefs', '/api/ai/config'], '管理员配置失败时个人服务不提交');
    assert.deepEqual(failed.toasts, ['这项设置没能写入配置文件，本次没有生效（请检查 config.yaml 是否可写）'], '如实显示失败原因');
    assert.equal(failed.modalHidden, false, '失败时设置不关闭，改动还在');

    // ---- 4. 开关没改动：不提交这个字段 ----
    const untouched = await page.evaluate(async () => {
      $('#userManageModal').hidden = false;
      renderAiAdminLimits({ canEdit: true, personalAllowPrivate: true });
      collectAiPersonal = () => null;
      __calls.length = 0;
      await saveChatSettings();
      const c = __calls.filter((x) => x.path === '/api/ai/config')[0];
      return c ? c.body : null;
    });
    assert.ok(untouched, '管理员保存时照常提交管理员配置');
    assert.equal('personalAllowPrivate' in untouched, false, '开关没改动就不提交这个字段（不产生无意义的写与审计）');

    // ---- 4b. 成员视角：不提交管理员配置；个人服务照常直接提交 ----
    const member = await page.evaluate(async () => {
      __calls.length = 0;
      $('#userManageModal').hidden = false;
      $('#aiAdminSection').hidden = true;                                    // 普通成员：管理员区隐藏
      $('#aiPersonalAllowPrivate').click();                                  // 即便开关被拨动也不该提交
      collectAiPersonal = () => ({ model: 'm3' });
      await saveChatSettings();
      return __paths();
    });
    assert.deepEqual(member, ['/api/ai/prefs', '/api/ai/personal'], '成员视角：不提交管理员配置，个人服务直接提交');

    assert.deepEqual(errors, [], '页面不得有脚本错误');
  } finally {
    await browser.close();
    fs.rmSync(tmp, { force: true });
  }
}

async function main() {
  wiringChecks();
  await browserChecks(fixture());
  console.log('AI_ADMIN_LIMITS_OK');
}

main().catch((e) => { console.error(e); process.exit(1); });
