'use strict';

/* 管理控制台「注册」栏守卫（Round68，2026-12-24；设计稿 design/round68-admin-register.html；逻辑 frontend/admin-registration.js）。
 *
 * 不变量：
 *  1. 「谁可以注册」三选一：点了立即生效（PUT /api/registration/policy）；只有切到「自由注册」先确认，
 *     取消 / Esc 不发请求；没改成（写盘失败）退回原来那一档并把后端的原因说出来。
 *  2. 「通过」不弹确认，点一下就建号；「拒绝」弹出原因框、可以留空；取消 / Esc 什么都不做。
 *  3. 导航上的数字 = 还没处理的申请数；处理完列表与数字跟着变；通过后「用户」列表跟着刷新。
 *  4. 申请人填的用户名与说明都是外人写进来的文字：按文字显示，不许当成标签。
 *  5. 每分钟自动刷新一次：失败不打扰（保留上一次的画面）。
 *  6. 窄屏下导航图标可见（顺手修的老问题：此前手机上四个导航项是空白的）、数字变成角标、表格只留关键列。
 *  7. 不是管理员：不进这一栏（不发任何 /api/registration 请求）。
 *
 * 做法：真实 admin.html + admin.js + admin-registration.js + 真实 CSS，/api/* 由测试拦截应答。
 * 运行：node tests/frontend/admin-registration.test.cjs */

const assert = require('node:assert/strict');
const { chromium } = require('@playwright/test');
const { fe, src, fnSource, openRealPage, REAL_HOST, until } = require('./_fixture.cjs');

const ORIGIN = `http://${REAL_HOST}`;
const ME = { id: 'a1', name: 'zhouke', role: 'admin' };
const MATE = { id: 'a2', name: 'mate', role: 'user' };
const NOTE = {
  invite: '新成员凭你在「邀请」里生成的链接加入；也可以在「用户」里直接建号。',
  approve: '申请人会进入下面的「待审核」，通过后对方才能登录。申请 7 天没人处理自动过期。',
  open: '任何能打开这台服务器的人都可以自己创建账号，不需要你审核。只在可信的网络里使用时建议这样做。',
};

// 接管 setInterval：把页面登记的定时器交到测试手里，要触发时手动调（不用真等一分钟，也不依赖假时钟）
const CAPTURE_TIMERS = `
  window.__timers = [];
  window.setInterval = function (fn, ms) { window.__timers.push({ fn: fn, ms: ms }); return 0; };`;

function fakeServer() {
  const now = Date.now();
  const s = {
    mode: 'invite',
    users: [ME, MATE],
    reqs: [
      { id: 'r1', name: 'zhangsan', note: '我是张三，产品部的', ip: '192.168.1.23', createdAt: now - 3600000, expiresAt: now },
      { id: 'r2', name: 'li.si', note: '', ip: '10.0.0.8', createdAt: now - 7200000, expiresAt: now },
      { id: 'r3', name: '<img src=x onerror="window.__pwned=1">', note: '<b>王五</b>，销售部', ip: '203.0.113.44', createdAt: now - 86400000, expiresAt: now },
    ],
    putFails: 0,       // 接下来这么多次 PUT 返回 500
    policyFails: false,
    approveStatus: 200,
    decides: [],       // 收到的通过 / 拒绝
  };
  s.respond = (p, body) => {
    if (p === '/api/me') return { status: 200, body: { ok: true, user: s.me || ME } };
    if (p === '/api/users') return { status: 200, body: { ok: true, users: s.users } };
    if (p === '/api/registration/policy') {
      if (body && body.mode) {
        if (s.putFails > 0) { s.putFails -= 1; return { status: 500, body: { detail: '这项设置没能写入配置文件，本次没有生效' } }; }
        s.mode = body.mode;
        return { status: 200, body: { ok: true, mode: s.mode } };
      }
      if (s.policyFails) return { status: 500, body: { detail: '数据库被锁了' } };
      return { status: 200, body: { ok: true, mode: s.mode, pending: s.reqs.length, pendingCap: 100 } };
    }
    if (p === '/api/registration/requests') return { status: 200, body: { ok: true, items: s.reqs } };
    const m = p.match(/^\/api\/registration\/requests\/([^/]+)\/(approve|reject)$/);
    if (m) {
      s.decides.push({ id: m[1], act: m[2], body });
      if (m[2] === 'approve' && s.approveStatus !== 200) {
        return { status: s.approveStatus, body: { detail: s.approveStatus === 409 ? '用户名「zhangsan」已被占用，请先处理同名账号，或拒绝这份申请' : '这份申请不存在或已处理' } };
      }
      const i = s.reqs.findIndex((r) => r.id === m[1]);
      if (i < 0) return { status: 404, body: { detail: '这份申请不存在或已处理' } };
      const [row] = s.reqs.splice(i, 1);
      if (m[2] === 'approve') s.users.push({ id: 'u-' + row.id, name: row.name, role: 'user' });
      return { status: 200, body: { ok: true } };
    }
    return { status: 200, body: { ok: true, items: [], nextBefore: null } };
  };
  return s;
}

