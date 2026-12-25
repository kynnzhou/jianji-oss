'use strict';
/* Round54 守卫（纯 Node + 真实浏览器）：令牌权限（可读写 / 只读）与技能包在界面上的呈现。
 * 钉住的不变量：
 *  1. 文案单一数据源：mcp-safety.js 的 SAFETY_COPY、admin.js 的停用 / 启用提示、两个「只读」按钮与技能包两个
 *     按钮的悬停说明、MCP 区简介与令牌区说明，与设计稿 tests/fixtures/design/round54-mcp-write-safety.html 逐字一致；
 *     其中 skillHint 自 Round55 起以 tests/fixtures/design/round55-mcp-copy.html 为准（Claude Code 2.1.331 起连上即得）；
 *  2. 权限显示：没有 scope 字段按可读写算（升级前建的令牌不受影响）；标记 / 下拉选项 / 创建成功第一行
 *     只有 mcp-safety.js 一处定义；
 *  3. 接线：index.html 的元素 id 与脚本入列顺序、SW 预缓存含新模块、events-settings.js 的绑定；
 *  4. 全站下载只有 ui.js 的 downloadBlob 一处；
 *  5. 真实浏览器：创建只读 / 可读写令牌（请求体带 scope、绿框第一行、列表标记、下拉自动选中、只读提示的
 *     出现与收起）、登出后收起、技能包复制 / 下载取的是服务端那两个地址、失败时如实提示。
 * （点击绑定的通用守卫——带参数的处理函数不得直接绑——在 click-binding.test.cjs。） */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { fe, src, fnSource, buildPage, withPage } = require('./_fixture.cjs');

const FRONTEND = path.resolve(__dirname, '..', '..', 'frontend');
const squash = (s) => s.replace(/\s+/g, ' ');
const evalObject = (code, label) => {
  assert.ok(code, '设计稿 / 源码里找不到 ' + label);
  return new Function('return ' + code + ';')();
};

