'use strict';

/* 2026-12-22 守卫（真实浏览器，本机 Edge 无头）：后台通知不得顶掉带动作的提示；用户自己操作的反馈照旧及时。
 * 起因：飞牛商店审核整改的端到端测试时好时坏——应用后台刷新弹的「已同步其他设备的更新」把刚删笔记后的
 * 「已移入回收站 · 撤销」整个顶掉，撤销入口被抹掉（误触低成本，规则 16/18）。
 * 页面 = 真实 index.html + 真实 CSS，真实加载 events-status.js；计时器用 Playwright 假时钟快进。
 * 钉住的不变量：
 *  1. 动作提示显示期间来后台通知（toastBackground）：动作提示原样保留（文字与撤销按钮都在）；
 *  2. 动作提示结束（点撤销 / 8 秒到时）后，暂存的后台通知才显示，且只留最后一条；
 *  3. 没有动作提示时后台通知与普通提示一样立即显示、1.6 秒收起；
 *  4. 用户自己操作的结果提示（toast）照旧立即显示、该顶就顶——反馈必须及时；此时暂存的后台通知作废，
 *     不得在之后的某个时刻冒出来；
 *  5. 动作提示结束后撤销按钮必须清掉（否则之后的后台通知都会被误当成「动作提示还在」）；
 *  6. 实时刷新的「已同步其他设备的更新」必须走 toastBackground（它是后台通知，这是本守卫的来由）。 */

const assert = require('node:assert/strict');
const { fe, buildPage, withPage } = require('./_fixture.cjs');

