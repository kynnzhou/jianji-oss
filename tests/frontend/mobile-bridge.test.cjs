'use strict';

// Round67「手机上用」扫码落地页（mobile.html）：真实页面 + 真实样式 + 真实脚本，按手机型号分三种表现。
// 覆盖：安卓三个按钮与地址 / 点「打开简记 App」没装 App 时的提示与「已拉起 App 就不提示」/ iPhone 与电脑的降级说法 /
//       发布页地址取自 shared.js / 深链格式取自 mobile-entry.js。
// 运行：node tests/frontend/mobile-bridge.test.cjs

const assert = require('node:assert/strict');
const path = require('node:path');
const { fe, withPage } = require('./_fixture.cjs');

const root = path.resolve(__dirname, '..', '..');
const abs = (p) => 'file:///' + path.join(root, 'frontend', p).replace(/\\/g, '/');

// 把 mobile.html 的样式表与脚本改成绝对路径（夹具的 buildPage 只认 index.html，这里照它的做法来）
function bridgePage(userAgent) {
  return fe('mobile.html')
    .replace(/<link rel="stylesheet" href="([^"]+)">/g, (m, href) => m.replace(href, abs(href)))
    .replace(/<script src="([^"]+)"><\/script>/g, (m, name) => m.replace(name, abs(name)))
    .replace('</head>', () => `<script>function $(s) { return document.querySelector(s); } // 落地页自己不带 $，测试里读元素用
Object.defineProperty(navigator, 'userAgent', { value: ${JSON.stringify(userAgent)}, configurable: true });</script>\n</head>`);
}

const ANDROID = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Mobile Safari/537.36';
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1';
const DESKTOP = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36';
const RELEASES = 'https://github.com/kynnzhou/jianji-release/releases';

async function main() {
  await withPage(bridgePage(ANDROID), 'mobile-bridge-android', async (page) => {
    const state = () => page.evaluate(() => ({
      addr: $('#mAddr').textContent, open: $('#mOpen').textContent,
      download: { shown: !$('#mDownload').hidden, href: $('#mDownload').href, target: $('#mDownload').target, rel: $('#mDownload').rel },
      browserShown: !$('#mBrowser').hidden, tip: $('#mTip').textContent,
    }));
    const origin = await page.evaluate(() => location.origin); // 落地页把本页所在地址当服务器地址
    assert.deepEqual(await state(), {
      addr: origin, open: '打开简记 App',
      download: { shown: true, href: RELEASES, target: '_blank', rel: 'noopener noreferrer' },
      browserShown: true, tip: '打开后会自动填好上面的地址，登录一下就能用。',
    });
    // 没装 App：这一跳不离开页面，片刻后提示先装 App
    await page.click('#mOpen');
    assert.equal(page.url().startsWith('file:///'), true, '没装 App 时页面还在原地');
    await page.waitForTimeout(2800);
    assert.equal(await page.locator('#mTip').innerText(), '没有打开简记？说明这台手机上还没装 App，先下载安装包。');
    // 装了 App：页面会转到后台（失焦 / 隐藏），这时不能提示「没装」
    await page.evaluate(() => { $('#mTip').textContent = ''; window.dispatchEvent(new Event('blur')); });
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await page.click('#mOpen');
    await page.waitForTimeout(300);
    await page.evaluate(() => window.dispatchEvent(new Event('blur'))); // App 被拉起的瞬间页面失焦
    await page.waitForTimeout(2800);
    assert.equal(await page.locator('#mTip').innerText(), '', '离开过前台就不算失败');
  });

  await withPage(bridgePage(IPHONE), 'mobile-bridge-iphone', async (page) => {
    assert.equal(await page.locator('#mOpen').innerText(), '用浏览器打开简记');
    assert.equal(await page.locator('#mDownload').isVisible(), false, 'iPhone 没有安卓安装包可下');
    assert.equal(await page.locator('#mBrowser').isVisible(), false);
    assert.match(await page.locator('#mTip').innerText(), /添加到主屏幕/);
    for (const [width, height] of [[390, 844], [1280, 800]]) {
      await page.setViewportSize({ width, height });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `落地页 ${width}px 不横向溢出`);
    }
  });

  await withPage(bridgePage(DESKTOP), 'mobile-bridge-desktop', async (page) => {
    assert.equal(await page.locator('#mOpen').innerText(), '用浏览器打开简记');
    assert.equal(await page.locator('#mDownload').isVisible(), false);
    assert.match(await page.locator('#mTip').innerText(), /电脑上直接用浏览器打开/);
  });
}

main().then(() => console.log('MOBILE_BRIDGE_TESTS_OK'));
