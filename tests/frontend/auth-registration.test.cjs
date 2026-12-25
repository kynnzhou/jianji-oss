'use strict';

/* 注册方式守卫（Round68，2026-12-24；设计稿 design/round68-auth-register.html；逻辑 frontend/auth-registration.js）。
 *
 * 管理员可以在控制台把服务器设成「仅邀请 / 需管理员审核 / 自由注册」，登录卡片随之变化。不变量：
 *  1. 说明先行：进注册页就知道这台服务器怎么才能注册——仅邀请 = 警示说明；需审核 = 审核说明；
 *     自由注册与空库 = 没有说明（空库第一位注册的人就是要建的管理员）。
 *  2. 只有自助注册（需审核 / 自由注册）才要验证码；带邀请链接的人、空库第一位不要。
 *  3. 「需审核」提交成功 = 单独一页「申请已提交」，不是红色的「创建失败」。
 *  4. 审核中 / 被拒的账号登录：显示状态条而不是「用户名或密码错误」；拒绝原因按文字显示。
 *  5. 取不到注册方式（老版本后端 / 网络抖动）时一切照旧：请求体与报错和上一版一模一样，
 *     后端要验证码时当场把它亮出来，不用人刷新页面。
 *  6. http 与 https 下行为一致（2026-12-24 的教训：按协议分叉的行为只在 http 上测过，上架后才暴露）。
 *
 * 做法：真实 index.html + 全部页面脚本 + 真实 CSS，页面在真实 http:// 与 https:// 源上各开一次，
 * /api/* 由测试拦截应答（不出网、不需要证书）。运行：node tests/frontend/auth-registration.test.cjs */

const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('@playwright/test');
const { fe, src, fnSource, openRealPage, REAL_HOST, until } = require('./_fixture.cjs');

const ROOT = path.resolve(__dirname, '..', '..');

const PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=='; // 1×1 像素的真实 PNG
const policy = (mode, hasUsers, captcha) => ({ status: 200, body: { ok: true, mode, hasUsers, captcha } });
const captchaOk = (id) => ({ status: 200, body: { ok: true, id, png: PNG, expiresMs: 300000 } });
// 后端出错时的两件套：响应头里的稳定错误码 + 响应体里的中文 detail（老客户端只看后者）
const coded = (status, code, detail) => ({ status, headers: { 'X-Jianji-Error-Code': code }, body: { detail } });
const loggedOut = () => ({ status: 401, body: { detail: '未登录或会话已失效' } });
const anyOk = () => ({ status: 200, body: { ok: true, items: [] } });
const USER = { id: 'u1', name: 'zhangsan', role: 'user', createdAt: 1 };
const loggedIn = () => ({ status: 200, body: { ok: true, user: USER, users: [USER], notes: { notebooks: [], notes: [] } } });

const SNAP = () => {
  const vis = (id) => { const el = document.getElementById(id); return !!el && !el.hidden && el.getBoundingClientRect().height > 0; };
  return {
    note: vis('regModeNote'), noteWarn: document.getElementById('regModeNote').classList.contains('warn'),
    noteText: document.getElementById('regModeText').textContent,
    captcha: vis('regCaptcha'), picShown: !document.getElementById('capPic').hidden,
    failed: document.getElementById('capImg').classList.contains('failed'),
    tip: vis('capTip'), capTip: document.getElementById('capTipHow').textContent,
    textarea: vis('regNote'), btn: document.getElementById('btnAuthRegister').textContent,
    register: vis('authRegisterView'), pending: vis('authPendingView'), login: vis('authLoginView'),
    error: document.getElementById('authError').textContent,
  };
};
const snap = (page) => page.evaluate(SNAP);
const LOGIN_SNAP = () => {
  const note = document.getElementById('authNote');
  return { noteShown: !note.hidden, bad: note.classList.contains('bad'), text: document.getElementById('authNoteText').textContent,
    error: document.getElementById('authError').textContent };
};