async function openAdmin(browser, st, opts) {
  const app = await openRealPage(browser, ORIGIN, st.respond, Object.assign({ path: '/admin.html', init: CAPTURE_TIMERS }, opts || {}));
  await until(app.page, () => document.getElementById('whoami').textContent || !document.getElementById('gateNoAuth').hidden, null, '控制台启动');
  return app;
}
async function toRegisterTab(app) {
  await app.page.locator('.ac-nav-it[data-view="register"]').click();
  await until(app.page, () => document.querySelectorAll('#reqRows tr[data-id]').length > 0 || document.getElementById('regModeNote').textContent, null, '「注册」栏读到了数据');
}
const currentMode = (app) => app.page.evaluate(() => { const o = document.querySelector('#regModes .ac-opt.on'); return o ? o.dataset.m : ''; });
const toastText = (app) => app.page.locator('#acToast').textContent();
/* 读提示之前先等它换成新文字：选项高亮是点了就先画的，提示要等服务器回了才弹——
 * 只等高亮就去读，慢机器上读到的还是上一条（2026-12-25 发版流水线在云端红过一次，本机一直绿） */
const toastSays = (app, text, msg) => until(app.page, (t) => document.getElementById('acToast').textContent === t, text, msg);
const navBadge = (app) => app.page.evaluate(() => ({ text: document.getElementById('navRegBadge').textContent, hidden: document.getElementById('navRegBadge').hidden }));

