'use strict';

/* Round51 回归①：AI 设置管理员卡「默认模型」输入框的回填来源。
 * 钉住的不变量：管理员自己配好个人 AI 服务后，打开 AI 设置再点保存（哪怕只改别的字段），
 * 提交给 /api/ai/config 的 model 必须是「全员共用的默认模型」（defaultModel），绝不能是
 * 本人生效模型 d.model（个人服务就绪时 = 个人模型名）——修复前它被回填进输入框又原样交回去，
 * 管理员的个人模型名就这样写进了共享配置。
 *  1. 接线：接口回 defaultModel 且只回给管理员；Web 回填与安卓回填都读它；两端不再读 model 回填；
 *  2. 真实页面：回填 → 保存，提交值正确；共用默认模型没单独配过时输入框留空、保存不提交这个字段；
 *     状态行照旧显示本人生效模型（回填修的是输入框，不动状态行）。
 * 同文件顺带钉住回归②（标签建议优先已有标签）的两处调用点都带上了已有标签。
 * 页面用真实 index.html + 真实 CSS（页面脚本不加载），内联真实的 ai-admin-limits.js 与 chat.js 的
 * renderAiSettingsMeta / saveChatSettings；apiFetch 换成记录调用的桩。浏览器用本机 Edge 无头。 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('@playwright/test');

const root = path.resolve(__dirname, '..', '..');
const fe = (f) => fs.readFileSync(path.join(root, 'frontend', f), 'utf8');
const src = (f) => fs.readFileSync(path.join(root, f), 'utf8');

function wiringChecks() {
  const py = src('backend/main.py');
  assert.ok(/"defaultModel": \(str\(AI_CFG\.get\("model"\) or ""\) if admin else ""\),/.test(py),
    'GET /api/ai/config 必须回 defaultModel = 全员共用的默认模型，且只回给管理员');
  // Web：输入框回填只读 defaultModel
  const chatJs = fe('chat.js');
  assert.ok(/const dmodel = \$\('#aiModel'\);[\s\S]{0,400}?dmodel\.value = d\.defaultModel \|\| '';/.test(chatJs),
    'chat.js 的「默认模型」输入框必须用 d.defaultModel 回填');
  assert.equal(chatJs.includes("dmodel.value = d.modelIsDefault ? '' : (d.model || '')"), false,
    'chat.js 不得再用本人生效模型 d.model 回填「默认模型」输入框（会把个人模型名写进共享配置）');
  // 安卓：同一个回填点，同一个字段（Round63 自 settings_screen.dart 拆至 ai_config_page.dart）
  const dart = src('mobile/lib/features/settings/ai_config_page.dart');
  assert.ok(dart.includes("_model.text = (cfg['defaultModel'] ?? '').toString();"),
    '安卓管理员 AI 设置页的模型输入框必须用 defaultModel 回填');
  assert.equal(dart.includes("_model.text = (cfg['model'] ?? '').toString();"), false,
    '安卓不得再用本人生效模型 cfg[\'model\'] 回填模型输入框');
  // 回归②：两处调用点（手动按钮 / 保存后自动助手）都带上已有标签（Round51 第二批起还带 user_id）
  const calls = py.match(/_ai_call_assist_model\(cfg, note\["title"\], (?:content|note\["content"\]), known, /g) || [];
  assert.equal(calls.length, 2, '_ai_call_assist_model 的两处调用都必须传已有标签（known）');
}

/* 取 chat.js 里某个顶层函数的源码（到下一个顶层声明为止） */
function fnSource(chatJs, head, nextMarker) {
  const a = chatJs.indexOf(head);
  assert.ok(a > 0, `chat.js 里必须找得到 ${head}`);
  const b = chatJs.indexOf(nextMarker, a);
  assert.ok(b > a, `chat.js 里 ${head} 之后必须找得到 ${nextMarker}`);
  return chatJs.slice(a, b);
}

/* 真实 index.html：样式指向真实文件，页面脚本保持相对路径（临时目录下不存在 → 不会加载、不会执行）；
 * 末尾内联真实 ai-admin-limits.js 与 chat.js 的 renderAiSettingsMeta / saveChatSettings，外加记录调用的桩 */
