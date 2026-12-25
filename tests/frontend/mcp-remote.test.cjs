'use strict';

/* Round53 守卫（纯 Node + 真实浏览器）：远程 MCP 接入——设置「开发者工具 → MCP 工具」区。
 * 钉住的不变量：
 *  1. 配置文本按「令牌状态 × 客户端页签」生成，且只有 mcp-remote.js 一处定义（users.js 不再各写一份）；
 *     刚创建的令牌嵌明文，历史令牌只放占位符，没有令牌时配置框隐藏只留引导；
 *  2. 工具数徽标与后端 mcp_tools.TOOL_NAMES 的个数一致（两边漂移先红）；
 *  3. 与设计稿逐字一致：两种客户端的配置形态、Claude Code 页签的提示、提醒文案对 tests/fixtures/design/round53-remote-mcp.html；
 *     通用配置页签的提示对 tests/fixtures/design/round55-mcp-copy.html（Round55：Claude 网页版 / 桌面版的连接器要公网才连得上，
 *     只在局域网的用户改指「Claude Code」页签）；
 *  4. 接线：index.html 的元素 id 与脚本入列顺序、SW 预缓存含新模块、events-settings.js 绑定了
 *     页签 / 地址复制 / 本地接入复制、users.js 登出后重绘（明文不留在 DOM 里）；
 *  5. 真实浏览器：三种令牌状态 × 两种页签的呈现、复制函数复制的就是配置框里的文本；
 *  6. Round54：工具数徽标 16、下拉选项带权限、选中只读令牌时下拉下方出现提示（换回 / 登出即收起）——
 *     文案与判定在 mcp-safety.js，这里按 index.html 的顺序一并真实加载。 */

const assert = require('node:assert/strict');
const { fe, src, buildPage, withPage } = require('./_fixture.cjs');