async function switching(browser) {
  const st = fakeServer();
  const app = await openAdmin(browser, st);
  assert.equal(await app.page.locator('#viewRegister').isHidden(), true, '初始停在「用户」栏');
  await toRegisterTab(app);

  // 样子：当前那一档高亮并带「当前」，说明与设计稿一致，导航数字 = 待审核数
  assert.equal(await currentMode(app), 'invite');
  assert.deepEqual(await app.page.locator('#regModes .ac-opt.on .badge:not([hidden])').allTextContents(), ['当前'], '只有当前那一档带「当前」');
  assert.equal(await app.page.locator('#regModes .ac-opt[aria-checked="true"]').count(), 1);
  assert.equal(await app.page.locator('#regModeNote').textContent(), NOTE.invite);
  assert.equal(await app.page.locator('#regModeNote').evaluate((e) => e.classList.contains('warn')), false, '仅邀请的说明不是警示色');
  assert.deepEqual(await navBadge(app), { text: '3', hidden: false });
  assert.equal(await app.page.locator('#regQueueBadge').textContent(), '3');

  // → 需审核：不弹窗、立即生效
  await app.page.locator('#regModes .ac-opt[data-m="approve"]').click();
  await until(app.page, () => document.querySelector('#regModes .ac-opt.on').dataset.m === 'approve', null, '切到需审核');
  assert.equal(await app.page.locator('.ac-mask').count(), 0, '切到需审核不弹确认');
  await toastSays(app, '注册方式已改为「需管理员审核」', '切到需审核后的提示');
  assert.equal(st.mode, 'approve');
  assert.equal(await toastText(app), '注册方式已改为「需管理员审核」');
  assert.equal(await app.page.locator('#regModeNote').textContent(), NOTE.approve);

  // → 自由注册：先确认。取消 = 不发请求、不换档；Esc 同样
  const puts = () => app.calls.filter((c) => c.path === '/api/registration/policy' && c.method === 'PUT');
  const before = puts().length;
  await app.page.locator('#regModes .ac-opt[data-m="open"]').click();
  await app.page.locator('.ac-dlg').waitFor({ timeout: 5000 });
  assert.equal(await app.page.locator('.ac-dlg h3').textContent(), '改为自由注册？');
  assert.equal(await app.page.locator('.ac-dlg .info').textContent(),
    '任何能打开这台服务器的人都可以自己创建账号，不需要你审核。只在可信的网络（比如家里）里使用时，建议这样做。');
  assert.equal(await app.page.locator('.ac-dlg #dlgOk').textContent(), '改为自由注册');
  await app.page.locator('.ac-dlg #dlgNo').click();
  await app.page.waitForTimeout(150);
  assert.equal(puts().length, before, '取消不发请求');
  assert.equal(await currentMode(app), 'approve', '取消后还是原来那一档');
  assert.equal(await app.page.locator('.ac-mask').count(), 0, '弹窗已关');
  await app.page.locator('#regModes .ac-opt[data-m="open"]').click();
  await app.page.locator('.ac-dlg').waitFor({ timeout: 5000 });
  await app.page.keyboard.press('Escape');
  await app.page.waitForTimeout(150);
  assert.equal(puts().length, before, 'Esc 不发请求');
  assert.equal(await currentMode(app), 'approve');

  // 键盘也能选：聚焦后按回车 = 点击
  await app.page.locator('#regModes .ac-opt[data-m="open"]').focus();
  await app.page.keyboard.press('Enter');
  await app.page.locator('.ac-dlg').waitFor({ timeout: 5000 });
  await app.page.locator('.ac-dlg #dlgOk').click();
  await until(app.page, () => document.querySelector('#regModes .ac-opt.on').dataset.m === 'open', null, '确认后切到自由注册');
  await toastSays(app, '注册方式已改为「自由注册」', '切到自由注册后的提示');
  assert.equal(puts().length, before + 1);
  assert.deepEqual(puts().at(-1).body, { mode: 'open' });
  assert.equal(st.mode, 'open');
  assert.equal(await app.page.locator('#regModeNote').textContent(), NOTE.open);
  assert.equal(await app.page.locator('#regModeNote').evaluate((e) => e.classList.contains('warn')), true, '自由注册的说明是警示色');
  assert.equal(await toastText(app), '注册方式已改为「自由注册」');

  // 没改成（配置文件写不进去）：退回原来那一档，后端的原因照说
  st.putFails = 1;
  await app.page.locator('#regModes .ac-opt[data-m="invite"]').click();
  await until(app.page, () => document.getElementById('acToast').textContent.includes('没能写入'), null, '改失败时的提示');
  assert.equal(await currentMode(app), 'open', '没改成：退回原来那一档');
  assert.equal(st.mode, 'open');
  assert.equal(await app.page.locator('.ac-mask').count(), 0, '退回时不再弹确认（刚才那一下是确认过的）');

  // 点当前那一档：不发请求
  const n = puts().length;
  await app.page.locator('#regModes .ac-opt[data-m="open"]').click();
  await app.page.waitForTimeout(200);
  assert.equal(puts().length, n, '点的就是当前这一档：不发请求');
  assert.deepEqual(app.errors, []);
  await app.context.close();
}

