'use strict';

/* Round51 守卫④（真实浏览器，本机 Edge 无头）：个人 AI 指令输入框（设置中心「个人使用偏好」卡）。
 * 页面 = 真实 index.html + 真实 CSS，真实加载 shared.js / events-status.js / ai-instructions.js，
 * 外加 chat.js 里逐字截出的 loadAiPrefs / closeChatSettings / saveChatSettings；apiFetch 换成带服务端状态的桩。
 * 钉住的不变量：
 *  1. 打开设置回填服务端的值，字数如实；没改动就不提交这个字段（不产生无意义的写）；
 *  2. 改了才随保存提交；清空 = 提交空串（服务端据此清空）；首尾空白不算内容；
 *  3. 超过 2000 字：就地标红并说明「保存不会生效」，保存被拦下、一个请求都不发、提示写明超了多少；
 *  4. 成员与管理员两条保存路径都带上它（管理员还会同时提交 /api/ai/config）。 */

const assert = require('node:assert/strict');
const { buildPage, fe, fnSource, withPage } = require('./_fixture.cjs');

const LOAD = ['shared.js', 'events-status.js', 'ai-instructions.js'];
const chatJs = fe('chat.js');
const saveFn = chatJs.slice(chatJs.lastIndexOf('async function saveChatSettings()'));
assert.equal(/\n(?:async )?function /.test(saveFn.slice(1)), false, 'saveChatSettings 之后的源码不该再含别的函数声明（本测试整段内联它）');
const extra = [
  fnSource('frontend/chat.js', 'async function loadAiPrefs() {', 'function closeChatSettings() {'),
  fnSource('frontend/chat.js', 'function closeChatSettings() {', 'async function saveChatSettings()'),
  saveFn,
].join('\n');

/* 页面里的桩与状态（在浏览器里执行，不能引用 Node 这边的变量） */
function setup() {
  window.__prefs = { autoSummary: false, autoTagMode: 'suggest', dailyLimit: 0, usedToday: 0, customInstructions: '' };
  window.__holdPrefs = false; // true：挂起下一次 GET /api/ai/prefs，由测试经 __held.release() 放行
  window.__respond = (rec) => {
    if (rec.path === '/api/ai/prefs') {
      if (rec.method === 'PUT') { Object.assign(window.__prefs, rec.body); return { ok: true }; }
      if (window.__holdPrefs) {
        window.__holdPrefs = false;
        return new Promise((resolve) => { window.__held = { release: () => resolve(Object.assign({}, window.__prefs)) }; });
      }
      return Object.assign({}, window.__prefs);
    }
    if (rec.path.indexOf('/api/ai/usage') === 0) return { ok: false };
    if (rec.path === '/api/ai/config') return { ok: true };
    throw new Error('未预期的请求：' + rec.path);
  };
  Object.assign(window, {
    setChatStatus() {},
    loadAiServerConfig: async () => {},
    collectAiPersonal: () => null,
  });
}

const init = '(' + setup.toString() + ')();';
const HINT = '问答、改写和摘要都会参考。只对本账号生效，手机端同样生效；留空 = 不添加。';
const BASE_PREFS = { autoSummary: false, autoTagMode: 'suggest' };

const prop = (page, js) => page.evaluate(js);
const prefsPuts = (page) => prop(page, '__calls.filter((c) => c.path === "/api/ai/prefs" && c.method === "PUT").map((c) => c.body)');
const calls = (page) => prop(page, '__calls.map((c) => c.method + " " + c.path.replace(/\\?.*$/, ""))');
const reset = (page) => prop(page, 'window.__calls.length = 0');
const toastText = (page) => prop(page, 'document.getElementById("toast").textContent');
/* 输入框的界面状态：值 / 字数 / 说明 / 是否标红（真实 CSS 的计算结果） */
const box = (page) => prop(page, `({
  value: document.getElementById('aiCustomInstructions').value,
  count: document.getElementById('aiCustomInstructionsCount').textContent,
  hint: document.getElementById('aiCustomInstructionsHint').textContent,
  over: document.getElementById('aiCustomInstructions').classList.contains('over'),
  border: getComputedStyle(document.getElementById('aiCustomInstructions')).borderTopColor,
  hintOver: document.getElementById('aiCustomInstructionsHint').classList.contains('over'),
})`);
async function type(page, value) {
  await page.evaluate((v) => {
    const ta = document.getElementById('aiCustomInstructions');
    ta.value = v;
    ta.dispatchEvent(new Event('input', { bubbles: true }));
  }, value);
}

