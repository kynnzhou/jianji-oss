'use strict';
// 真页面、假接口：湖山各入口、两档主题、窄屏和多层取消必须一起成立。
const assert = require('node:assert/strict');
const { chromium } = require('@playwright/test');
const { fe, openRealPage, REAL_HOST } = require('./_fixture.cjs');
const user = { id: 'u', name: '小林', role: 'admin', status: 'active' };
const users = [user, { id: 'reader', name: '长名字'.repeat(12), role: 'member' }];
const notebooks = [{ id: 'nb', name: '旅行计划' }];
const notes = [{ id: 'n', notebookId: 'nb', title: '读书笔记', tags: ['随笔'], content: '## 小节\n\n正文', createdAt: Date.now(), updatedAt: Date.now() }];
const data = { ok: true, user, users, notebooks, notes, items: [], mode: 'invite' };
const respond = p => ({ status: 200, body: p.startsWith('/api/public/') ? { ok: true, ...notes[0] } : data });
const open = (browser, path, width, cb = respond) => openRealPage(browser, 'https://' + REAL_HOST, cb,
  { path, width, height: 780, init: "localStorage.setItem('jianji.theme','light')" });
async function check(app, selector) {
  const page = app.page;
  await page.locator(selector).first().waitFor({ state: 'visible', timeout: 5000 });
  await page.evaluate(() => document.fonts.ready);
  const bounds = await page.locator(selector).first().evaluate(el => ({
    width: el.clientWidth, content: el.scrollWidth, viewport: innerWidth,
    right: el.getBoundingClientRect().right, left: el.getBoundingClientRect().left,
  }));
  assert.ok(bounds.width + 1 >= bounds.content && bounds.left >= -1 && bounds.right <= bounds.viewport + 1,
    `${selector} 横向溢出：${JSON.stringify(bounds)}`);
  assert.deepEqual(app.errors, []);
}
async function palette(page) {
  for (const [name, ink] of [['dark', 'rgb(242, 236, 224)'], ['light', 'rgb(20, 46, 64)']]) {
    await page.evaluate(t => document.documentElement.dataset.theme = t, name);
    await page.waitForFunction(c => getComputedStyle(document.body).color === c, ink, { timeout: 2500 });
  }
}
async function run(browser) {
  for (const file of ['lake.css', 'lake-workspace.css', 'lake.webp', 'lake-sun.svg', 'admin-details.js']) {
    assert.ok(fe('sw.js').includes(`'/${file}'`), '离线资源缺失：' + file);
  }
  for (const file of ['admin.js', 'admin-details.js', 'admin-registration.js', 'ui.js', 'events-workflow.js']) {
    assert.ok(fe(file).trim().split('\n').length <= 300, file);
  }
  const login = await open(browser, '/', 320, path => path === '/api/me' ? { status: 401, body: {} } : respond(path));
  await check(login, '.auth-card');
  await palette(login.page);
  assert.equal(await login.page.locator('#authName').evaluate(el => el.labels[0].textContent), '用户名');
  assert.equal(await login.page.locator('#btnAuthLogin').evaluate(el => el.offsetHeight), 46);
  for (const [button, heading] of [['#btnShowForgot', '忘记密码'], ['#btnForgotBack', '登录'], ['#btnShowRegister', '创建账号']]) {
    await login.page.locator(button).click();
    assert.deepEqual(await login.page.locator('.auth-card h2:visible').allTextContents(), [heading]);
    await check(login, '.auth-card');
  }
  await login.context.close();
  const work = await open(browser, '/', 1440);
  await check(work, '.note-row');
  await work.page.locator('.notebook-item').first().click();
  assert.equal(await work.page.locator('#noteListTitle').innerText(), '旅行计划');
  await work.page.locator('.note-item').first().click();
  await work.page.locator('#btnShare').click();
  await check(work, '#shareBox');
  await work.page.locator('#btnShareClose').click();
  await work.page.locator('#btnUserManage').click();
  await check(work, '.settings-center');
  await work.page.setViewportSize({ width: 360, height: 740 });
  for (const tab of ['security', 'ai', 'data', 'dev', 'about']) {
    await work.page.locator(`.settings-nav-item[data-ac="${tab}"]`).click();
    await check(work, '.settings-content');
  }
  await work.page.evaluate(() => { uiPrompt({ title: '测试', label: '标题' }); });
  await check(work, '.ui-dlg');
  await work.page.keyboard.press('Escape');
  await check(work, '.settings-center');
  await work.page.keyboard.press('Escape');
  assert.equal(await work.page.locator('#userManageModal').isVisible(), false);
  await work.context.close();
  const admin = await open(browser, '/admin.html', 320);
  await check(admin, '#uRows .rowacts');
  await check(admin, '.ac-main');
  await palette(admin.page);
  assert.equal(await admin.page.locator('.ac-nav-it .ic').count(), 4);
  const first = admin.page.locator('#uRows [data-a="detail"]').first();
  await first.click();
  await check(admin, '.ac-drawer');
  await admin.page.evaluate(() => { window.result = promptDlg({ title: '第二层', label: '输入' }); });
  await admin.page.keyboard.press('Tab');
  await admin.page.keyboard.press('Escape');
  assert.equal(await admin.page.evaluate(() => window.result), null);
  await check(admin, '.ac-drawer');
  await admin.page.keyboard.press('Escape');
  assert.equal(await admin.page.locator('.ac-mask').count(), 0);
  assert.ok(await first.evaluate(el => el === document.activeElement));
  await admin.context.close();
  for (const [path, el, cb] of [['/mobile.html', '.m-page'], ['/share.html?t=demo', '.body'],
    ['/share.html?t=demo', '.pass-box', () => ({ status: 401, body: {} })], ['/share.html', '.err']]) {
    const app = await open(browser, path, 320, cb);
    await check(app, el);
    await palette(app.page);
    await app.context.close();
  }
}
(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try { await run(browser); console.log('LAKE_UI_OK'); } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