function wiringChecks() {
  const index = require('./_fixture.cjs').settingsMarkup(), users = fe('users.js'), mod = fe('mcp-remote.js'), ev = fe('events-settings.js');
  const sw = fe('sw.js');
  // 脚本入列：紧跟 users.js（令牌状态在那里声明），早于 events-settings.js（事件绑定）
  const order = ['users.js', 'mcp-remote.js', 'events-settings.js'].map((n) => index.indexOf(`<script src="${n}"></script>`));
  assert.ok(order.every((i) => i > 0), 'index.html 必须入列加载 users.js / mcp-remote.js / events-settings.js');
  assert.ok(order[0] < order[1] && order[1] < order[2], `mcp-remote.js 必须在 users.js 之后、events-settings.js 之前：${order}`);
  assert.ok(sw.includes("'/mcp-remote.js'"), 'SW 预缓存清单必须含 mcp-remote.js（离线壳缺它 = 打开设置页脚本报错）');
  assert.ok(sw.includes('jianji-static-v100'), '资产改动必须升 SW 缓存版本（此钉随每次 SW bump 同步更新）');
  // 单一数据源：配置生成只在 mcp-remote.js
  const all = ['users.js', 'events-settings.js', 'events-modals.js', 'events.js'].map(fe).join('\n');
  for (const name of ['renderMcpTokens', 'renderMcpConfig', 'copyMcpConfig', 'mcpConfigText', 'mcpTokenState']) {
    assert.ok(!all.includes('function ' + name + '('), name + ' 只能在 mcp-remote.js 定义，别处不得再写一份');
    assert.ok(mod.includes('function ' + name + '('), 'mcp-remote.js 缺 ' + name);
  }
  assert.ok(!users.includes("'backend/mcp_server.py'"), '本地接入配置的生成已归 mcp-remote.js，users.js 不得留旧副本');
  assert.match(users, /tokensCache = \[\];\n\s*mcpPlaintext = null;\n\s*\/\/[^\n]*\n\s*if \(typeof renderMcpConfig === 'function'\) renderMcpConfig\(\);/,
    'users.js 登出清空令牌状态后必须重绘 MCP 区（配置框里的明文要一并抹掉）');
  // 接线：元素 id 与事件
  for (const id of ['mcpUrl', 'btnUrlCopy', 'mcpTokenSel', 'btnMcpToken', 'mcpTabs', 'mcpConfigBox', 'mcpActions', 'mcpHint',
    'mcpWarn', 'mcpToolCount', 'mcpLocal', 'mcpLocalBox', 'btnMcpLocalCopy', 'btnMcpCopy']) {
    assert.ok(index.includes(`id="${id}"`), 'index.html 的 MCP 工具区缺 #' + id);
  }
  assert.match(index, /class="mcp-tab on" data-c="json">通用配置<\/button>\s*<button class="mcp-tab" data-c="claude">Claude Code<\/button>/,
    '两个客户端页签：通用配置（默认选中）/ Claude Code');
  assert.match(ev, /\$\('#mcpTabs'\)\.addEventListener\('click'[\s\S]*?closest\('\.mcp-tab'\)[\s\S]*?classList\.toggle\('on', b === tab\)\);\n\s*renderMcpConfig\(\);/,
    '页签点击：切换高亮并按新页签重绘配置');
  assert.match(ev, /\$\('#mcpUrl'\)\.addEventListener\('click', copyAddr\);/, '地址本身可点复制');
  assert.match(ev, /\$\('#mcpUrl'\)\.addEventListener\('keydown'[\s\S]*?e\.key === 'Enter' \|\| e\.key === ' '/, '地址可键盘触发（Enter / 空格）');
  assert.match(ev, /\$\('#btnUrlCopy'\)\.addEventListener\('click', copyAddr\);/, '带文字的「复制」按钮');
  assert.match(ev, /\$\('#btnMcpLocalCopy'\)\.addEventListener\('click', copyMcpLocalConfig\);/, '本地接入配置的复制按钮');
  assert.match(ev, /\$\('#mcpTokenSel'\)\.addEventListener\('change', renderMcpConfig\);/, '换令牌即重绘');
  // 工具数：与后端清单一致
  const py = src('backend/mcp_tools.py');
  const tuple = py.match(/TOOL_NAMES = \(([\s\S]*?)\)/);
  assert.ok(tuple, 'backend/mcp_tools.py 必须有 TOOL_NAMES');
  const count = (tuple[1].match(/"[a-z_]+"/g) || []).length;
  const front = mod.match(/const MCP_TOOL_COUNT = (\d+);/);
  assert.ok(front, 'mcp-remote.js 必须声明 MCP_TOOL_COUNT');
  assert.equal(Number(front[1]), count, 'MCP_TOOL_COUNT 必须等于后端工具个数');
  // 与设计稿逐字一致：提醒文案与 Claude Code 页签的提示对 Round53 设计稿；
  // 通用配置页签的提示对 Round55 设计稿（原来那条让局域网用户去点「添加自定义连接器」，实际连不上）
  const design = src('tests/fixtures/design/round53-remote-mcp.html');
  const hintSrc = design.match(/var HINT = (\{[\s\S]*?\});/);
  assert.ok(hintSrc, '设计稿里的 HINT 文案块');
  const designHints = new Function('return ' + hintSrc[1])();
  const hint55 = src('tests/fixtures/design/round55-mcp-copy.html').match(/var HINT_AFTER = '([^']*)';/);
  assert.ok(hint55, 'Round55 设计稿里的 HINT_AFTER');
  const { MCP_HINTS, MCP_WARN } = pureApi();
  assert.deepEqual(MCP_HINTS, { json: hint55[1], claude: designHints.claude }, '「粘贴到哪」提示须与设计稿一致（通用配置页签按 Round55）');
  const designWarns = [...design.matchAll(/warn\.textContent = '([^']+)';/g)].map((m) => m[1]);
  assert.equal(designWarns.length, 2, '设计稿的两条提醒（没有令牌 / 历史令牌）');
  assert.deepEqual([MCP_WARN.none, MCP_WARN.old], designWarns, '提醒文案须与设计稿一致');
  for (const text of ['远程接入</b>只需一个地址加一个令牌', '令牌等同你的账号密码，只交给可信的客户端', '本地接入（在运行简记的那台电脑上，以本地程序方式连接）']) {
    assert.ok(design.includes(text) && index.includes(text), '界面文案须与设计稿一致：' + text.slice(0, 14));
  }
}

