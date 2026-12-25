'use strict';

/* 注册入口守卫（2026-12-24。1.0.51 上架后用户实测：「刚新装的，没有注册的地方」）。
 *
 * 缺陷：2026-08-22 起 frontend/events.js 的 init() 只要页面用 https 打开，就把「没有账号？创建新用户」
 * 藏起来，且不看服务器上有没有用户——空库的第一个管理员只能靠它创建，于是新装的服务器用 https
 * 打开就谁都登不进去。局域网 http 与安卓端没有这层隐藏，所以一直没被发现（e2e 冒烟走的是 http）。
 *
 * 不变量：注册入口恒显示、与协议无关；谁能注册由后端 /api/auth/register 判定
 *（空库：第一个注册者即管理员；非空库：必须带管理员发的邀请链接，或由管理员在控制台建号）。
 *
 * 做法：页面在真实的 http:// 与 https:// 源上各打开一次——请求全部由测试拦截应答（不出网、不需要
 * 证书），跑的是真实 index.html + 全部页面脚本与真实的 init()。两种协议下登录页必须一模一样。
 * 运行：node tests/frontend/register-entry.test.cjs */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('@playwright/test');
const { fe, src, fnSource, openRealPage, REAL_HOST } = require('./_fixture.cjs');

const ROOT = path.resolve(__dirname, '..', '..');
const FE = path.join(ROOT, 'frontend');

const loggedOut = () => ({ status: 401, body: { detail: '未登录或会话已失效' } });

const snapshot = () => {
  const box = (id) => {
    const el = document.getElementById(id);
    const r = el.getBoundingClientRect();
    return { hidden: el.hidden, shown: r.width > 0 && r.height > 0 };
  };
  return { protocol: location.protocol, login: box('authLoginView'), register: box('btnShowRegister'),
    forgot: box('btnShowForgot'), registerView: box('authRegisterView') };
};

async function behavior() {
  const browser = await chromium.launch({ channel: 'msedge', headless: true, args: ['--no-proxy-server'] });
  const seen = [];
  try {
    for (const origin of [`http://${REAL_HOST}`, `https://${REAL_HOST}`]) {
      const app = await openRealPage(browser, origin, (p) => (p === '/api/auth/register'
        ? { status: 403, body: { detail: '这台服务器只接受邀请注册' } }  // 模拟已有用户的服务器
        : loggedOut()));
      const { page } = app;
      await page.locator('#authScreen').waitFor({ state: 'visible', timeout: 15000 });
      const s = await page.evaluate(snapshot);
      assert.equal(s.protocol, origin.split(':')[0] + ':');
      assert.deepEqual(s.register, { hidden: false, shown: true }, `${origin}：登录页必须显示「创建新用户」`);
      assert.deepEqual([s.login.shown, s.forgot.shown, s.registerView.shown], [true, true, false]);
      seen.push({ ...s, protocol: '' });

      // 点入口进注册视图、填表提交：请求原样发给后端（没带邀请令牌），后端的拒绝原因原样显示
      await page.locator('#btnShowRegister').click();
      await page.locator('#regName').fill('新来的人');
      await page.locator('#regPass').fill('pass-2026-ok');
      await page.locator('#regPass2').fill('pass-2026-ok');
      await page.locator('#btnAuthRegister').click();
      await page.waitForFunction(() => document.getElementById('authError').textContent, null, { timeout: 10000 });
      assert.equal(await page.locator('#authError').textContent(), '创建失败：这台服务器只接受邀请注册');
      assert.deepEqual(app.calls.filter((c) => c.path === '/api/auth/register').map((c) => [c.method, c.body]),
        [['POST', { name: '新来的人', pass: 'pass-2026-ok' }]]);
      assert.deepEqual(app.errors, [], '页面不得有脚本错误');
      await app.context.close();
    }
    assert.deepEqual(seen[0], seen[1], 'http 与 https 下的登录页必须一致');
  } finally {
    await browser.close();
  }
}

function sourceInvariants() {
  // 入口只允许一处引用：点一下切到注册视图。别处（含未来的新代码）不得引用它来改可见性。
  const refs = [];
  for (const f of fs.readdirSync(FE).filter((n) => n.endsWith('.js'))) {
    const code = fe(f);
    let at = code.indexOf('btnShowRegister');
    while (at >= 0) {
      refs.push(`${f}: ${code.slice(at, at + 110).replace(/\s+/g, ' ')}`);
      at = code.indexOf('btnShowRegister', at + 1);
    }
  }
  assert.equal(refs.length, 1, `前端脚本里「创建新用户」入口只允许一处引用（点击切到注册视图），不许在别处改它的可见性：\n${refs.join('\n')}`);
  assert.ok(/addEventListener\('click'[\s\S]*showAuthView\('register'\)/.test(refs[0]), '入口唯一的用途是切到注册视图');
  // 登录 / 注册视图的切换不按协议做决定
  for (const name of ['showAuthScreen', 'showAuthView']) {
    const src = fnSource('frontend/users.js', `function ${name}(`, '\n}\n');
    assert.ok(!/protocol/.test(src), `${name}() 不得按协议决定显示哪个视图`);
  }
  // 标记与样式：按钮在登录视图里、不带 hidden 属性、没有样式表规则藏着它
  const html = fe('index.html') + src('web/workspace/AuthCard.vue');
  assert.ok(/<div id="authLoginView"[^>]*>[\s\S]*?<button class="auth-link" id="btnShowRegister">没有账号？创建新用户<\/button>/.test(html),
    '登录视图里必须有「创建新用户」按钮，且不带 hidden 属性');
  for (const f of fs.readdirSync(FE).filter((n) => n.endsWith('.css'))) {
    assert.ok(!fe(f).includes('btnShowRegister'), `${f} 不得用样式藏注册入口`);
  }
}

async function main() {
  sourceInvariants();
  await behavior();
  console.log('REGISTER_ENTRY_OK（http 与 https 下注册入口均显示；点击可进注册视图；源码层入口仅一处引用）');
}

main().catch((e) => { console.error(e.stack || e); process.exit(1); });