async function open(browser, origin, respond, pathname) {
  const app = await openRealPage(browser, origin, respond, { path: pathname || '/' });
  await app.page.locator('#authScreen').waitFor({ state: 'visible', timeout: 15000 });
  return app;
}
// 进注册视图并等注册方式到位
async function toRegister(app, ready) {
  await app.page.locator('#btnShowRegister').click();
  await until(app.page, ready, null, '注册视图按注册方式就位');
}
// 等页面发出的接口调用满足条件、界面随之稳定（等的是 Node 这一侧的 calls，不能交给页面里的 waitForFunction）
async function settle(app, pred, what) {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  for (let i = 0; i < 50 && !pred(); i++) await sleep(100);
  assert.ok(pred(), what || '等接口调用到位');
  await sleep(150);
}
const policyCalls = (app) => app.calls.filter((c) => c.path === '/api/auth/policy').length;

/* ---------- 1 / 2：三种方式下注册页的样子 ---------- */
async function looks() {
  const browser = await chromium.launch({ channel: 'msedge', headless: true, args: ['--no-proxy-server'] });
  try {
    const origin = `http://${REAL_HOST}`;
    const NOTE_INVITE = '这台服务器只接受邀请注册：请找管理员要邀请链接，打开链接后再设置用户名和密码。';
    const NOTE_APPROVE = '提交后需要管理员审核，通过后才能登录。';

    // 仅邀请、已有账号：警示说明，不要验证码；提交的请求体与报错和上一版一模一样
    //（这里的应答不带错误码头 = 老版本后端）
    let app = await open(browser, origin, (p) => (p === '/api/auth/policy' ? policy('invite', true, false)
      : p === '/api/auth/register' ? { status: 403, body: { detail: '这台服务器只接受邀请注册' } } : loggedOut()));
    await toRegister(app, () => !document.getElementById('regModeNote').hidden);
    let s = await snap(app.page);
    assert.deepEqual([s.note, s.noteWarn, s.noteText, s.captcha, s.tip, s.textarea, s.btn],
      [true, true, NOTE_INVITE, false, false, false, '创建并进入'], '仅邀请：一进来就说明只接受邀请注册，不要验证码');
    await app.page.locator('#regName').fill('新来的人');
    await app.page.locator('#regPass').fill('pass-2026-ok');
    await app.page.locator('#regPass2').fill('pass-2026-ok');
    await app.page.locator('#btnAuthRegister').click();
    await until(app.page, () => document.getElementById('authError').textContent, null, '仅邀请的拒绝原因');
    s = await snap(app.page);
    assert.equal(s.error, '创建失败：这台服务器只接受邀请注册', '没带错误码的拒绝仍是「创建失败：…」');
    assert.deepEqual(app.calls.filter((c) => c.path === '/api/auth/register').map((c) => c.body), [{ name: '新来的人', pass: 'pass-2026-ok' }],
      '仅邀请下提交的请求体不带验证码 / 申请说明字段（老契约不变）');
    assert.deepEqual(app.errors, []);
    await app.context.close();

    // 空库：没有说明（第一位注册的人就是要建的管理员）
    app = await open(browser, origin, (p) => (p === '/api/auth/policy' ? policy('invite', false, false) : loggedOut()));
    await app.page.locator('#btnShowRegister').click();
    await settle(app, () => policyCalls(app) >= 2, '空库：进注册视图后读到了注册方式');
    s = await snap(app.page);
    assert.deepEqual([s.note, s.captcha, s.btn], [false, false, '创建并进入'], '空库不显示「只接受邀请」，也不要验证码');
    await app.context.close();

    // 自由注册：没有说明，要验证码，没有申请说明
    app = await open(browser, origin, (p) => (p === '/api/auth/policy' ? policy('open', true, true)
      : p === '/api/auth/captcha' ? captchaOk('cap-open') : loggedOut()));
    await toRegister(app, () => !document.getElementById('capPic').hidden);
    s = await snap(app.page);
    assert.deepEqual([s.note, s.captcha, s.picShown, s.tip, s.capTip, s.textarea, s.btn],
      [true === false, true, true, true, '看不清？点图片换一张', false, '创建并进入'], '自由注册：验证码要、说明与申请说明不要');
    assert.equal(await app.page.locator('#capPic').getAttribute('src'), 'data:image/png;base64,' + PNG, '验证码图片来自后端，不走第三方');
    assert.deepEqual(app.calls.filter((c) => c.path === '/api/auth/captcha').map((c) => c.method), ['GET']);
    await app.context.close();

    // 需审核 + 带邀请链接：说明、验证码、申请说明都不要；请求体带邀请令牌
    app = await open(browser, origin, (p) => (p === '/api/auth/policy' ? policy('approve', true, true)
      : p === '/api/auth/register' ? { status: 200, body: { ok: true, user: USER } }
      : p === '/api/auth/login' ? loggedIn() : anyOk()), '/?invite=t0ken-xyz');
    await settle(app, () => policyCalls(app) >= 1, '带邀请链接时直达注册视图并读到了注册方式');
    s = await snap(app.page);
    assert.deepEqual([s.register, s.note, s.captcha, s.textarea, s.btn], [true, false, false, false, '创建并进入'],
      '带邀请链接进来的人：直达注册视图，不要说明 / 验证码 / 申请说明');
    await app.page.locator('#regName').fill('carol');
    await app.page.locator('#regPass').fill('pass-2026-ok');
    await app.page.locator('#regPass2').fill('pass-2026-ok');
    await app.page.locator('#btnAuthRegister').click();
    await settle(app, () => app.calls.some((c) => c.path === '/api/auth/login'), '受邀注册成功后自动登录');
    assert.deepEqual(app.calls.find((c) => c.path === '/api/auth/register').body,
      { name: 'carol', pass: 'pass-2026-ok', inviteToken: 't0ken-xyz' }, '受邀注册的请求体只多一个邀请令牌');
    assert.deepEqual(app.errors, []);
    await app.context.close();
  } finally {
    await browser.close();
  }
}