async function reviewing(browser) {
  const st = fakeServer();
  const app = await openAdmin(browser, st);
  await toRegisterTab(app);
  // 外人写进来的文字：按文字显示
  assert.equal(await app.page.locator('#reqRows img').count(), 0, '用户名里的标签不得生效');
  assert.equal(await app.page.locator('#reqRows td.note b').count(), 0, '说明里的标签不得生效');
  assert.equal(await app.page.evaluate(() => window.__pwned), undefined);
  assert.deepEqual(await app.page.locator('#reqRows tr[data-id] td:nth-child(1)').allTextContents(),
    ['zhangsan', 'li.si', '<img src=x onerror="window.__pwned=1">'], '按先来后到排');
  assert.equal(await app.page.locator('#reqRows tr[data-id="r2"] td.note').textContent(), '（没填）');

  // 通过：不弹确认，点一下就建号；列表、导航数字、用户列表跟着变
  let usersCalls = () => app.calls.filter((c) => c.path === '/api/users').length;
  const u0 = usersCalls();
  await app.page.locator('#reqRows tr[data-id="r1"] button[data-a="approve"]').click();
  await until(app.page, () => document.querySelectorAll('#reqRows tr[data-id]').length === 2, null, '通过后列表少一条');
  assert.equal(await app.page.locator('.ac-mask').count(), 0, '通过不弹确认');
  assert.deepEqual(st.decides[0], { id: 'r1', act: 'approve', body: null }, '通过不发请求体');
  assert.equal(st.users.some((u) => u.name === 'zhangsan' && u.role === 'user'), true, '按申请建的是普通成员');
  assert.equal(await toastText(app), '已通过「zhangsan」的申请，对方现在可以登录了');
  assert.deepEqual(await navBadge(app), { text: '2', hidden: false });
  for (let i = 0; i < 30 && usersCalls() <= u0; i++) await app.page.waitForTimeout(100);
  assert.ok(usersCalls() > u0, '通过后「用户」列表重新读取');

  // 通过失败（同名账号已存在）：后端的话照说，列表按最新状态重画
  st.approveStatus = 409;
  await app.page.locator('#reqRows tr[data-id="r2"] button[data-a="approve"]').click();
  await until(app.page, () => document.getElementById('acToast').textContent.includes('已被占用'), null, '通过冲突时的提示');
  assert.equal(await app.page.locator('#reqRows tr[data-id]').count(), 2, '没通过的还留在列表里');
  st.approveStatus = 200;

  // 拒绝：弹原因框；Esc = 什么都不做；留空也行；填了去掉首尾空白
  const rejDlg = async () => {
    await app.page.locator('#reqRows tr[data-id="r2"] button[data-a="reject"]').click();
    await app.page.locator('#dlgReason').waitFor({ timeout: 5000 });
  };
  await rejDlg();
  assert.equal(await app.page.locator('.ac-dlg h3').textContent(), '拒绝「li.si」的申请');
  assert.equal(await app.page.locator('.ac-dlg .info').textContent(), '对方再用这个账号登录时，会看到「申请未通过审核」和下面这句话。可以留空。');
  assert.equal(await app.page.locator('.ac-dlg .modal-label').textContent(), '拒绝原因（申请人看得到）');
  assert.equal(await app.page.locator('.ac-dlg #dlgOk').evaluate((e) => e.classList.contains('danger') && e.textContent === '拒绝'), true, '拒绝是危险色按钮');
  await app.page.keyboard.press('Escape');
  await app.page.waitForTimeout(150);
  assert.equal(st.decides.length, 2, 'Esc 什么都不做');
  assert.equal(await app.page.locator('.ac-mask').count(), 0);
  await rejDlg();
  await app.page.locator('#dlgReason').fill('  请用真实姓名重新申请  ');
  await app.page.locator('.ac-dlg #dlgOk').click();
  await until(app.page, () => document.querySelectorAll('#reqRows tr[data-id]').length === 1, null, '拒绝后列表少一条');
  assert.deepEqual(st.decides[2], { id: 'r2', act: 'reject', body: { reason: '请用真实姓名重新申请' } });
  assert.equal(await toastText(app), '已拒绝「li.si」的申请');
  assert.deepEqual(await navBadge(app), { text: '1', hidden: false });

  // 留空拒绝 + 列表清空后导航数字消失
  await app.page.locator('#reqRows tr[data-id="r3"] button[data-a="reject"]').click();
  await app.page.locator('#dlgOk').click();
  await until(app.page, () => document.getElementById('navRegBadge').hidden, null, '没有待审核时导航数字消失');
  assert.deepEqual(st.decides[3], { id: 'r3', act: 'reject', body: null }, '留空 = 不发请求体');
  assert.equal(await app.page.locator('#reqRows').textContent(), '暂无待审核的申请');
  assert.equal(await app.page.locator('#regQueueBadge').textContent(), '0');
  assert.deepEqual(app.errors, []);
  await app.context.close();
}

