'use strict';
// 运行正式预编译包，只有 API 使用样例数据。剪贴板也只写入测试页内存。
const assert = require('node:assert/strict');
const { chromium, expect } = require('@playwright/test');
const { fe, openRealPage, REAL_HOST } = require('./_fixture.cjs');
const me = { id: 'me', name: '小林', role: 'admin', status: 'active' };
const member = { id: 'u', name: 'reader', displayName: '江南', role: 'user', aiEnabled: false };
const users = [me, member, { id: 'v', name: '停用成员', role: 'user', status: 'disabled' }];
const opts = { path: '/admin.html', init: `Object.defineProperty(navigator, 'clipboard', {
  value: { writeText: async text => { window.copied = text; } }
})` };
const origin = `https://${REAL_HOST}`;
const ok = body => ({ status: 200, body: { ok: true, ...body } });
async function run(browser) {
  assert.ok(fe('sw.js').includes("'/vendor/jianji-ui/admin.js'"));
  assert.ok(!fe('index.html').includes('vendor/jianji-ui/admin.js'), '笔记主界面不能加载控制台包');
  assert.ok(fe('vendor/jianji-ui/admin.js').includes('Permission is hereby granted'));
  for (const result of [ok({ user: member }), { status: 401, body: {} }]) {
    const denied = await openRealPage(browser, origin, () => result, opts);
    await expect(denied.page.locator('#gateNoAuth')).toBeVisible();
    assert.deepEqual(denied.calls.map(c => c.path), ['/api/me']);
    await expect(denied.page.locator('#btnNewUser')).toHaveCount(0);
    assert.deepEqual(denied.errors, []);
    await denied.context.close();
  }
  let initial = true, revoked = false, expired = false;
  const respond = path => {
    if (expired) return { status: 401, body: {} };
    if (path === '/api/me') return ok({ user: me });
    if (path === '/api/users' && initial) {
      initial = false;
      return { status: 503, body: { detail: '暂时读不到用户列表' } };
    }
    if (path === '/api/users') return ok({ users });
    if (path === '/api/invitations/i') revoked = true;
    if (path === '/api/invitations') return ok({ items: revoked ? [] : [
      { id: 'i', name: '新成员', token: 'abcdefghijklmnop', state: 'active' },
      { id: 'j', name: '邀请二', token: 'previous', state: 'used' },
      { id: 'k', name: '邀请三', token: 'past', state: 'expired' },
    ] });
    return ok({ items: [], mode: 'invite' });
  };
  const { page, context, errors, calls } = await openRealPage(browser, origin, respond, opts);
  page.setDefaultTimeout(5000);
  const tab = view => page.locator(`.ac-nav-it[data-view=${view}]`).click();
  await expect(page.locator('#adminUi')).toHaveAttribute('data-v-app', '');
  await expect(page.locator('#uRows')).toContainText('暂时读不到用户列表');
  await page.locator('#uRows button').click();
  await expect(page.locator('#uPager')).toHaveText('共 3 人');
  await expect(page.locator('tr[data-id=me] button')).toHaveCount(3);
  await expect(page.locator('[data-a=disable]')).toHaveAttribute('title', '停用：下线其全部会话，公开分享暂停访问');
  await expect(page.locator('[data-a=enable]')).toHaveAttribute('title', '启用：可重新登录，公开分享恢复访问');
  await page.fill('#uSearch', '江南');
  await expect(page.locator('#uRows tr[data-id]')).toHaveCount(1);
  assert.equal(await page.locator('#uRole').evaluate(el => getComputedStyle(el).backgroundImage), 'none');
  await expect(page.locator('#uRole + .sel-chev')).toBeVisible();
  await page.selectOption('#uRole', 'admin');
  await expect(page.locator('#uRows')).toContainText('没有匹配的用户');
  await page.fill('#uSearch', '');
  await page.selectOption('#uRole', 'user');
  await page.selectOption('#uStatus', 'active');
  await expect(page.locator('#uRows tr')).toHaveAttribute('data-id', 'u');
  await page.click('[data-a=detail]');
  await expect(page.locator('#dAudit')).toHaveText('暂无记录');
  await page.uncheck('#dAiFollow');
  await page.click('#dAiLimitSave');
  await expect(page.locator('#dAiLimitHint')).toContainText('先填次数');
  await page.fill('#dAiLimit','0');
  await page.click('#dAiLimitSave');
  await expect(page.locator('#dAiLimitHint')).toHaveText('已设为不限');
  assert.deepEqual(calls.filter(c=>c.method==='PUT' && c.path==='/api/users/u').map(c=>c.body),[{aiDailyLimit:0}]);
  await page.keyboard.press('Escape');
  await expect(page.locator('.ac-drawer')).toHaveCount(0);
  await page.click('[data-a=rename]');
  await expect(page.locator('#dlgInp')).toHaveValue('reader');
  await page.keyboard.press('Escape');
  await expect(page.locator('[data-a=rename]')).toBeFocused();
  await page.click('[data-a=del]');
  await expect(page.locator('#dlgDest option')).toHaveCount(1);
  await page.click('#optP');
  await page.click('#dlgOk');
  await expect(page.locator('.ac-dlg [role=alert]')).toContainText('准确键入用户名');
  assert.equal(calls.filter(c=>c.method==='DELETE').length,0);
  await page.click('#dlgNo');
  await page.click('#btnNewInvite');
  await page.keyboard.press('Escape');
  await tab('invites');
  await expect(page.locator('#iRows tr')).toHaveCount(3);
  await expect(page.locator('#iRows tr').nth(1)).toContainText('已注册');
  await expect(page.locator('#iRows button')).toHaveCount(2);
  assert.ok(!(await page.locator('#iRows').innerHTML()).includes('abcdefghijklmnop'));
  await page.setViewportSize({ width: 320, height: 740 });
  await page.click('[data-a=copy]');
  await expect(page.locator('#acToast')).toHaveText('已复制邀请链接');
  assert.equal(await page.evaluate(() => window.copied), origin + '/index.html?invite=abcdefghijklmnop');
  await page.click('[data-a=rev]');
  await page.keyboard.press('Escape');
  assert.equal(revoked, false);
  await page.click('[data-a=rev]');
  await page.click('#dlgOk');
  await expect(page.locator('#iRows')).toContainText('还没有邀请链接');
  assert.equal(calls.filter(c => c.method === 'DELETE').length, 1);
  assert.equal(await page.locator('.ac-main').evaluate(e => e.scrollWidth <= e.clientWidth), true);

  // 拦下旧筛选，先返回新目标，再放行旧结果。旧数据和游标均不能覆盖新结果。
  let release, retry = false;
  const hold = new Promise(resolve => { release = resolve; });
  const row = (id, action, detail) => ({ id, action, detail, actor: '管理员', ts: Date.now() });
  await page.route('**/api/audit?*', async route => {
    const q = new URL(route.request().url()).searchParams;
    if (q.get('target') === 'v') {
      await hold;
      return route.fulfill({ json: { items: [row(8, 'user.create', '旧目标')] } });
    }
    if (q.get('before') === '7') {
      if (!retry) {
        retry = true;
        return route.fulfill({ status: 500, json: { detail: '下一页读取失败' } });
      }
      return route.fulfill({ json: { items: [row(6, 'user.create', '<b>新目标</b>')] } });
    }
    return route.fulfill({ json: { items: [row(7, 'user.role', '角色')], nextBefore: 7 } });
  });
  await tab('audit');
  await expect(page.locator('#aRows')).toContainText('角色');
  await page.selectOption('#aAction', 'user.create');
  await expect(page.locator('#aRows')).toContainText('可加载更多');
  const waiting = page.waitForRequest(r => r.url().includes('target=v'));
  await page.selectOption('#aTarget', 'v');
  await waiting;
  await page.selectOption('#aTarget', 'u');
  await expect(page.locator('#btnAuditMore')).toBeVisible();
  const stale = page.waitForResponse(r => r.url().includes('target=v'));
  release();
  await (await stale).finished();
  const next = page.waitForRequest(r => r.url().includes('before=7'));
  await page.click('#btnAuditMore');
  assert.equal(new URL((await next).url()).searchParams.get('target'), 'u');
  await expect(page.locator('#aRows')).toContainText('下一页读取失败');
  await page.locator('#aRows button').click();
  await expect(page.locator('#aRows .logrow')).toHaveCount(1);
  await expect(page.locator('#aRows')).toContainText('<b>新目标</b>');
  await expect(page.locator('#aRows b')).toHaveCount(0);
  await expect(page.locator('#btnAuditMore')).toBeHidden();
  assert.equal(await page.locator('.ac-main').evaluate(e => e.scrollWidth <= e.clientWidth), true);
  await tab('users');
  await expect(page.locator('#uStatus')).toHaveValue('active');
  expired = true;
  await tab('invites');
  await expect(page.locator('#gateNoAuth')).toBeVisible();
  await expect(page.locator('#uRows, #iRows, #aRows, #reqRows tr')).toHaveCount(0);
  const count = calls.length;
  await page.evaluate(() => regRefresh(true));
  assert.equal(calls.length, count, '登录过期后不再后台读申请');
  assert.deepEqual(errors, []);
  await context.close();
}
(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true, args: ['--no-proxy-server'] });
  try { await run(browser); console.log('VUE_ADMIN_OK'); } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