/* 纯函数：把真实的常量与三个函数截出来在 Node 里跑 */
function pureApi() {
  const code = fe('mcp-remote.js');
  const a = code.indexOf('const MCP_TOOL_COUNT');
  const b = code.indexOf('function renderMcpTokens');
  assert.ok(a > 0 && b > a, 'mcp-remote.js 的结构：常量与纯函数在前、DOM 函数在后');
  return new Function(code.slice(a, b) + '\nreturn { MCP_TOOL_COUNT, MCP_PLACEHOLDER, MCP_HINTS, MCP_WARN, mcpTokenState, mcpConfigText, mcpLocalConfigText };')();
}

function pureChecks() {
  const { MCP_TOOL_COUNT, MCP_PLACEHOLDER, mcpTokenState, mcpConfigText, mcpLocalConfigText } = pureApi();
  const url = 'https://nas.example.com/mcp';
  assert.equal(mcpTokenState([], null, ''), 'none');
  assert.equal(mcpTokenState([{ id: 'a' }], null, 'a'), 'old', '有令牌但明文不在手 = 历史令牌');
  assert.equal(mcpTokenState([{ id: 'a' }, { id: 'b' }], { id: 'b', token: 'jk8_real' }, 'a'), 'old', '选中的不是刚创建的那个 = 历史令牌');
  assert.equal(mcpTokenState([{ id: 'a' }, { id: 'b' }], { id: 'b', token: 'jk8_real' }, 'b'), 'fresh');
  const fresh = JSON.parse(mcpConfigText('json', url, 'jk8_real'));
  assert.deepEqual(fresh, { mcpServers: { jianji: { type: 'http', url, headers: { Authorization: 'Bearer jk8_real' } } } }, '通用配置：带 type:http 的 JSON，令牌在 Authorization 头');
  assert.equal(mcpConfigText('claude', url, 'jk8_real'), 'claude mcp add --transport http jianji https://nas.example.com/mcp --header "Authorization: Bearer jk8_real"');
  assert.equal(mcpConfigText('whatever', url, 'jk8_real'), mcpConfigText('json', url, 'jk8_real'), '未知页签回落到通用配置');
  const old = mcpConfigText('json', url, MCP_PLACEHOLDER);
  assert.ok(old.includes(MCP_PLACEHOLDER) && !old.includes('jk8_'), '历史令牌：配置里只有占位符，不得出现任何明文形态');
  const local = JSON.parse(mcpLocalConfigText('http://192.168.0.30:8008', 'jk8_real'));
  assert.deepEqual(local.mcpServers.jianji, {
    command: 'backend/.venv/Scripts/python.exe', args: ['backend/mcp_server.py'],
    env: { JIANJI_API: 'http://192.168.0.30:8008', JIANJI_TOKEN: 'jk8_real' },
  }, '本地接入：stdio 子进程配置，地址不带 /mcp');
  assert.equal(MCP_TOOL_COUNT, 18, '后端 TOOL_NAMES 现有 18 个工具（Round65：增 list_attachments / read_attachment）');
}