/* ---------- 3：需审核——验证码、申请说明、「申请已提交」（http 与 https 各走一遍） ---------- */
async function approveFlow(origin, browser) {
  const NOTE_APPROVE = '提交后需要管理员审核，通过后才能登录。';
  let capN = 0;
  const app = await open(browser, origin, (p) => (p === '/api/auth/policy' ? policy('approve', true, true)
    : p === '/api/auth/captcha' ? captchaOk('cap-' + (++capN))
    : p === '/api/auth/register' ? coded(403, 'registration_pending', '申请已提交：管理员审核通过后即可登录')
    : loggedOut()));
  await toRegister(app, () => !document.getElementById('capPic').hidden);
  let s = await snap(app.page);
  assert.deepEqual([s.note, s.noteWarn, s.noteText, s.captcha, s.tip, s.textarea, s.btn],
    [true, false, NOTE_APPROVE, true, true, true, '提交申请'], `${origin}：需审核 = 说明 + 验证码 + 申请说明 +「提交申请」`);

  await app.page.locator('#regName').fill('zhangsan');
  await app.page.locator('#regPass').fill('pass-2026-ok');
  await app.page.locator('#regPass2').fill('pass-2026-ok');
  await app.page.locator('#regNote').fill('  我是张三，产品部的  ');
  await app.page.locator('#btnAuthRegister').click();
  await until(app.page, () => document.getElementById('authError').textContent, null, '没填验证码的提示');
  assert.equal((await snap(app.page)).error, '请输入验证码');
  assert.equal(app.calls.filter((c) => c.path === '/api/auth/register').length, 0, '没填验证码不发请求');

  await app.page.locator('#regCap').fill('k7km');
  // 双击只发一次（按钮 + 回车双触发的老问题，审计 R4 #20）
  await app.page.evaluate(() => { document.getElementById('btnAuthRegister').click(); document.getElementById('btnAuthRegister').click(); });
  await until(app.page, () => !document.getElementById('authPendingView').hidden, null, '「申请已提交」页');
  const posts = app.calls.filter((c) => c.path === '/api/auth/register');
  assert.equal(posts.length, 1, '双击只提交一次');
  assert.deepEqual(posts[0].body, { name: 'zhangsan', pass: 'pass-2026-ok', captchaId: 'cap-1', captchaAnswer: 'k7km', note: '我是张三，产品部的' },
    '提交带上验证码编号 / 答案与申请说明');
  assert.equal(app.calls.filter((c) => c.path === '/api/auth/login').length, 0, '「申请已提交」不自动登录');
  s = await snap(app.page);
  assert.deepEqual([s.pending, s.register, s.error], [true, false, ''], '提交成功是单独一页，没有红色报错');
  assert.equal(await app.page.locator('#authPendingView h3').textContent(), '申请已提交');
  assert.equal(await app.page.locator('#regPass').inputValue(), '', '密码框已清空');

  await app.page.locator('#btnPendingBack').click();
  await app.page.waitForTimeout(100);
  s = await snap(app.page);
  assert.deepEqual([s.pending, s.login, await app.page.locator('#authName').inputValue()], [false, true, 'zhangsan'], '「返回登录」：回到登录页，用户名已填好');
  assert.deepEqual(app.errors, [], `${origin}：页面不得有脚本错误`);
  const out = { ...(await snap(app.page)), protocol: '' };
  await app.context.close();
  return out;
}