async function browserChecks() {
  await withPage(buildPage({ load: LOAD, init, extra }), 'ai-instructions', async (page) => {
    await page.waitForFunction(() => typeof saveChatSettings === 'function' && typeof collectAiInstructions === 'function');
    const ta = page.locator('#aiCustomInstructions');
    assert.equal(await ta.getAttribute('rows'), '3', '设计稿：三行高的多行输入框');
    assert.ok(Number(await ta.getAttribute('maxlength')) > 2000,
      'maxlength 要大于 2000：硬拦在 2000 会让人以为「打不进去」是卡了，留出余量让超限状态能显示出来');
    assert.match(await ta.getAttribute('placeholder'), /例如：/, '占位示例来自设计稿');

    // ---- 1. 回填：服务端没设过 ----
    await prop(page, "document.getElementById('aiAdminSection').hidden = true; loadAiPrefs()");
    const normal = await box(page);
    assert.deepEqual(normal, { value: '', count: '0 / 2000', hint: HINT, over: false, border: normal.border, hintOver: false });
    assert.equal(await prop(page, 'document.getElementById("btnSaveSettings").disabled'), false, '读到偏好后保存钮可用');

    // ---- 2. 没改动：不提交这个字段 ----
    await prop(page, 'saveChatSettings()');
    assert.deepEqual(await prefsPuts(page), [BASE_PREFS], '没改动就不带 customInstructions');

    // ---- 1. 回填：服务端有值 ----
    const SAVED = '回答尽量用列表';
    await prop(page, `window.__prefs.customInstructions = ${JSON.stringify(SAVED)}; loadAiPrefs()`);
    assert.equal((await box(page)).value, SAVED);
    assert.equal((await box(page)).count, SAVED.length + ' / 2000', '字数如实');
    await reset(page);
    await prop(page, 'saveChatSettings()');
    assert.deepEqual(await prefsPuts(page), [BASE_PREFS], '回填后直接保存：不算改动');

    // ---- 2. 改了才提交；清空 = 提交空串 ----
    const CHANGED = '回答尽量用列表；称呼我为「周工」';
    await reset(page);
    await type(page, CHANGED);
    assert.equal((await box(page)).count, CHANGED.length + ' / 2000', '边输入边更新字数');
    await prop(page, 'saveChatSettings()');
    assert.deepEqual(await prefsPuts(page), [Object.assign({}, BASE_PREFS, { customInstructions: CHANGED })]);
    assert.equal(await prop(page, 'window.__prefs.customInstructions'), CHANGED, '服务端收到并保存');
    assert.equal(await toastText(page), '设置已保存');
    assert.equal(await prop(page, 'document.getElementById("userManageModal").hidden'), true, '保存成功后关闭设置');
    await reset(page);
    await type(page, '');
    await prop(page, 'saveChatSettings()');
    assert.deepEqual(await prefsPuts(page), [Object.assign({}, BASE_PREFS, { customInstructions: '' })], '清空要显式提交空串');
    await reset(page);
    await type(page, '  \n 新的要求 \n ');
    assert.equal((await box(page)).count, '4 / 2000', '字数按去掉首尾空白后算');
    await prop(page, 'saveChatSettings()');
    assert.equal((await prefsPuts(page))[0].customInstructions, '新的要求', '首尾空白不算内容');

    // ---- 3. 超过 2000 字：就地标红说明、保存拦下、一个请求都不发 ----
    const before = await prop(page, 'JSON.stringify(window.__prefs)');
    await reset(page);
    await type(page, '字'.repeat(2001));
    const over = await box(page);
    assert.equal(over.count, '超出 1 字');
    assert.equal(over.over, true, '输入框标红');
    assert.notEqual(over.border, normal.border, '标红走真实 CSS（.settings-textarea.over）');
    assert.equal(over.hintOver, true, '说明文字标红');
    assert.equal(over.hint, '超出上限，保存不会生效；请精简到 2000 字以内。');
    await prop(page, "document.getElementById('userManageModal').hidden = false; saveChatSettings()"); // 设置开着时点保存
    assert.deepEqual(await calls(page), [], '超限时不得发出任何保存请求');
    assert.equal(await toastText(page), '个人 AI 指令最多 2000 字（现在 2001 字），请精简后再保存');
    assert.equal(await prop(page, 'document.getElementById("userManageModal").hidden'), false, '保存被拦下，设置不关闭（让人接着改）');
    assert.equal(await prop(page, 'JSON.stringify(window.__prefs)'), before, '服务端值原样未动');
    // 正好 2000 字可以保存
    await type(page, '字'.repeat(2000));
    const edge = await box(page);
    assert.equal(edge.count, '2000 / 2000');
    assert.equal(edge.over, false);
    assert.equal(edge.border, normal.border, '回到上限内，标红消失');
    await prop(page, 'saveChatSettings()');
    assert.equal((await prefsPuts(page))[0].customInstructions.length, 2000);

    // ---- 4. 管理员保存：管理员配置与个人指令同一次提交都带上 ----
    await prop(page, "document.getElementById('userManageModal').hidden = false; document.getElementById('aiAdminSection').hidden = false;");
    await reset(page);
    await type(page, '管理员的长期要求');
    await prop(page, 'saveChatSettings()');
    const sent = await calls(page);
    assert.ok(sent.includes('PUT /api/ai/config'), '管理员照常提交管理员配置');
    assert.ok(sent.includes('PUT /api/ai/prefs'), '同一次保存也提交个人指令');
    assert.equal((await prefsPuts(page))[0].customInstructions, '管理员的长期要求');

    // ---- 5. 网络慢时接口迟到：用户已经在写，回填不得盖掉正在写的内容 ----
    await prop(page, 'loadAiPrefs()'); // 先按服务端值回填一次（下文「服务端值没变」以此为基准）
    const settled = (await box(page)).value;
    await prop(page, 'window.__holdPrefs = true; void loadAiPrefs()'); // 这一次回填被挂起（不等它）
    await page.waitForFunction(() => !!window.__held);
    await type(page, '正在写的半句话');
    await prop(page, 'window.__held.release()');
    await page.waitForTimeout(50);
    assert.equal((await box(page)).value, '正在写的半句话', '服务端值没变：迟到的回填不得盖掉用户正在写的内容');
    // 用户没动输入框：回填照常生效（在别的设备上改过也能看到最新值）
    await prop(page, `window.__prefs.customInstructions = '另一台设备写的'; loadAiPrefs()`);
    assert.equal((await box(page)).value, '另一台设备写的');
    assert.equal(settled, '管理员的长期要求');
  });
}

browserChecks().then(() => console.log('AI_INSTRUCTIONS_OK')).catch((e) => { console.error(e); process.exit(1); });