function fixture() {
  const indexHtml = require('./_fixture.cjs').settingsMarkup();
  const chatJs = fe('chat.js');
  const renderFn = fnSource(chatJs, 'function renderAiSettingsMeta(d) {', '// 第四批：语义向量状态行 + 重建');
  const saveFn = chatJs.slice(chatJs.lastIndexOf('async function saveChatSettings()'));
  assert.ok(saveFn.startsWith('async function saveChatSettings()'), 'chat.js 里必须找得到 saveChatSettings');
  assert.equal(/\n(?:async )?function /.test(saveFn.slice(1)), false,
    'saveChatSettings 之后的源码不该再含别的函数声明（本测试整段内联它）');
  const abs = (m, href) => m.replace(href, 'file:///' + path.join(root, 'frontend', href).replace(/\\/g, '/'));
  const html = indexHtml.replace(/<link rel="stylesheet" href="([^"]+)">/g, abs);
  const k = html.lastIndexOf('</body>');
  return html.slice(0, k) + `<script>
    var __calls = [], __toasts = [];
    function $(sel) { return document.querySelector(sel); }
    function apiFetch(p, opts) {
      __calls.push({ path: p, method: (opts && opts.method) || 'GET', body: opts && opts.body });
      return Promise.resolve({ ok: true });
    }
    function toast(m) { __toasts.push(String(m)); }
    function setChatStatus() {}
    function loadEmbStatus() {}
    async function loadAiServerConfig() {}
    function closeChatSettings() { $('#userManageModal').hidden = true; }
    var collectAiPersonal = function () { return null; };
${fe('ai-admin-limits.js')}
${renderFn}
${saveFn}
    // /api/ai/config 的响应形状（管理员视角；__adminSave 按需覆盖模型相关的几个字段）
    var __baseCfg = ${JSON.stringify(CFG_BASE)};
    window.__adminSave = async function (over) {
      var d = Object.assign({}, __baseCfg, over || {});
      $('#userManageModal').hidden = false;
      renderAiSettingsMeta(d);                       // 真实页面：切到 AI 页签后由这里回填管理员卡
      var input = $('#aiModel').value, status = $('#aiCfgStatus').textContent;
      __calls.length = 0;
      __toasts.length = 0;
      await saveChatSettings();
      var cfg = __calls.filter(function (c) { return c.path === '/api/ai/config'; })[0];
      return { input: input, status: status, body: cfg ? cfg.body : null, toasts: __toasts.slice() };
    };
  </script>
` + html.slice(k);
}

/* /api/ai/config 的响应形状（管理员视角） */
const CFG_BASE = {
  configured: true, canEdit: true, source: 'global', model: 'shared-glm', modelIsDefault: false, defaultModel: 'shared-glm',
  reasonerModel: '', baseUrl: 'https://api.example/v1', protocol: 'openai', apiKeyMasked: 'sk-…abcd',
  dailyLimit: 100, maxTokens: 8192, audioConfigured: false, audioModel: '', visionConfigured: false, visionModel: '',
  embeddingConfigured: false, embeddingModel: '', weeklyReportEnabled: false, weeklyReportDay: 0, weeklyReportHour: 8,
  personalAllowPrivate: false,
};

async function browserChecks(html) {
  const tmp = path.join(os.tmpdir(), `ai-default-model-${process.pid}-${Date.now()}.html`);
  fs.writeFileSync(tmp, html);
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.goto('file:///' + tmp.replace(/\\/g, '/'));
    await page.waitForFunction(() => typeof saveChatSettings === 'function' && typeof __adminSave === 'function');

    // ---- 1. 管理员配好了个人服务（生效模型 = 个人模型 m），共用默认模型单独配过 ----
    const personal = await page.evaluate(() => __adminSave({ source: 'personal', model: 'm', modelIsDefault: false, defaultModel: 'shared-glm' }));
    assert.equal(personal.input, 'shared-glm', '输入框回填的必须是全员共用的默认模型，不是个人模型名');
    assert.equal(personal.body.model, 'shared-glm', '保存时提交的必须是共用默认模型——绝不能是管理员的个人模型名');
    assert.ok(personal.status.includes('（m）'), `状态行照旧显示本人生效模型：${personal.status}`);

    // ---- 2. 共用默认模型没单独配过：输入框留空，保存不提交这个字段 ----
    const unset = await page.evaluate(() => __adminSave({ source: 'personal', model: 'm', modelIsDefault: true, defaultModel: '' }));
    assert.equal(unset.input, '', '共用默认模型没配过时输入框必须留空（不能显示个人模型名 m）');
    assert.ok(unset.body, '管理员保存照常提交管理员配置');
    assert.equal('model' in unset.body, false, '输入框留空 = 不提交 model（后端语义：留空不修改）');
    assert.deepEqual(unset.toasts, ['设置已保存']);

    // ---- 3. 管理员没配个人服务：照旧回填共用默认模型 ----
    const plain = await page.evaluate(() => __adminSave({ source: 'global', model: 'shared-glm', modelIsDefault: false, defaultModel: 'shared-glm' }));
    assert.equal(plain.input, 'shared-glm');
    assert.equal(plain.body.model, 'shared-glm');

    assert.deepEqual(errors, [], '页面不得有脚本错误');
  } finally {
    await browser.close();
    fs.rmSync(tmp, { force: true });
  }
}

async function main() {
  wiringChecks();
  await browserChecks(fixture());
  console.log('AI_DEFAULT_MODEL_OK');
}

main().catch((e) => { console.error(e); process.exit(1); });
