'use strict';
// 晨雾：真实工作区、长书架和三态主题。请求由本地 fixture 应答。
const assert = require('node:assert/strict');
const { chromium } = require('@playwright/test');
const { openRealPage, REAL_HOST } = require('./_fixture.cjs');
const notebooks = Array.from({ length: 30 }, (_, i) => ({
  id: `b${i}`, name: i ? '长笔记本名'.repeat(6) + i : '日常随笔', aiExcluded: i === 1,
}));
const notes = [{ id: 'n0', notebookId: 'b0', title: '雨后的植物园', tags: ['旅行/杭州'],
  content: '![湖面](/lake.webp)\n\n' + '正文\n\n'.repeat(50), createdAt: Date.now(), updatedAt: Date.now() }];
const user = { id: 'u', name: '小林', role: 'admin', status: 'active' };
const respond = () => ({ status: 200, body: { ok: true, user, users: [user], notebooks, notes, items: [] } });
const paper = 'rgb(251, 252, 249)', night = 'rgb(20, 41, 53)';
async function run(browser) {
  const { page, errors, context } = await openRealPage(browser, `https://${REAL_HOST}`, respond, { width: 1440 });
  page.setDefaultTimeout(5000);
  const style = (selector, key = 'backgroundColor') => page.locator(selector).first().evaluate((el, k) => getComputedStyle(el)[k], key);
  const theme = async (pref, scheme, color) => {
    await page.emulateMedia({ colorScheme: scheme });
    if (pref) await page.evaluate(p => applyTheme(p), pref);
    await page.waitForFunction(c => document.querySelector('meta[name="theme-color"]').content === c, color);
    assert.equal(await style('#paneNotebooks'), color);
    await page.waitForFunction(c => getComputedStyle(document.querySelector('#mobileNav')).backgroundColor === c, color);
  };
  await page.locator('.notebook-item').first().click();
  await page.locator('.note-item').first().click();
  await page.locator('[data-mode=preview]').click();
  await theme('dark', 'light', night);
  await theme('light', 'dark', paper);
  await theme('auto', 'dark', night);
  await theme(null, 'light', paper);
  await page.waitForFunction(() => getComputedStyle(document.querySelector('.pane-editor')).backgroundColor === 'rgb(255, 254, 250)');
  const listTone = await page.locator('#paneNotes').evaluate(el => {
    const ctx = document.createElement('canvas').getContext('2d');
    ctx.fillStyle = getComputedStyle(el).backgroundColor;
    ctx.fillRect(0,0,1,1);
    return [...ctx.getImageData(0,0,1,1).data];
  });
  assert.ok(listTone.every((v,i) => Math.abs(v - [247.5,249.55,247.25,255][i]) <= .51), '晨雾列表为纸色 65% 与页面底色 35% 混合');
  assert.equal(await style('.pane-editor'), 'rgb(255, 254, 250)');
  assert.equal(await style('.note-item.active'), 'rgb(222, 237, 238)');
  assert.equal(await page.locator('.notebook-item.active').evaluate(el => getComputedStyle(el, '::before').backgroundColor), 'rgb(237, 121, 73)');
  await page.waitForFunction(() => document.querySelector('.preview-inner img')?.naturalWidth > 0);
  assert.ok(await page.locator('.preview-inner img').evaluate(img => Math.abs(img.height - img.width * img.naturalHeight / img.naturalWidth) < 1), '正文图片不裁剪');
  await page.locator('.note-more').first().focus();
  assert.equal(await style('.note-more', 'opacity'), '1');
  await page.locator('#btnSelectNotes').click();
  await page.locator('.note-item').first().click();
  assert.equal(await style('.note-item[aria-pressed=true]', 'paddingLeft'), '34px');
  await page.locator('.selbar [data-a=cancel]').click();
  await page.setViewportSize({ width: 1024, height: 740 });
  await page.waitForFunction(() => document.querySelector('#paneNotes').offsetWidth === 236);
  assert.equal(await page.locator('.qc-foot').evaluate(e => e.offsetHeight), 32, '窄栏中常用速记操作不换行');
  await page.locator('.notebook-item').nth(1).hover();
  assert.ok(await page.locator('.nb-noai-mark').evaluate(e => e.getBoundingClientRect().top >= e.parentNode.querySelector('.nb-name').getBoundingClientRect().bottom), '长名称不遮住隐私标记');
  await page.locator('.notebook-item').last().scrollIntoViewIfNeeded();
  assert.ok(await page.locator('.notebook-item').last().evaluate(e => e.getBoundingClientRect().bottom <= document.querySelector('.pane-foot').getBoundingClientRect().top + 1));
  await page.locator('#connState').click();
  await page.locator('#btnSyncClose').click();
  await page.setViewportSize({ width: 320, height: 700 });
  await page.locator('[data-pane=notebooks]').click();
  assert.equal(await style('.nb-hide', 'opacity'), '1');
  await page.locator('[data-pane=mid]').click();
  assert.equal(await style('.note-more', 'opacity'), '1');
  await page.waitForFunction(() => getComputedStyle(document.querySelector('#searchInput')).fontSize === '16px');
  await theme('auto', 'dark', night);
  await theme(null, 'light', paper);
  assert.deepEqual(errors, []);
  await context.close();
}
(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try { await run(browser); console.log('MIST_UI_OK'); } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
