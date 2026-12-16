'use strict';

/* Round31 P2 回归：iOS 加屏引导条（tail.js 注入 .pwa-hint）。
 * 三条铁律：①仅 iOS/iPadOS UA 网页内出现；②点「知道了」/✕ 后 localStorage 标记 + 永不再弹；
 * ③桌面 UA 与加屏（standalone 模拟）一律不出现。样式令牌在 style.css（此处只测 DOM 行为）。 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('@playwright/test');

const IPHONE_UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1';
const DESKTOP_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36';

function fixtureHtml(tailJs) {
  return `<!DOCTYPE html><html><body>
    <script>${tailJs}</script>
  </body></html>`;
}

async function newPage(browser, opts) {
  const ctx = await browser.newContext({
    userAgent: opts.ua,
    hasTouch: !!opts.ios,
    isMobile: !!opts.ios,
    viewport: { width: 390, height: 844 },
  });
  const page = await ctx.newPage();
  return { ctx, page };
}

async function main() {
  const root = path.resolve(__dirname, '..', '..');
  const tailJs = fs.readFileSync(path.join(root, 'frontend', 'tail.js'), 'utf8');
  const tmp = path.join(os.tmpdir(), `pwa-hint-${process.pid}-${Date.now()}.html`);
  fs.writeFileSync(tmp, fixtureHtml(tailJs));

  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    // ① iPhone UA：出现；「知道了」关闭后写标记；重开不再出现
    {
      const { ctx, page } = await newPage(browser, { ua: IPHONE_UA, ios: true });
      await page.goto('file:///' + tmp.replace(/\\/g, '/'));
      await page.waitForSelector('.pwa-hint', { timeout: 5000 });
      assert.ok(await page.locator('.pwa-hint .go').isVisible(), '「知道了」按钮必须可见');
      assert.ok((await page.textContent('.pwa-hint .tx')).includes('添加到主屏幕'), '文案必须含「添加到主屏幕」');
      await page.click('.pwa-hint .go');
      assert.equal(await page.locator('.pwa-hint').count(), 0, '点击后引导条必须移除');
      const flag = await page.evaluate(() => localStorage.getItem('jianji.pwaHintDismissed'));
      assert.equal(flag, '1', '关闭必须写 localStorage 标记');
      await page.reload();
      assert.equal(await page.locator('.pwa-hint').count(), 0, '标记后刷新不得再弹');
      await ctx.close();
    }
    // ② ✕ 按钮同样可关闭
    {
      const { ctx, page } = await newPage(browser, { ua: IPHONE_UA, ios: true });
      await page.goto('file:///' + tmp.replace(/\\/g, '/'));
      await page.waitForSelector('.pwa-hint', { timeout: 5000 });
      await page.click('.pwa-hint .x');
      assert.equal(await page.locator('.pwa-hint').count(), 0, '✕ 必须同样关闭');
      await ctx.close();
    }
    // ③ 桌面 UA：绝不出现
    {
      const { ctx, page } = await newPage(browser, { ua: DESKTOP_UA, ios: false });
      await page.goto('file:///' + tmp.replace(/\\/g, '/'));
      await page.waitForTimeout(300);
      assert.equal(await page.locator('.pwa-hint').count(), 0, '桌面 UA 不得出现引导条');
      await ctx.close();
    }
    console.log('PWA_HINT_OK');
  } finally {
    await browser.close();
    fs.rmSync(tmp, { force: true });
  }
}

main().catch(e => { console.error(e); process.exit(1); });