/* ---------- 4：登录时的审核状态 ---------- */
async function loginNotes() {
  const browser = await chromium.launch({ channel: 'msedge', headless: true, args: ['--no-proxy-server'] });
  try {
    let next = coded(403, 'registration_pending', '账号正在等待管理员审核，通过后才能登录');
    const app = await open(browser, `http://${REAL_HOST}`, (p) => (p === '/api/auth/policy' ? policy('approve', true, true)
      : p === '/api/auth/login' ? next : loggedOut()));
    await app.page.locator('#authName').fill('zhangsan');
    await app.page.locator('#authPass').fill('pass-2026-ok');
    await app.page.locator('#btnAuthLogin').click();
    await until(app.page, () => !document.getElementById('authNote').hidden, null, '审核中的状态条');
    let s = await app.page.evaluate(LOGIN_SNAP);
    assert.deepEqual([s.noteShown, s.bad, s.error], [true, false, ''], '审核中：状态条（不是红色报错）');
    assert.equal(s.text, '账号正在等待管理员审核，通过后才能登录');

    // 改了密码输入：上一回的状态不再对得上这次输入，收起
    await app.page.locator('#authPass').fill('pass-2026-ok2');
    assert.equal(await app.page.locator('#authNote').isHidden(), true, '改了输入后状态条收起');

    // 未通过：原因来自管理员填的字，按文字显示，不许当成标签
    next = coded(403, 'registration_rejected', '申请未通过审核：<img src=x onerror="window.__pwned=1"> 请用真实姓名');
    await app.page.locator('#btnAuthLogin').click();
    await until(app.page, () => document.getElementById('authNote').classList.contains('bad'), null, '未通过的状态条');
    s = await app.page.evaluate(LOGIN_SNAP);
    assert.deepEqual([s.noteShown, s.bad], [true, true], '未通过：红色状态条');
    assert.equal(s.text, '申请未通过审核：<img src=x onerror="window.__pwned=1"> 请用真实姓名', '拒绝原因按文字显示');
    assert.equal(await app.page.locator('#authNote img').count(), 0);
    assert.equal(await app.page.evaluate(() => window.__pwned), undefined);

    // 密码输错：仍是「用户名或密码错误」，看不出这个用户名有没有人申请过
    next = { status: 401, body: { detail: '用户名或密码错误' } };
    await app.page.locator('#btnAuthLogin').click();
    await until(app.page, () => document.getElementById('authError').textContent, null, '密码错误的提示');
    s = await app.page.evaluate(LOGIN_SNAP);
    assert.deepEqual([s.noteShown, s.error], [false, '用户名或密码错误']);
    assert.deepEqual(app.errors, []);
    await app.context.close();
  } finally {
    await browser.close();
  }
}