async function polling(browser) {
  const st = fakeServer();
  const app = await openAdmin(browser, st);
  await toRegisterTab(app);
  const timers = await app.page.evaluate(() => window.__timers.map((t) => t.ms));
  assert.deepEqual(timers, [60000], '页面登记了一个每分钟的定时刷新');
  // 停在别的栏时新申请进来：定时刷新把导航数字带上
  await app.page.locator('.ac-nav-it[data-view="users"]').click();
  st.reqs.push({ id: 'r9', name: 'newbie', note: '', ip: '10.0.0.9', createdAt: Date.now(), expiresAt: Date.now() + 1000 });
  await app.page.evaluate(() => window.__timers[0].fn());
  await until(app.page, () => document.getElementById('navRegBadge').textContent === '4', null, '定时刷新后导航数字跟着变');
  // 自动刷新失败：不打扰，上一次的画面还在
  st.policyFails = true;
  await app.page.evaluate(() => { document.getElementById('acToast').classList.remove('show'); });
  await app.page.evaluate(() => window.__timers[0].fn());
  await app.page.waitForTimeout(400);
  assert.equal(await app.page.locator('#navRegBadge').textContent(), '4', '自动刷新失败保留上一次的数字');
  assert.equal(await app.page.locator('#acToast').evaluate((e) => e.classList.contains('show')), false, '自动刷新失败不弹提示');
  // 手动刷新失败：出声，并在列表里说明
  await app.page.locator('.ac-nav-it[data-view="register"]').click();
  await until(app.page, () => document.getElementById('acToast').textContent.includes('数据库被锁了'), null, '手动刷新失败时的提示');
  assert.ok((await app.page.locator('#reqRows').textContent()).includes('没读到'), '列表里说明没读到、可以点「刷新」重试');
  st.policyFails = false;
  await app.page.locator('#btnRegRefresh').click();
  await until(app.page, () => document.querySelectorAll('#reqRows tr[data-id]').length === 4, null, '点「刷新」后恢复');
  assert.deepEqual(app.errors, []);
  await app.context.close();
}

async function narrow(browser) {
  const st = fakeServer();
  const app = await openAdmin(browser, st, { width: 390, height: 800 });
  await toRegisterTab(app);
  // 顺手修的老问题：窄屏下四个导航项的图标必须看得见（此前 font-size:0 + ::first-letter 对按钮不生效，一直是空白）
  const icons = await app.page.evaluate(() => [...document.querySelectorAll('.ac-nav-it .ac-nav-ico')].map((el) => ({
    size: parseFloat(getComputedStyle(el).fontSize), h: el.getBoundingClientRect().height, w: el.getBoundingClientRect().width })));
  assert.equal(icons.length, 4, '四个导航项都带图标层');
  for (const i of icons) assert.ok(i.size >= 12 && i.h >= 12 && i.w >= 12, `窄屏下导航图标必须可见：${JSON.stringify(i)}`);
  const shown = await app.page.evaluate(() => [...document.querySelectorAll('.ac-grid.reg-req thead th')].map((th) => getComputedStyle(th).display !== 'none'));
  assert.deepEqual(shown, [true, true, false, false, true], '窄屏下待审核表只留用户名、说明与操作');
  const badge = await app.page.locator('#navRegBadge').evaluate((el) => { const r = el.getBoundingClientRect(); const p = el.closest('.ac-nav-it').getBoundingClientRect(); return { inside: r.left >= p.left - 1 && r.right <= p.right + 1, small: r.height <= 16 }; });
  assert.deepEqual(badge, { inside: true, small: true }, '窄屏下数字变成贴在图标上的角标');
  // 三张方式卡片竖排、不出横向滚动
  const laid = await app.page.evaluate(() => ({
    cols: getComputedStyle(document.getElementById('regModes')).gridTemplateColumns.split(' ').length,
    overflow: document.documentElement.scrollWidth > window.innerWidth + 1 }));
  assert.deepEqual(laid, { cols: 1, overflow: false });
  assert.deepEqual(app.errors, []);
  await app.context.close();
}

async function gate(browser) {
  const st = fakeServer();
  st.me = MATE;   // 普通成员
  const app = await openAdmin(browser, st);
  assert.equal(await app.page.locator('#gateNoAuth').isHidden(), false, '普通成员看到门页');
  assert.equal(app.calls.filter((c) => c.path.startsWith('/api/registration/')).length, 0, '不是管理员：不读注册设置、不启动这一栏');
  assert.deepEqual(await app.page.evaluate(() => window.__timers.length), 0, '不是管理员：不登记定时刷新');
  await app.context.close();
}