function wiringChecks() {
  const index = require('./_fixture.cjs').settingsMarkup(), users = fe('users.js') + fe('account-integrations.js'), mod = fe('mcp-safety.js'),
    remote = fe('mcp-remote.js'), ev = fe('events-settings.js'), sw = fe('sw.js');
  const design = src('tests/fixtures/design/round54-mcp-write-safety.html');

  // ---- 元素与脚本 ----
  for (const id of ['btnTokenAddRo', 'btnMcpTokenRo', 'mcpRoTip', 'mcpRoText', 'mcpFlow',
    'mcpSkillDesc', 'btnSkillCopy', 'btnSkillZip', 'mcpSkillHint']) {
    assert.equal(index.split(`id="${id}"`).length, 2, 'index.html 的开发者工具区必须恰好有一个 #' + id);
  }
  const order = ['account-integrations.js', 'users.js', 'mcp-remote.js', 'mcp-safety.js', 'events-settings.js']
    .map((n) => index.indexOf(`<script src="${n}"></script>`));
  assert.ok(order.every((i) => i > 0) && order.every((v, i) => i === 0 || v > order[i - 1]),
    `mcp-safety.js 必须在 users.js / mcp-remote.js 之后、events-settings.js 之前：${order}`);
  assert.ok(sw.includes("'/mcp-safety.js'"), 'SW 预缓存清单必须含 mcp-safety.js');
  assert.ok(sw.includes('jianji-static-v100'), '资产改动必须升 SW 缓存版本（此钉随每次 SW bump 同步更新）');
  assert.ok(fe('style.css').includes('.tok-scope') && fe('style.css').includes('.tok-scope.ro') &&
    fe('style.css').includes('.mcp-ro') && fe('style.css').includes('.mcp-skill-head'),
    'style.css 必须合入权限标记 / 只读提示 / 技能包子块的样式');
  assert.ok(mod.split(/\r?\n/).length <= 300, 'mcp-safety.js 超过 300 行，必须先拆（AGENTS 规则 6）');

  // ---- 事件绑定 ----
  for (const line of [
    "bindBusyClick('#btnTokenAdd', () => createToken());",
    "bindBusyClick('#btnTokenAddRo', () => createToken(null, 'readonly'));",
    "bindBusyClick('#btnMcpToken', () => createToken('MCP'));",
    "bindBusyClick('#btnMcpTokenRo', () => createToken('MCP', 'readonly'));",
    "bindBusyClick('#btnSkillCopy', copySkillText);",
    "bindBusyClick('#btnSkillZip', downloadSkillZip);",
    'initMcpSafetyText();',
  ]) {
    assert.ok(ev.includes(line), 'events-settings.js 的 initSettingsBindings 缺：' + line);
  }
  assert.ok(ev.indexOf('function initSettingsBindings()') < ev.indexOf('initMcpSafetyText();'),
    '静态说明文字的回填要在设置绑定里做一次');

  // ---- 权限显示只有一处定义 ----
  const others = ['account-integrations.js', 'users.js', 'mcp-remote.js', 'events-settings.js', 'admin.js', 'chat.js', 'insights.js'].map(fe).join('\n');
  for (const name of ['tokenIsReadonly', 'tokenScopeBadgeHtml', 'mcpTokenOptionText', 'createdTokenHeadline',
    'renderMcpReadOnlyTip', 'copySkillText', 'downloadSkillZip']) {
    assert.ok(!others.includes('function ' + name + '('), name + ' 只能在 mcp-safety.js 定义，别处不得再写一份');
    assert.ok(mod.includes('function ' + name + '('), 'mcp-safety.js 缺 ' + name);
  }
  assert.ok(users.includes('tokenScopeBadgeHtml(t)') && users.includes('createdTokenHeadline(readonly)'),
    'users.js 的令牌列表与创建成功框必须用 mcp-safety.js 的权限显示');
  assert.ok(remote.includes('mcpTokenOptionText(t)') && remote.includes('renderMcpReadOnlyTip();'),
    'mcp-remote.js 的下拉选项与只读提示必须用 mcp-safety.js 的');
  // 「这篇令牌是不是只读」只由 tokenIsReadonly 判定：别处不得再拿令牌记录的 scope 字段做比较
  // （users.js 的 createToken 比较的是自己收到的「要建哪种令牌」入参，不是令牌记录）
  for (const f of ['account-integrations.js', 'users.js', 'mcp-remote.js', 'events-settings.js', 'admin.js', 'chat.js', 'insights.js']) {
    assert.ok(!/\.scope\s*===?\s*['"]readonly['"]/.test(fe(f)), f + ' 不得自己比较令牌记录的 scope，用 mcp-safety.js 的 tokenIsReadonly');
  }
  // 前后端契约：界面发出去的权限值必须正好是后端认的那两个（写错一个字母 = 「只读」按钮建出可读写令牌，且没有任何报错）
  const tuple = src('backend/main.py').match(/PAT_SCOPES = \(([\s\S]*?)\)/);
  assert.ok(tuple, 'backend/main.py 必须有 PAT_SCOPES');
  const backendScopes = tuple[1].match(/"[a-z]+"/g).map((s) => s.replace(/"/g, ''));
  assert.deepEqual(backendScopes, ['full', 'readonly']);
  assert.ok(users.includes("scope: readonly ? 'readonly' : 'full'"), 'users.js 创建令牌时按入参发 full / readonly');
  assert.ok(users.includes("const readonly = scope === 'readonly';"), 'users.js 只在「要建只读令牌」时发 readonly');
  assert.ok(!index.includes('jk8_'), '界面静态文件里不得出现令牌明文形态');

  // ---- 守卫：全站下载只有一处 ----
  downloadGuard();
  // ---- 与设计稿逐字一致 ----
  designChecks(design);
}

/* 下载 = 临时 <a download>：全站只有 ui.js 的 downloadBlob 一处（导出笔记 / 全量导出 / 技能包都调它） */
function downloadGuard() {
  const files = fs.readdirSync(FRONTEND).filter((f) => f.endsWith('.js'));
  const hits = (needle) => files.filter((f) => fe(f).includes(needle));
  assert.deepEqual(hits('URL.createObjectURL('), ['ui.js'], 'createObjectURL 只能出现在 ui.js 的 downloadBlob 里');
  assert.deepEqual(hits('.download = '), ['ui.js'], '设置下载文件名只能在 ui.js 的 downloadBlob 里');
  const ui = fe('ui.js');
  assert.match(ui, /function downloadBlob\(blob, filename\) \{[\s\S]*?URL\.createObjectURL\(blob\)[\s\S]*?a\.download = filename;/,
    'ui.js 必须有 downloadBlob(blob, filename)');
  for (const f of ['users.js', 'mcp-safety.js']) {
    assert.ok(fe(f).includes('downloadBlob('), f + ' 的下载必须走 downloadBlob');
  }
}

function designChecks(design) {
  const index = require('./_fixture.cjs').settingsMarkup(), admin = fe('admin.js');
  const designCopy = evalObject((design.match(/var COPY = (\{[\s\S]*?\n  \});/) || [])[1], '设计稿的 COPY 文案块');
  const { SAFETY_COPY, mcpTokenOptionText } = pureApi();
  assert.deepEqual(Object.keys(designCopy).sort(), ['createdRo', 'flow', 'roTip', 'skillDesc', 'skillHint'],
    '设计稿 COPY 的五项文案');
  // skillHint 自 Round55 起以 tests/fixtures/design/round55-mcp-copy.html 为准（Claude Code 2.1.331 起连上即得，不必手动装）
  const skill55 = src('tests/fixtures/design/round55-mcp-copy.html').match(/var SKILL_AFTER = '([^']*)';/);
  assert.ok(skill55, 'Round55 设计稿里的 SKILL_AFTER');
  const expected = Object.assign({}, designCopy, { skillHint: skill55[1] });
  for (const k of Object.keys(designCopy)) {
    assert.equal(SAFETY_COPY[k], expected[k], '界面文案须与设计稿一致：SAFETY_COPY.' + k);
  }
  assert.deepEqual(Object.keys(SAFETY_COPY).sort(), [...Object.keys(designCopy), 'created'].sort(),
    'SAFETY_COPY 的六项文案：两份设计稿里的每一条都在用，别多也别少');
  // 创建可读写令牌的第一行（设计稿里是字面量）
  const plain = design.match(/: '令牌已创建（仅此一次显示，请立即复制）：'\) \+ FRESH/);
  assert.ok(plain, '设计稿里可读写令牌的创建成功文案');
  assert.equal(SAFETY_COPY.created, '令牌已创建（仅此一次显示，请立即复制）：');

  // 下拉选项的字样：与设计稿 paint() 里的拼法逐字等价（t.ro / t.used 对应 scope / lastUsedAt）
  const expr = design.match(/o\.textContent = t\.name \+ ([^;]+);/);
  assert.ok(expr, '设计稿里的下拉选项文案拼法');
  const designOption = new Function('t', 'return t.name + ' + expr[1] + ';');
  for (const [name, scope, used] of [['甲', undefined, 0], ['乙', 'full', 1], ['丙', 'readonly', 0], ['丁', 'readonly', 1]]) {
    assert.equal(mcpTokenOptionText({ name, scope, lastUsedAt: used }),
      designOption({ name, ro: scope === 'readonly', used: !!used }), '下拉选项文案须与设计稿一致');
  }

  // 管理台：停用 / 启用的提示与按钮悬停说明
  const dToast = evalObject((design.match(/var ADMIN_TOAST = (\{[\s\S]*?\});/) || [])[1], '设计稿的 ADMIN_TOAST');
  const dTitle = evalObject((design.match(/var ADMIN_TITLE = (\{[\s\S]*?\});/) || [])[1], '设计稿的 ADMIN_TITLE');
  assert.deepEqual(evalObject((admin.match(/const USER_STATUS_TOAST = (\{[\s\S]*?\});/) || [])[1], 'admin.js 的 USER_STATUS_TOAST'), dToast,
    '停用 / 启用后的提示须与设计稿一致');
  assert.deepEqual(evalObject((admin.match(/const USER_STATUS_TITLE = (\{[\s\S]*?\});/) || [])[1], 'admin.js 的 USER_STATUS_TITLE'), dTitle,
    '停用 / 启用按钮的悬停说明须与设计稿一致');
  const actions = src('web/admin/UserActions.vue');
  assert.match(admin, /statusTitle: USER_STATUS_TITLE/, '向组件传入同一份悬停说明');
  assert.match(actions, /data-a="enable" :title="bridge\.statusTitle\.enable"/, '「启用」按钮用悬停说明');
  assert.match(actions, /data-a="disable" :title="bridge\.statusTitle\.disable"/, '「停用」按钮用悬停说明');
  assert.match(admin, /toast\(USER_STATUS_TOAST\[act\]\)/, '操作后的提示用同一份文案');
  assert.ok(!admin.includes('已停用（其全部会话已下线）\''), 'admin.js 不得留旧版停用提示');

  // 四个带悬停说明的按钮：title 与设计稿一字不差
  for (const id of ['btnTokenAddRo', 'btnMcpTokenRo', 'btnSkillCopy', 'btnSkillZip']) {
    const re = new RegExp('id="' + id + '"[^>]*?title="([^"]*)"');
    const a = (index.match(re) || [])[1], b = (design.match(re) || [])[1];
    assert.ok(b, '设计稿里 #' + id + ' 的悬停说明');
    assert.equal(a, b, '#' + id + ' 的悬停说明须与设计稿一致');
  }
  // 界面上的固定文字
  for (const text of [
    '「只读」令牌只能查询和读取，所有会修改笔记的请求都会被拒绝。',
    '让 Claude、Cursor、Cherry Studio 等 AI 客户端直接检索、读写你的笔记（搜索、按笔记本浏览、只改一段、追加、回到上一版、按大纲分节精读）。',
    '使用说明技能包', '复制技能说明', '下载技能包', '新建只读令牌', '生成只读 MCP 令牌',
  ]) {
    assert.ok(squash(design).includes(squash(text)) && squash(index).includes(squash(text)), '界面文案须与设计稿一致：' + text.slice(0, 16));
  }
  assert.ok(index.includes('id="mcpToolCount">18 个<'), '工具数徽标的初始文字是 18 个');
  assert.ok(design.includes('>16 个<'), '设计稿里的工具数徽标');
}

/* 纯函数：把真实的常量与函数截出来在 Node 里跑 */
function pureApi() {
  const code = fe('mcp-safety.js');
  const a = code.indexOf('const SAFETY_COPY');
  const b = code.indexOf('function initMcpSafetyText');
  assert.ok(a > 0 && b > a, 'mcp-safety.js 的结构：文案与纯函数在前、DOM 函数在后');
  return new Function(code.slice(a, b) +
    '\nreturn { SAFETY_COPY, tokenIsReadonly, tokenScopeBadgeHtml, mcpTokenOptionText, createdTokenHeadline };')();
}

function pureChecks() {
  const { tokenIsReadonly, tokenScopeBadgeHtml, mcpTokenOptionText, createdTokenHeadline } = pureApi();
  assert.equal(tokenIsReadonly(undefined), false);
  assert.equal(tokenIsReadonly({}), false, '没有 scope 字段（升级前建的令牌）按可读写算');
  assert.equal(tokenIsReadonly({ scope: 'full' }), false);
  assert.equal(tokenIsReadonly({ scope: 'readonly' }), true);
  assert.equal(tokenScopeBadgeHtml({}), '<span class="tok-scope">可读写</span>');
  assert.equal(tokenScopeBadgeHtml({ scope: 'readonly' }), '<span class="tok-scope ro">只读</span>');
  assert.equal(mcpTokenOptionText({ name: '甲' }), '甲（可读写 · 新）');
  assert.equal(mcpTokenOptionText({ name: '乙', lastUsedAt: 1 }), '乙（可读写 · 已使用）');
  assert.equal(mcpTokenOptionText({ name: '丙', scope: 'readonly' }), '丙（只读 · 新）');
  assert.equal(createdTokenHeadline(false), '✓ 令牌已创建（仅此一次显示，请立即复制）：');
  assert.equal(createdTokenHeadline(true), '✓ 只读令牌已创建（只能查询和读取；仅此一次显示，请立即复制）：');
}

async function browserChecks() {
  // 令牌列表与创建流程是 users.js 里的两个真实函数，按原样截出来加载（users.js 其余部分与这里无关）
  const usersFns = fnSource('frontend/account-integrations.js', 'async function loadTokens() {', '/* MCP 工具区的呈现与复制');
  const { SAFETY_COPY } = pureApi();
  const html = buildPage({
    load: ['shared.js', 'ui.js', 'mcp-safety.js', 'mcp-remote.js', 'events-status.js'],
    // tokensCache / mcpPlaintext 归 users.js 所有（模块级 let）：按真实声明方式补上
    init: `let tokensCache = []; let mcpPlaintext = null;
      function relativeTime() { return '刚刚'; }
      var __items = [], __seq = 0, __prompts = [], __copied = null, __copyOk = true, __fetchOk = true;
      async function copyText(t) { __copied = t; return __copyOk; }
      window.__respond = function (rec) {
        if (rec.path !== '/api/tokens') return { ok: true };
        if (rec.method === 'GET') return { items: __items.slice() };
        __seq++;
        var item = { id: 'id' + __seq, name: rec.body.name || '未命名令牌', scope: rec.body.scope };
        __items.unshift(item);   // 服务端按创建时间倒序返回
        return { ok: true, id: item.id, name: item.name, scope: item.scope, token: 'jk8_plain_' + item.id };
      };`,
    extra: usersFns,
  });
  await withPage(html, 'mcp-safety', async (page) => {
    const snap = () => page.evaluate(() => ({
      box: document.querySelector('#newTokenBox').textContent,
      boxHidden: document.querySelector('#newTokenBox').hidden,
      rows: [...document.querySelectorAll('#tokenList .token-row')].map((r) =>
        r.querySelector('b').textContent + '|' + r.querySelector('.tok-scope').className + '|' + r.querySelector('.tok-scope').textContent),
      options: [...document.querySelectorAll('#mcpTokenSel option')].map((o) => o.value + '|' + o.textContent),
      selected: document.querySelector('#mcpTokenSel').value,
      roHidden: document.querySelector('#mcpRoTip').hidden,
    }));
    const lastToast = () => page.evaluate(() => document.querySelector('#toast').textContent);

    // 静态说明文字：由 mcp-safety.js 回填
    const texts = await page.evaluate(() => {
      initMcpSafetyText();
      const t = (id) => document.getElementById(id).textContent;
      return { flow: t('mcpFlow'), skillDesc: t('mcpSkillDesc'), skillHint: t('mcpSkillHint') };
    });
    assert.deepEqual(texts, { flow: SAFETY_COPY.flow, skillDesc: SAFETY_COPY.skillDesc, skillHint: SAFETY_COPY.skillHint });

    // 没有令牌：只读提示收起
    assert.equal((await snap()).roHidden, true);

    // 新建只读令牌：命名框说明这是只读令牌；请求体带 scope
    const first = await page.evaluate(async () => {
      uiPrompt = (o) => { __prompts.push(o); return Promise.resolve('只给 AI 看笔记'); };
      await createToken(null, 'readonly');
      return { prompt: __prompts[0], posts: __calls.filter((c) => c.method === 'POST').map((c) => c.body) };
    });
    assert.equal(first.prompt.title, '新建只读令牌');
    assert.match(first.prompt.message, /只能查询和读取，不能修改笔记/);
    assert.deepEqual(first.posts, [{ name: '只给 AI 看笔记', scope: 'readonly' }]);
    let s = await snap();
    assert.ok(s.box.startsWith('✓ 只读令牌已创建（只能查询和读取；仅此一次显示，请立即复制）：jk8_plain_id1'), s.box);
    assert.equal(s.boxHidden, false);
    assert.deepEqual(s.rows, ['只给 AI 看笔记|tok-scope ro|只读']);
    assert.deepEqual(s.options, ['id1|只给 AI 看笔记（只读 · 新）']);
    assert.equal(s.selected, 'id1', '新建后自动选中它');
    assert.equal(s.roHidden, false, '选中只读令牌：提示出现');
    assert.equal(await page.evaluate(() => document.querySelector('#mcpRoText').textContent), SAFETY_COPY.roTip);
    assert.equal(await lastToast(), '只读令牌已创建，请立即复制保存');

    // MCP 区的「生成 MCP 令牌」：固定名字、不弹框、请求体是 full；再放一个升级前建的老令牌（没有 scope 字段）
    const second = await page.evaluate(async () => {
      __items.push({ id: 'old', name: '老令牌', createdAt: 1, lastUsedAt: 1 });
      await createToken('MCP');
      return { prompts: __prompts.length, posts: __calls.filter((c) => c.method === 'POST').map((c) => c.body) };
    });
    assert.equal(second.prompts, 1, '固定名字的令牌不弹命名框');
    assert.deepEqual(second.posts[1], { name: 'MCP', scope: 'full' });
    s = await snap();
    assert.ok(s.box.startsWith('✓ 令牌已创建（仅此一次显示，请立即复制）：'), s.box);
    assert.deepEqual(s.rows, ['MCP|tok-scope|可读写', '只给 AI 看笔记|tok-scope ro|只读', '老令牌|tok-scope|可读写'],
      '列表按服务端顺序，每个令牌带权限标记，老令牌按可读写显示');
    assert.deepEqual(s.options, ['id2|MCP（可读写 · 新）', 'id1|只给 AI 看笔记（只读 · 新）', 'old|老令牌（可读写 · 已使用）']);
    assert.equal(s.selected, 'id2');
    assert.equal(s.roHidden, true, '选中的是可读写令牌：不显示只读提示');
    assert.equal(await lastToast(), '令牌已创建，请立即复制保存');

    // 命名框点取消：不发请求
    assert.equal(await page.evaluate(async () => {
      uiPrompt = () => Promise.resolve(null);
      const before = __calls.length;
      await createToken(null, 'readonly');
      return __calls.length - before;
    }), 0);

    // 下拉换成只读令牌 → 提示出现；换回 → 收起
    const pick = (id) => page.evaluate((id) => {
      document.querySelector('#mcpTokenSel').value = id; renderMcpConfig();
      return document.querySelector('#mcpRoTip').hidden;
    }, id);
    assert.equal(await pick('id1'), false);
    assert.equal(await pick('id2'), true);
    assert.equal(await pick('old'), true);

    // 技能包：复制 / 下载取的是服务端那两个地址；失败各有如实的提示
    const skill = await page.evaluate(async () => {
      const out = { fetched: [], toasts: [], downloads: [], copied: null };
      window.fetch = async (url) => {
        out.fetched.push(url);
        return { ok: window.__fetchOk, text: async () => 'SKILL TEXT', blob: async () => 'BLOB' };
      };
      const realToast = toast, realDownload = downloadBlob;
      toast = (m) => out.toasts.push(m);
      copyText = async (t) => { out.copied = t; return window.__copyOk; };
      downloadBlob = (blob, name) => out.downloads.push(name + '|' + blob);
      __fetchOk = true; __copyOk = true; await copySkillText();
      __copyOk = false; await copySkillText();
      await downloadSkillZip();
      __fetchOk = false; await copySkillText(); await downloadSkillZip();
      toast = realToast; downloadBlob = realDownload;
      return out;
    });
    assert.deepEqual(skill, {
      fetched: ['/skills/jianji/SKILL.md', '/skills/jianji/SKILL.md', '/skills/jianji.zip', '/skills/jianji/SKILL.md', '/skills/jianji.zip'],
      copied: 'SKILL TEXT',
      toasts: ['技能说明已复制', '复制失败，请下载技能包后打开 SKILL.md 复制', '技能包已开始下载',
        '技能说明读取失败，请稍后重试', '技能包下载失败，请稍后重试'],
      downloads: ['jianji.zip|BLOB'],
    }, '复制取 SKILL.md、下载取 zip；读不到 / 复制不了都如实提示');

    // 真实的 downloadBlob：文件名落在 <a download> 上，点完即从文档里移除
    const dl = await page.evaluate(() => {
      const out = { clicked: null, created: 0, left: 0 };
      URL.createObjectURL = () => { out.created++; return 'blob:fake'; };
      URL.revokeObjectURL = () => {};
      HTMLAnchorElement.prototype.click = function () { out.clicked = this.download + ' ' + this.href; };
      downloadBlob(new Blob(['x'], { type: 'application/zip' }), 'jianji.zip');
      out.left = document.querySelectorAll('a[download]').length;
      return out;
    });
    assert.deepEqual(dl, { clicked: 'jianji.zip blob:fake', created: 1, left: 0 });

    // 登出：令牌状态清空后重绘，只读提示收起、明文不留在 MCP 区
    await page.evaluate(() => { document.querySelector('#mcpTokenSel').value = 'id1'; renderMcpConfig(); });
    assert.equal((await snap()).roHidden, false);
    const after = await page.evaluate(() => {
      tokensCache = []; mcpPlaintext = null; renderMcpConfig();
      return { roHidden: document.querySelector('#mcpRoTip').hidden, text: document.querySelector('#mcpConfigBox').textContent };
    });
    assert.deepEqual(after, { roHidden: true, text: '' });
  });
}

(async () => {
  wiringChecks();
  pureChecks();
  await browserChecks();
  console.log('MCP_SAFETY_OK');
})().catch((e) => { console.error(e); process.exit(1); });