/* ---------- 5：验证码答错 / 取不到 / 取不到注册方式 ---------- */
async function resilience() {
  const browser = await chromium.launch({ channel: 'msedge', headless: true, args: ['--no-proxy-server'] });
  const origin = `http://${REAL_HOST}`;
  try {
    // 自由注册：答错 → 换一张、输入框清空、其余已填的不丢；再填对就建号进入
    let capN = 0;
    let first = true;
    let app = await open(browser, origin, (p) => (p === '/api/auth/policy' ? policy('open', true, true)
      : p === '/api/auth/captcha' ? captchaOk('cap-' + (++capN))
      : p === '/api/auth/register' ? (first ? (first = false, coded(400, 'captcha_invalid', '验证码不正确，请换一张重试')) : { status: 200, body: { ok: true, user: USER } })
      : p === '/api/auth/login' ? loggedIn() : anyOk()));
    await toRegister(app, () => !document.getElementById('capPic').hidden);
    await app.page.locator('#regName').fill('zhangsan');
    await app.page.locator('#regPass').fill('pass-2026-ok');
    await app.page.locator('#regPass2').fill('pass-2026-ok');
    await app.page.locator('#regCap').fill('xxxx');
    await app.page.locator('#btnAuthRegister').click();
    await until(app.page, () => document.getElementById('regCap').value === '' && !document.getElementById('capImg').classList.contains('loading')
      && document.getElementById('authError').textContent, null, '答错后换了一张新图');
    let s = await snap(app.page);
    assert.equal(s.error, '验证码不正确，请换一张重试', '报错原文来自后端，不带「创建失败：」前缀');
    assert.equal(await app.page.locator('#regName').inputValue(), 'zhangsan', '其余已填的内容不丢');
    assert.equal(app.calls.filter((c) => c.path === '/api/auth/captcha').length, 2, '答错的那张已作废：自动换了一张');
    await app.page.locator('#regCap').fill('k7km');
    await app.page.locator('#btnAuthRegister').click();
    await until(app.page, () => document.getElementById('authScreen').hidden, null, '自由注册成功后自动登录');
    assert.deepEqual(app.calls.filter((c) => c.path === '/api/auth/register').map((c) => [c.body.captchaId, c.body.note]),
      [['cap-1', undefined], ['cap-2', undefined]], '第二次带的是新图的编号；自由注册不带申请说明');
    assert.deepEqual(app.errors, []);
    await app.context.close();

    // 验证码取不到（操作太频繁）：图片位置显示「点此重试」、后端的原因照说；点一下重试
    let fail = true;
    capN = 0;
    app = await open(browser, origin, (p) => (p === '/api/auth/policy' ? policy('approve', true, true)
      : p === '/api/auth/captcha' ? (fail ? coded(429, 'rate_limited', '操作太频繁，请 5 分钟后再试') : captchaOk('cap-' + (++capN)))
      : loggedOut()));
    await toRegister(app, () => document.getElementById('capImg').classList.contains('failed'));
    s = await snap(app.page);
    assert.deepEqual([s.failed, s.picShown, s.error, s.capTip], [true, false, '操作太频繁，请 5 分钟后再试', '取不到验证码：点图片重试'],
      '取不到验证码：按钮位置说明情况，后端给的原因照说');
    await app.page.locator('#regName').fill('li.si');
    await app.page.locator('#regPass').fill('pass-2026-ok');
    await app.page.locator('#regPass2').fill('pass-2026-ok');
    await app.page.locator('#regCap').fill('abcd');
    await app.page.locator('#btnAuthRegister').click();
    await until(app.page, () => document.getElementById('authError').textContent.includes('点一下图片'), null, '手里没有可用的验证码时的提示');
    assert.equal(app.calls.filter((c) => c.path === '/api/auth/register').length, 0, '没有可用的验证码不发请求');
    fail = false;
    await app.page.locator('#capImg').click();
    await until(app.page, () => !document.getElementById('capPic').hidden, null, '点一下重试取到新图');
    s = await snap(app.page);
    assert.deepEqual([s.failed, s.picShown, s.capTip, await app.page.locator('#regCap').inputValue()], [false, true, '看不清？点图片换一张', ''],
      '重试成功：图回来了、之前的输入清空');
    assert.deepEqual(app.errors, []);
    await app.context.close();

    // 取不到注册方式（老版本后端 404）：说明与验证码都不出现，提交照旧；后端要验证码时当场亮出来
    app = await open(browser, origin, (p) => (p === '/api/auth/policy' ? { status: 404, body: { detail: 'Not Found' } }
      : p === '/api/auth/captcha' ? captchaOk('cap-late')
      : p === '/api/auth/register' ? coded(400, 'captcha_required', '注册需要先输入验证码，请刷新页面或更新简记后再试')
      : loggedOut()));
    await app.page.locator('#btnShowRegister').click();
    await settle(app, () => policyCalls(app) >= 2, '取不到注册方式时进注册视图也读过一次');
    s = await snap(app.page);
    assert.deepEqual([s.note, s.captcha, s.textarea, s.btn], [false, false, false, '创建并进入'], '取不到注册方式：按上一版的样子显示');
    await app.page.locator('#regName').fill('wangwu');
    await app.page.locator('#regPass').fill('pass-2026-ok');
    await app.page.locator('#regPass2').fill('pass-2026-ok');
    await app.page.locator('#btnAuthRegister').click();
    await until(app.page, () => !document.getElementById('capPic').hidden, null, '后端要验证码后当场亮出验证码');
    s = await snap(app.page);
    assert.deepEqual([s.captcha, s.picShown, s.error], [true, true, '注册需要先输入验证码，请刷新页面或更新简记后再试'],
      '不用刷新页面：验证码已经亮出来，后端的话原样显示');
    assert.deepEqual(app.calls.filter((c) => c.path === '/api/auth/register').map((c) => c.body), [{ name: 'wangwu', pass: 'pass-2026-ok' }],
      '取不到注册方式时提交的请求体与上一版一致（不带验证码字段）');
    assert.deepEqual(app.errors, []);
    await app.context.close();

    // 手里是「仅邀请」的旧口径（进页面后管理员刚改成自助注册）：后端要验证码后，验证码亮出来、「只接受邀请」的说明收掉
    capN = 0;
    app = await open(browser, origin, (p) => (p === '/api/auth/policy' ? policy('invite', true, false)
      : p === '/api/auth/captcha' ? captchaOk('cap-' + (++capN))
      : p === '/api/auth/register' ? coded(400, 'captcha_required', '注册需要先输入验证码，请刷新页面或更新简记后再试')
      : loggedOut()));
    await app.page.locator('#btnShowRegister').click();
    await until(app.page, () => !document.getElementById('regModeNote').hidden, null, '仅邀请的说明出来了');
    s = await snap(app.page);
    assert.deepEqual([s.note, s.captcha], [true, false], '进来时是仅邀请的样子');
    await app.page.locator('#regName').fill('zhaoliu');
    await app.page.locator('#regPass').fill('pass-2026-ok');
    await app.page.locator('#regPass2').fill('pass-2026-ok');
    await app.page.locator('#btnAuthRegister').click();
    await until(app.page, () => !document.getElementById('capPic').hidden, null, '后端要验证码后当场亮出验证码');
    s = await snap(app.page);
    assert.deepEqual([s.note, s.captcha, s.picShown, s.btn], [false, true, true, '创建并进入'],
      '服务端现在要验证码 = 已不是仅邀请：说明收掉、按自由注册的样子显示验证码，不留着旧说明误导人');
    await app.page.locator('#regCap').fill('k7km');
    await app.page.locator('#btnAuthRegister').click();
    await settle(app, () => app.calls.some((c) => c.path === '/api/auth/register' && c.body.captchaId === 'cap-1'), '带上验证码再提交');
    const again = app.calls.filter((c) => c.path === '/api/auth/register').pop().body;
    assert.deepEqual([again.name, again.pass, again.captchaId, again.captchaAnswer, again.note],
      ['zhaoliu', 'pass-2026-ok', 'cap-1', 'k7km', undefined], '已填的账号密码不丢，带的是新图的编号');
    assert.deepEqual(app.errors, []);
    await app.context.close();
  } finally {
    await browser.close();
  }
}