function sourceInvariants() {
  const html = fe('admin.html');
  // 入口与容器一一对应；窄屏下图标靠自带的一层标签放大
  assert.ok(/<button class="ac-nav-it" data-view="register" title="注册"><span class="ac-nav-ico"><svg class="ic" aria-hidden="true"><use href="#i-edit"\/><\/svg><\/span> 注册<span class="ac-nav-badge" id="navRegBadge" hidden><\/span><\/button>/.test(html), '导航里必须有「注册」项与待审核数字');
  assert.equal((html.match(/<span class="ac-nav-ico">/g) || []).length, 4, '四个导航项的图标都包在 .ac-nav-ico 里');
  assert.ok(html.includes('<section id="viewRegister" hidden>'), '必须有「注册」栏的容器，初始隐藏');
  assert.ok(/<script src="admin\.js" defer><\/script>\s*(?:<!--[^\n]*\n\s*)?<script src="admin-registration\.js" defer><\/script>/.test(html), 'admin-registration.js 必须排在 admin.js 之后');
  // （注释里会提到这个老写法，所以先去掉注释再查）
  assert.ok(!fe('admin.css').replace(/\/\*[\s\S]*?\*\//g, '').includes('::first-letter'),
    '不得再靠 ::first-letter 放大导航图标（对弹性布局的按钮不生效）');
  for (const f of ['/auth-registration.js', '/admin-registration.js']) assert.ok(fe('sw.js').includes(`'${f}'`), `sw.js 预缓存清单缺少 ${f}`);
  // admin.js 只留两句转交
  const admin = fe('admin.js');
  assert.ok(fnSource('frontend/admin.js', 'function switchView(', '\n}\n').includes("typeof regViewEnter === 'function'"), 'switchView 必须转交给 regViewEnter');
  assert.ok(fnSource('frontend/admin.js', 'async function boot(', '\n}\n').includes("typeof regBoot === 'function'"), 'boot 必须转交给 regBoot');
  assert.ok(!/\/api\/registration\//.test(admin), '注册设置的接口只允许 admin-registration.js 调用');
  // 审计动作筛选：控制台列出的四个 = 后端真的会记的四个
  const listed = [...admin.matchAll(/'(registration\.[a-z_]+)'/g)].map((m) => m[1]).sort();
  const emitted = [...new Set([...src('backend/main.py').matchAll(/"registration\.([a-z_]+)"/g)].map((m) => 'registration.' + m[1]))].sort();
  assert.deepEqual(listed, emitted, '审计日志筛选里的注册动作必须与后端记的一致');
  // 与设计稿逐字一致
  const draft = src('design/round68-admin-register.html');
  const js = fe('auth-registration.js');
  const adminJs = fe('admin-registration.js');
  for (const text of Object.values(NOTE)) assert.ok(draft.includes(text) && adminJs.includes(text), `三种方式的说明必须与设计稿一致：${text}`);
  for (const text of [
    '改为自由注册？',
    '任何能打开这台服务器的人都可以自己创建账号，不需要你审核。只在可信的网络（比如家里）里使用时，建议这样做。',
    '改为自由注册',
    '对方再用这个账号登录时，会看到「申请未通过审核」和下面这句话。可以留空。',
    '拒绝原因（申请人看得到）',
  ]) assert.ok(draft.includes(text) && adminJs.includes(text), `弹窗文案必须与设计稿一致：${text}`);
  assert.ok(draft.includes('注册方式已改为「需管理员审核」') && adminJs.includes('注册方式已改为「'), '操作后的提示文案必须与设计稿一致');
  assert.ok(draft.includes('已通过「zhangsan」的申请，对方现在可以登录了') && adminJs.includes('已通过「'), '通过后的提示必须与设计稿一致');
  assert.ok(draft.includes('已拒绝「zhangsan」的申请') && adminJs.includes('已拒绝「'), '拒绝后的提示必须与设计稿一致');
  assert.ok(!js.includes('/api/registration/'), '登录卡片不调用管理接口');
}

async function main() {
  sourceInvariants();
  const browser = await chromium.launch({ channel: 'msedge', headless: true, args: ['--no-proxy-server'] });
  try {
    await switching(browser);
    await reviewing(browser);
    await polling(browser);
    await narrow(browser);
    await gate(browser);
  } finally {
    await browser.close();
  }
  console.log('ADMIN_REGISTRATION_OK（三选一与确认 / 通过与拒绝 / 导航数字与定时刷新 / 文字转义 / 窄屏导航图标 / 非管理员不进入）');
}

main().catch((e) => { console.error(e.stack || e); process.exit(1); });