function wiringChecks() {
  const status = fe('events-status.js');
  assert.equal((status.match(/function toastBackground\(/g) || []).length, 1, 'toastBackground 只能定义一处（events-status.js）');
  const eff = fe('efficiency.js');
  assert.ok(eff.includes("toastBackground('已同步其他设备的更新')"), '实时刷新的提示必须走 toastBackground（后台通知）');
  assert.ok(!eff.includes("toast('已同步其他设备的更新')"), '实时刷新的提示不得再走普通 toast');
}

const html = buildPage({ load: ['shared.js', 'events-status.js'], init: '' });

const snapshot = (page) => page.evaluate(() => {
  const el = document.getElementById('toast');
  return {
    text: el.textContent,
    msg: el.querySelector('span') ? el.querySelector('span').textContent : null,
    action: el.querySelector('.toast-act') ? el.querySelector('.toast-act').textContent : null,
    shown: el.classList.contains('show'),
  };
});
const call = (page, code) => page.evaluate(code);

wiringChecks();

withPage(html, 'toast-priority', async (page) => {
  await page.clock.install();

  // 3. 没有动作提示：后台通知与普通提示一样立即显示、1.6 秒收起
  await call(page, () => toastBackground('后台第一条'));
  assert.deepEqual(await snapshot(page), { text: '后台第一条', msg: null, action: null, shown: true }, '没有动作提示时后台通知立即显示');
  await page.clock.runFor(1700);
  assert.equal((await snapshot(page)).shown, false, '后台通知按 1.6 秒收起');

  // 1. 动作提示显示期间来后台通知：动作提示原样保留
  await call(page, () => { window.__undone = 0; toastAction('已移入回收站', '撤销', () => { window.__undone++; }); });
  assert.deepEqual(await snapshot(page), { text: '已移入回收站撤销', msg: '已移入回收站', action: '撤销', shown: true });
  await call(page, () => toastBackground('已同步其他设备的更新'));
  let s = await snapshot(page);
  assert.equal(s.msg, '已移入回收站', '动作提示的文字不被后台通知顶掉');
  assert.equal(s.action, '撤销', '撤销按钮还在');
  assert.equal(s.text, '已移入回收站撤销', '整条提示还是那条动作提示');
  assert.equal(s.shown, true);
  // 后台通知不该给动作提示挂上 1.6 秒的计时器：过了一会儿动作提示还显示着
  await page.clock.runFor(1700);
  assert.equal((await snapshot(page)).shown, true, '动作提示不会在 1.6 秒后被收起');

  // 2. 再来一条后台通知：只留最后一条
  await call(page, () => toastBackground('后台第二条'));
  s = await snapshot(page);
  assert.equal(s.action, '撤销', '第二条后台通知同样不顶掉撤销');
  assert.equal(s.msg, '已移入回收站');

  // 2. 8 秒到时：动作提示结束，暂存的最后一条才显示（前面已快进 1.7 秒，这里再走 6.3 秒刚好到点）
  await page.clock.runFor(6300);
  assert.deepEqual(await snapshot(page), { text: '后台第二条', msg: null, action: null, shown: true }, '动作提示到时后显示暂存的最后一条后台通知，撤销按钮清掉');
  await page.clock.runFor(1700);
  assert.equal((await snapshot(page)).shown, false, '暂存的后台通知按自己的 1.6 秒收起');

  // 1 + 4. 动作提示期间，用户自己操作的结果提示照旧立即显示（该顶就顶）；暂存的后台通知作废
  await call(page, () => toastAction('已恢复 1 篇参与 AI', '撤销', () => { window.__undone++; }));
  await call(page, () => toastBackground('已同步其他设备的更新'));
  assert.equal((await snapshot(page)).action, '撤销');
  await call(page, () => toast('有 2 篇没能恢复：没有权限'));
  assert.deepEqual(await snapshot(page), { text: '有 2 篇没能恢复：没有权限', msg: null, action: null, shown: true }, '用户自己操作的失败反馈必须立即显示，不被压后');
  await page.clock.runFor(1700);
  assert.equal((await snapshot(page)).shown, false);
  await page.clock.runFor(8000);
  assert.equal((await snapshot(page)).text, '有 2 篇没能恢复：没有权限', '作废的后台通知不会在之后冒出来（提示内容没变）');
  assert.equal((await snapshot(page)).shown, false);
  // 4. 之后来一条动作提示并点掉：没有新的后台通知时什么都不该补显（暂存的那条已作废）
  await call(page, () => toastAction('已移入回收站', '撤销', () => { window.__undone++; }));
  await call(page, () => document.querySelector('#toast .toast-act').click());
  assert.deepEqual(await snapshot(page), { text: '', msg: null, action: null, shown: false }, '作废的后台通知不得借着下一条动作提示冒出来');

  // 2 / 5. 点撤销结束动作提示：撤销按钮清掉，暂存的后台通知显示
  await call(page, () => toastAction('已移入回收站', '撤销', () => { window.__undone++; }));
  await call(page, () => toastBackground('已同步其他设备的更新'));
  assert.equal((await snapshot(page)).action, '撤销');
  // 假时钟下页面不出新帧，Playwright 的「等元素稳定」过不去：直接在页面里触发点击
  await call(page, () => document.querySelector('#toast .toast-act').click());
  assert.equal(await call(page, () => window.__undone), 2, '撤销动作执行了一次（前两条动作提示不是点掉的，上一条点过一次）');
  assert.deepEqual(await snapshot(page), { text: '已同步其他设备的更新', msg: null, action: null, shown: true }, '点撤销后：按钮清掉，显示暂存的后台通知');

  // 5. 撤销自己给出的结果提示，优先于暂存的后台通知
  await call(page, () => toastAction('已移入回收站', '撤销', () => { window.__undone++; toast('已恢复「薪资表」'); }));
  await call(page, () => toastBackground('已同步其他设备的更新'));
  await call(page, () => document.querySelector('#toast .toast-act').click());
  assert.equal(await call(page, () => window.__undone), 3);
  assert.deepEqual(await snapshot(page), { text: '已恢复「薪资表」', msg: null, action: null, shown: true }, '撤销后显示结果提示（结果提示取代后台通知）');

  // 3. 动作提示彻底结束后，普通提示恢复「立即显示、1.6 秒收起」
  await call(page, () => toast('第三条'));
  assert.equal((await snapshot(page)).text, '第三条');
  await page.clock.runFor(1700);
  assert.equal((await snapshot(page)).shown, false);
}).then(() => console.log('TOAST_PRIORITY_OK')).catch((e) => { console.error(e); process.exit(1); });
