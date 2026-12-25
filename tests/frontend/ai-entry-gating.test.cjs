'use strict';

/* 速赢批 A3 回归（Round44 修订）：AI 服务端未配置（aiServerConfigured===false）
 * 时的联动（design/round34-ai-entry-gating.html 方案 C，stub 全局、无服务依赖）。
 * 钉住的不变量：
 *  1. null（未知/网络失败）→ 全部维持现状，不得因一次请求失败藏功能；
 *  2. false → 入口恒显示（Round44：藏了连「去配置」都找不到），仅浮动格式条
 *     .ft-ai 隐藏，AI 面板切空态卡（会话条/消息区/输入区收起），管理员附
 *     「去配置」、普通用户纯说明；
 *  3. true → 全部恢复；
 *  4. 接线：index.html 挂 .js-ai-entry 的入口齐全、ai-entry.js 入列加载与 SW
 *     预缓存、chat.js loadAiServerConfig 调用联动、events-toolbar 建条后套用、
 *     style.css 有 .ai-off 收起与 [hidden] 压制规则。 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('@playwright/test');

function fixtureHtml(aiEntryJs) {
  return `<!DOCTYPE html><html><head><style>
    .js-ai-entry[hidden] { display: none !important; }
    .ft-bar .ft-ai[hidden] { display: none; }
    .ai-empty[hidden] { display: none; }
    .ctx-page[data-page=ai].ai-off .conv-bar,
    .ctx-page[data-page=ai].ai-off .chat-messages,
    .ctx-page[data-page=ai].ai-off .chat-input-area { display: none; }
    .chat-messages { display: block; }
    .conv-bar { display: flex; }
    .chat-input-area { display: flex; }
  </style></head><body>
    <button class="icon-btn js-ai-entry" id="btnToggleChat">chat</button>
    <button class="ghost-btn js-ai-entry" id="btnAiAssist">assist</button>
    <button class="ctx-tab js-ai-entry" id="tabAi">AI</button>
    <button class="js-ai-entry" id="mChat">mobile</button>
    <aside id="paneChat"><section class="ctx-page" data-page="ai" id="aiPage">
      <div class="conv-bar" id="convBar"></div>
      <div class="ai-empty" id="aiEmptyState" hidden>
        <div class="d">x</div>
        <button class="ghost-btn" id="btnAiGoConfig" hidden>去配置</button>
      </div>
      <div class="chat-messages" id="chatMessages"></div>
      <div class="chat-input-area" id="composer"></div>
    </section></aside>
    <div class="ft-bar"><button class="tb ft-ai" id="ftAi">rw</button></div>
    <script>
      function $(sel) { return document.querySelector(sel); }
      var currentUser = { role: 'admin' };
      var aiServerConfigured = null;
    </script>
    <script>${aiEntryJs}</script>
    <script>
      window.__run = function (configured, role, aiEnabled) {
        aiServerConfigured = configured;
        currentUser = { role: role, aiEnabled: aiEnabled === undefined ? true : aiEnabled };
        applyAiEntryState();
        return {
          toggleHidden: $('#btnToggleChat').hidden,
          assistHidden: $('#btnAiAssist').hidden,
          tabHidden: $('#tabAi').hidden,
          mobileHidden: $('#mChat').hidden,
          ftAiHidden: $('#ftAi').hidden,
          emptyHidden: $('#aiEmptyState').hidden,
          convOff: getComputedStyle($('#convBar')).display === 'none',
          msgsOff: getComputedStyle($('#chatMessages')).display === 'none',
          composerOff: getComputedStyle($('#composer')).display === 'none',
          goVisible: !$('#btnAiGoConfig').hidden,
          desc: $('#aiEmptyState .d').textContent
        };
      };
    </script>
  </body></html>`;
}

async function main() {
  const root = path.resolve(__dirname, '..', '..');
  const fe = (f) => fs.readFileSync(path.join(root, 'frontend', f), 'utf8');
  const aiEntryJs = fe('ai-entry.js');
  const tmp = path.join(os.tmpdir(), `ai-gating-${process.pid}-${Date.now()}.html`);
  fs.writeFileSync(tmp, fixtureHtml(aiEntryJs));

  // ---- 接线断言（真实文件，防「函数对但没接上」）----
  const indexHtml = fe('index.html');
  assert.equal((indexHtml.match(/js-ai-entry/g) || []).length >= 4, true, 'index.html 至少四处入口挂 .js-ai-entry（顶栏/助手/AI tab/移动端）');
  assert.ok(indexHtml.includes('id="aiEmptyState"'), 'index.html 必须有空态卡');
  assert.ok(indexHtml.includes('id="btnAiGoConfig"'), 'index.html 必须有去配置按钮');
  assert.ok(indexHtml.includes('<script src="ai-entry.js"></script>'), 'ai-entry.js 必须入列加载');
  const sw = fe('sw.js');
  assert.ok(sw.includes("'/ai-entry.js'"), 'sw.js 预缓存必须含 ai-entry.js');
  assert.ok(sw.includes("jianji-static-v100"), '资产改动必须升 SW 缓存版本（此钉随每次 SW bump 同步更新）');
  const styleCss = fe('style.css');
  assert.ok(styleCss.includes('.ai-off'), 'style.css 必须有 ai-off 收起规则');
  assert.ok(styleCss.includes('.js-ai-entry[hidden]'), 'style.css 必须有入口 [hidden] 压制规则');
  const chatJs = fe('chat.js');
  assert.ok(/loadAiServerConfig[\s\S]*?applyAiEntryState\(\)/.test(chatJs), 'chat.js loadAiServerConfig 必须调用联动');
  assert.ok(fe('events-toolbar.js').includes('applyAiEntryState()'), 'events-toolbar 建条后必须套用联动');

  // ---- DOM 行为断言 ----
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    const page = await browser.newPage();
    await page.goto('file:///' + tmp.replace(/\\/g, '/'));

    const unknown = await page.evaluate('window.__run(null, "user")');
    assert.equal(unknown.toggleHidden, false, 'null 态：顶栏入口必须维持显示');
    assert.equal(unknown.assistHidden, false, 'null 态：助手按钮维持显示');
    assert.equal(unknown.tabHidden, false, 'null 态：AI tab 维持显示');
    assert.equal(unknown.mobileHidden, false, 'null 态：移动端入口维持显示');
    assert.equal(unknown.ftAiHidden, false, 'null 态：格式条 AI 项维持显示');
    assert.equal(unknown.emptyHidden, true, 'null 态：空态卡不得出现');

    const offAdmin = await page.evaluate('window.__run(false, "admin")');
    assert.equal(offAdmin.toggleHidden, false, 'false 态：入口恒显示（Round44）');
    assert.equal(offAdmin.assistHidden, false, 'false 态：助手按钮恒显示');
    assert.equal(offAdmin.tabHidden, false, 'false 态：AI tab 恒显示');
    assert.equal(offAdmin.mobileHidden, false, 'false 态：移动端入口恒显示');
    assert.equal(offAdmin.ftAiHidden, true, 'false 态：格式条 AI 项隐藏');
    assert.equal(offAdmin.emptyHidden, false, 'false 态：空态卡显示');
    assert.equal(offAdmin.convOff, true, 'false 态：会话条收起');
    assert.equal(offAdmin.msgsOff, true, 'false 态：消息区收起');
    assert.equal(offAdmin.composerOff, true, 'false 态：输入区收起');
    assert.equal(offAdmin.goVisible, true, 'false 态 admin：去配置按钮可见');
    assert.ok(offAdmin.desc.includes('你还没有配置'), 'false 态 admin：文案面向管理员');

    const offUser = await page.evaluate('window.__run(false, "user")');
    assert.equal(offUser.toggleHidden, false, 'false 态 user：入口同样恒显示');
    assert.equal(offUser.goVisible, false, 'false 态 user：去配置按钮不可见');
    assert.ok(offUser.desc.includes('管理员还没有配置'), 'false 态 user：文案指向管理员');

    // Round36：按用户 AI 授权——aiEnabled=false 单独成门（服务已配置也算 off）
    const denied = await page.evaluate('window.__run(true, "user", false)');
    assert.equal(denied.toggleHidden, false, '未开通：入口恒显示');
    assert.equal(denied.ftAiHidden, true, '未开通：格式条 AI 项隐藏');
    assert.equal(denied.emptyHidden, false, '未开通：空态卡显示');
    assert.equal(denied.convOff, true, '未开通：会话条收起');
    assert.equal(denied.goVisible, false, '未开通：去配置按钮不可见（开关在管理员手里）');
    assert.ok(denied.desc.includes('管理员未为你开通'), '未开通：文案说明联系管理员开通');

    const on = await page.evaluate('window.__run(true, "user")');
    assert.equal(on.toggleHidden, false, 'true 态：入口恢复显示');
    assert.equal(on.ftAiHidden, false, 'true 态：格式条 AI 项恢复');
    assert.equal(on.emptyHidden, true, 'true 态：空态卡收起');
    assert.equal(on.composerOff, false, 'true 态：输入区恢复');

    console.log('AI_ENTRY_GATING_OK');
  } finally {
    await browser.close();
    fs.rmSync(tmp, { force: true });
  }
}

main().catch(e => { console.error(e); process.exit(1); });