async function browserChecks() {
  const { MCP_HINTS } = pureApi();
  const html = buildPage({
    // Round54：下拉选项与只读提示的文案在 mcp-safety.js，这里按 index.html 的顺序一并真实加载
    load: ['mcp-safety.js', 'mcp-remote.js', 'events-status.js'],
    // tokensCache / mcpPlaintext 归 users.js 所有（模块级 let）：这里按真实声明方式补上；copyText 记录被复制的文本
    init: `let tokensCache = []; let mcpPlaintext = null; var __copied = null;
      async function copyText(t) { __copied = t; return true; }`,
    extra: '',
  });
  await withPage(html, 'mcp-remote', async (page) => {
    const state = () => page.evaluate(() => {
      const q = (s) => document.querySelector(s);
      return {
        box: q('#mcpConfigBox').textContent, boxHidden: q('#mcpConfigBox').hidden,
        actionsHidden: q('#mcpActions').hidden, localHidden: q('#mcpLocal').hidden,
        warn: q('#mcpWarn').textContent, warnHidden: q('#mcpWarn').hidden,
        hint: q('#mcpHint').textContent, copyTitle: q('#btnMcpCopy').title,
        url: q('#mcpUrl code').textContent, badge: q('#mcpToolCount').textContent,
        options: [...document.querySelectorAll('#mcpTokenSel option')].map((o) => o.value + '|' + o.textContent),
        selected: q('#mcpTokenSel').value, tab: q('#mcpTabs .mcp-tab.on').dataset.c,
        local: q('#mcpLocalBox').textContent, origin: location.origin,
        roHidden: q('#mcpRoTip').hidden,
      };
    });
    let s = await page.evaluate(() => { renderMcpTokens(); renderMcpConfig(); return true; }).then(state);
    assert.equal(s.boxHidden, true, '没有令牌：配置框隐藏');
    assert.equal(s.box, '', '没有令牌：配置框里不残留任何文本');
    assert.equal(s.actionsHidden, true, '没有令牌：复制按钮那行隐藏');
    assert.equal(s.localHidden, true, '没有令牌：本地接入折叠区隐藏');
    assert.equal(s.warnHidden, false, '没有令牌：给出引导');
    assert.match(s.warn, /还没有令牌/);
    assert.equal(s.options.join(), '|（还没有令牌，点「生成 MCP 令牌」创建）');
    assert.ok(s.url.endsWith('/mcp'), '服务器地址 = 页面地址 + /mcp：' + s.url);
    assert.equal(s.badge, '18 个');

    // 历史令牌：明文不在手（没有 scope 字段 = 升级前建的令牌，按可读写显示）
    await page.evaluate(() => {
      tokensCache = [{ id: 'a', name: '手机快捷指令', lastUsedAt: 1 }];
      renderMcpTokens();
    });
    s = await state();
    assert.equal(s.selected, 'a');
    assert.equal(s.options.join(), 'a|手机快捷指令（可读写 · 已使用）', '下拉选项带权限与使用情况');
    assert.equal(s.roHidden, true, '选中的不是只读令牌：不显示只读提示');
    assert.equal(s.selected, 'a');
    assert.equal(s.boxHidden, false);
    assert.match(s.box, /"type": "http"/);
    assert.match(s.box, /把该令牌的明文粘到这里/);
    assert.ok(!s.box.includes('jk8_'), '历史令牌不得出现明文形态');
    assert.equal(s.warnHidden, false, '历史令牌：提醒为什么是占位符');
    assert.match(s.warn, /历史令牌/);
    assert.match(s.copyTitle, /历史令牌明文不可回取/);
    assert.equal(s.hint, MCP_HINTS.json, '通用配置页签：显示 Round55 的提示（只在局域网的用户改指「Claude Code」页签）');
    assert.equal(s.localHidden, false);
    assert.equal(JSON.parse(s.local).mcpServers.jianji.env.JIANJI_API, s.origin, '本地接入配置里的地址不带 /mcp');

    // 刚创建的令牌：明文嵌进配置，下拉自动选中它
    await page.evaluate(() => {
      tokensCache = [{ id: 'a', name: '手机快捷指令', lastUsedAt: 1 }, { id: 'b', name: 'MCP' }];
      mcpPlaintext = { id: 'b', name: 'MCP', token: 'jk8_fresh_plain' };
      renderMcpTokens();
    });
    s = await state();
    assert.equal(s.selected, 'b', '新建令牌后自动选中它');
    assert.match(s.box, /Bearer jk8_fresh_plain/);
    assert.equal(s.warnHidden, true, '刚创建的令牌不需要提醒');
    assert.match(s.copyTitle, /含令牌明文/);
    await page.evaluate(() => copyMcpConfig());
    const copied = await page.evaluate(() => __copied);
    assert.equal(copied, s.box, '复制的就是配置框里的文本');
    assert.equal(await page.evaluate(() => document.querySelector('#toast').textContent), '客户端配置已复制');

    // 切到 Claude Code 页签：一条命令；再切回通用配置
    const claude = await page.evaluate(() => {
      document.querySelectorAll('#mcpTabs .mcp-tab').forEach((b) => b.classList.toggle('on', b.dataset.c === 'claude'));
      renderMcpConfig();
      return document.querySelector('#mcpConfigBox').textContent;
    });
    assert.match(claude, /^claude mcp add --transport http jianji \S+\/mcp --header "Authorization: Bearer jk8_fresh_plain"$/);
    assert.match((await state()).hint, /在终端执行/);
    await page.evaluate(() => copyMcpServerAddress());
    assert.equal(await page.evaluate(() => __copied), s.url, '复制服务器地址');
    await page.evaluate(() => copyMcpLocalConfig());
    assert.match(await page.evaluate(() => __copied), /"JIANJI_TOKEN": "jk8_fresh_plain"/);

    // Round54：换成只读令牌 → 下拉正下方出现提示；换回可读写令牌 → 提示收起
    await page.evaluate(() => {
      tokensCache = [{ id: 'a', name: '手机快捷指令', lastUsedAt: 1 }, { id: 'b', name: 'MCP' },
        { id: 'c', name: '只给 AI 看笔记', scope: 'readonly' }];
      mcpPlaintext = null;
      renderMcpTokens();
      document.querySelector('#mcpTokenSel').value = 'c'; renderMcpConfig();
    });
    s = await state();
    assert.equal(s.options.join(), 'a|手机快捷指令（可读写 · 已使用）,b|MCP（可读写 · 新）,c|只给 AI 看笔记（只读 · 新）');
    assert.equal(s.roHidden, false, '选中只读令牌：显示提示');
    assert.equal(await page.evaluate(() => document.querySelector('#mcpRoText').textContent),
      '这个令牌只能查询，AI 不会修改笔记。想让 AI 也能改笔记，请点「生成 MCP 令牌」新建一个可读写的。');
    await page.evaluate(() => { document.querySelector('#mcpTokenSel').value = 'a'; renderMcpConfig(); });
    assert.equal((await state()).roHidden, true, '换回可读写令牌：提示收起');

    // 登出：清空令牌状态后重绘，明文不得留在 DOM，只读提示一并收起
    await page.evaluate(() => {
      tokensCache = [{ id: 'c', scope: 'readonly' }];
      document.querySelector('#mcpTokenSel').value = 'c'; renderMcpConfig();
    });
    assert.equal((await state()).roHidden, false);
    const after = await page.evaluate(() => {
      tokensCache = []; mcpPlaintext = null; renderMcpConfig();
      return { text: document.querySelector('#userManageModal').textContent, roHidden: document.querySelector('#mcpRoTip').hidden };
    });
    assert.ok(!after.text.includes('jk8_fresh_plain'), '登出后 MCP 区不得残留令牌明文');
    assert.equal(after.roHidden, true, '登出后只读提示收起');
  });
}

(async () => {
  wiringChecks();
  pureChecks();
  await browserChecks();
  console.log('MCP_REMOTE_OK');
})().catch((e) => { console.error(e); process.exit(1); });