/* ---------- 源码层：接线、与设计稿一致、前后端错误码对得上 ---------- */
function sourceInvariants() {
  // 脚本入列在 users.js 之后（用到它的 INVITE_TOKEN / authBusy），并被 SW 预缓存
  const html = fe('index.html') + src('web/workspace/AuthCard.vue');
  assert.ok(/<script src="users\.js"><\/script>\s*<script src="auth-registration\.js"><\/script>/.test(html), 'auth-registration.js 必须紧跟在 users.js 之后加载');
  const sw = fe('sw.js');
  for (const f of ['/auth-registration.js', '/admin-registration.js']) assert.ok(sw.includes(`'${f}'`), `sw.js 预缓存清单缺少 ${f}`);
  // users.js 只留转交：注册提交与登录失败的处理不在那里重复实现
  const users = fe('users.js');
  assert.ok(/async function handleAuthRegister\(\) \{\s*(?:\/\/[^\n]*\n\s*)*await submitRegistration\(\);\s*\}/.test(users), 'handleAuthRegister 只转交给 submitRegistration');
  assert.ok(!/创建失败：/.test(users), '「创建失败：」的拼接只在 auth-registration.js 一处');
  // 与设计稿逐字一致（design/round68-auth-register.html）
  const draft = src('design/round68-auth-register.html');
  const js = fe('auth-registration.js');
  for (const text of [
    '这台服务器只接受邀请注册：请找管理员要邀请链接，打开链接后再设置用户名和密码。',
    '提交后需要<b>管理员审核</b>，通过后才能登录。',
  ]) {
    assert.ok(draft.includes(text) && js.includes(text), `注册页文案必须与设计稿一致：${text}`);
  }
  for (const text of [
    '管理员审核通过后，用刚才设置的账号和密码就能登录。<br>审核期间尝试登录，会看到「正在等待管理员审核」。',
    '验证码加载失败<br>点此重试',
  ]) {
    assert.ok(draft.includes(text) && html.includes(text), `登录卡片里的静态文案必须与设计稿一致：${text}`);
  }
  // 登录状态条里的文字来自后端（可能带着管理员填的拒绝原因）：必须先转义
  assert.ok(fnSource('frontend/auth-registration.js', 'function showLoginFailure(', '\n}\n').includes('esc(e.message)'), '状态条必须对后端文字转义');
  assert.ok(!/authNoteText'\)\.innerHTML = e\.message/.test(js), '状态条不得把后端文字直接当 HTML');
  // 前后端错误码：响应头名字两处一致；前端判断的每个码后端都真的会发。
  // 后端发码的地方有两处形态：main.py 里 coded_error(...) 与 headers={ERR_CODE_HEADER: "..."} 的字面量，
  // 以及 captcha.verify() 的返回值（register 里以变量 verdict 传给 coded_error）
  const headerName = fe('api.js').match(/res\.headers\.get\('([^']+)'\)/);
  assert.ok(headerName, 'api.js 必须读错误码响应头');
  const backend = src('backend/main.py');
  assert.ok(backend.includes(`ERR_CODE_HEADER = "${headerName[1]}"`), '前后端的错误码响应头名字必须一致');
  const sent = new Set();
  const mainLines = backend.split('\n');
  mainLines.forEach((line, i) => {
    if (!/coded_error\(|ERR_CODE_HEADER:/.test(line)) return;
    for (const m of (line + '\n' + (mainLines[i + 1] || '')).matchAll(/"([a-z]+_[a-z_]+)"/g)) sent.add(m[1]);
  });
  for (const m of src('backend/captcha.py').matchAll(/"(captcha_[a-z]+)"/g)) sent.add(m[1]);
  const used = new Set([...js.matchAll(/code (?:===|!==) '([a-z_]+)'/g)].map((m) => m[1]));
  assert.deepEqual([...used].filter((c) => !sent.has(c)), [], '前端判断了后端不会发的错误码（拼错或后端改名）');
  for (const must of ['registration_pending', 'registration_rejected', 'captcha_required', 'captcha_invalid', 'rate_limited', 'invite_only']) {
    assert.ok(sent.has(must) && used.has(must), `错误码 ${must} 前后端都要用上`);
  }
}

async function main() {
  sourceInvariants();
  const browser = await chromium.launch({ channel: 'msedge', headless: true, args: ['--no-proxy-server'] });
  let seen;
  try {
    seen = [await approveFlow(`http://${REAL_HOST}`, browser), await approveFlow(`https://${REAL_HOST}`, browser)];
  } finally {
    await browser.close();
  }
  assert.deepEqual(seen[0], seen[1], 'http 与 https 下的「需审核」注册页必须一致');
  await looks();
  await loginNotes();
  await resilience();
  console.log('AUTH_REGISTRATION_OK（三档说明 / 验证码 / 申请说明 / 申请已提交 / 登录审核状态 / 取不到时的退路；http 与 https 一致）');
}

main().catch((e) => { console.error(e.stack || e); process.exit(1); });
