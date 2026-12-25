'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const { spawn, execFileSync } = require('node:child_process');
const { chromium, expect } = require('@playwright/test');

const ROOT = path.resolve(__dirname, '..', '..');
const BACKEND = path.join(ROOT, 'backend');
// 解释器可注入：CI（GitHub Actions）指 PATH 上的 python；缺省保持本机 backend\.venv
const PYTHON = process.env.PYTHON || path.join(BACKEND, '.venv', 'Scripts', 'python.exe');

function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const port = server.address().port;
      server.close(error => error ? reject(error) : resolve(port));
    });
  });
}

async function waitForHealth(baseUrl, server, logs) {
  const deadline = Date.now() + 30000;
  while (Date.now() < deadline) {
    if (server.exitCode !== null) throw new Error('隔离服务提前退出：\n' + logs.join(''));
    try {
      const response = await fetch(baseUrl + '/api/health');
      if (response.ok) return response.json();
    } catch (_) { /* 服务仍在启动 */ }
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  throw new Error('隔离服务 30 秒内未就绪：\n' + logs.join(''));
}

function cleanupDb(dbPath) {
  for (const suffix of ['', '-wal', '-shm', '-journal']) {
    try { fs.rmSync(dbPath + suffix, { force: true }); } catch (_) { /* 尽力清理测试文件 */ }
  }
}

async function main() {
  assert.ok(fs.existsSync(PYTHON), '缺少 backend/.venv/Scripts/python.exe');
  const port = await freePort();
  const baseUrl = `http://127.0.0.1:${port}`;
  const dbPath = path.join(os.tmpdir(), `jianji-e2e-${process.pid}-${Date.now()}.db`);
  // 数据目录也要隔离：NOTES_APP_DB 只管库，而 DATA_DIR 决定启动冷备、附件落盘与
  // webhook/server 日志的位置。不传它，跑一次 e2e 就会往真实 backend/data/ 写文件
  // （与 backend/tests/test_api.py 引导段同源，2026-09-29 审计）。
  const dataDir = path.join(os.tmpdir(), `jianji-e2e-data-${process.pid}-${Date.now()}`);
  // 配置文件也隔离（Round51）：不设的话读的是真实 backend/config.yaml——本机跑一次 e2e 就把真实 AI 配置
  // （含 Key）装进测试实例；而 Round51 段会点「保存设置」，管理员保存会把 ai: 块写回配置文件。
  // 指到数据目录里，随 finally 一起清掉；CI 上本来就没有 config.yaml，这样本机与 CI 跑的是同一种初始状态。
  const configPath = path.join(dataDir, 'config.yaml');
  const logs = [];
  const server = spawn(PYTHON, ['-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', String(port)], {
    cwd: BACKEND,
    env: { ...process.env, NOTES_APP_DB: dbPath, JIANJI_DATA_DIR: dataDir, JIANJI_CONFIG_PATH: configPath, PYTHONUTF8: '1' },
    windowsHide: true,
  });
  server.stdout.on('data', chunk => logs.push(chunk.toString()));
  server.stderr.on('data', chunk => logs.push(chunk.toString()));

  let browser;
  try {
    const health = await waitForHealth(baseUrl, server, logs);
    assert.equal(health.appVersion, fs.readFileSync(path.join(ROOT, 'VERSION'), 'utf8').trim());

    browser = await chromium.launch({ channel: 'msedge', headless: true });
    // 用显式 context（而非 browser.newPage 的隐式 context）：既要能再开第二个标签页，
    // 又保证两个标签页共享 localStorage、各自独立 sessionStorage——正是草稿隔离要验证的形态。
    const mainContext = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const page = await mainContext.newPage();
    const pageErrors = [];
    page.on('pageerror', error => pageErrors.push(error.message));

    await page.goto(baseUrl, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('#authScreen')).toBeVisible();
    await page.locator('#btnShowRegister').click();
    await page.locator('#regName').fill('端到端管理员');
    await page.locator('#regPass').fill('e2e-pass-2026');
    await page.locator('#regPass2').fill('e2e-pass-2026');
    await page.locator('#btnAuthRegister').click();
    await expect(page.locator('#authScreen')).toBeHidden({ timeout: 20000 });
    await expect(page.locator('#currentUserName')).toHaveText('端到端管理员');
    const footerLayout = await page.evaluate(() => {
      const row = document.querySelector('.user-row-tools').getBoundingClientRect();
      const ids = ['btnTheme', 'btnHelp', 'btnUserManage', 'btnLogout'];
      const boxes = ids.map(id => document.getElementById(id).getBoundingClientRect());
      const name = document.getElementById('currentUserName');
      return {
        inside: boxes.every(box => box.left >= row.left && box.right <= row.right),
        ordered: boxes.every((box, index) => index === 0 || box.left >= boxes[index - 1].right),
        nameVisible: name.clientWidth >= 24,
      };
    });
    assert.deepEqual(footerLayout, { inside: true, ordered: true, nameVisible: true },
      '侧栏底部四个账号入口与用户名应完整显示且不重叠');

    // Round44 修订（2026-10-17）：AI 入口恒显示——未配置不再隐藏顶栏对话钮（空态卡
    // 引导配置）。此处断言钮可见，且可见入口保持左右顺序。注册后面板入场动画会让
    // 瞬时盒模型失真，用 poll 等布局稳定后再断言。
    await expect.poll(async () => page.evaluate(() => {
      const ids = ['btnToggleNotes', 'btnToggleChat', 'btnCommandPalette'];
      const boxes = {};
      const visible = [];
      for (const id of ids) {
        const b = document.getElementById(id).getBoundingClientRect();
        boxes[id] = [Math.round(b.left), Math.round(b.right), Math.round(b.top)];
        if (b.width > 0 || b.height > 0) visible.push(b);
      }
      return {
        chatVisible: document.getElementById('btnToggleChat').offsetParent !== null,
        ordered: visible.every((box, index) => index === 0 || box.left >= visible[index - 1].right),
        boxes,
      };
    }), { timeout: 15000, message: '顶栏入口：AI 钮应恒显示（未配置也可见），可见入口保持左右顺序' }).toMatchObject({ chatVisible: true, ordered: true });

    await page.setViewportSize({ width: 900, height: 800 });
    await expect.poll(async () => page.evaluate(() => {
      const row = document.querySelector('.user-row-tools').getBoundingClientRect();
      const name = document.getElementById('currentUserName');
      const buttons = ['btnTheme', 'btnHelp', 'btnUserManage', 'btnLogout']
        .map(id => document.getElementById(id).getBoundingClientRect());
      return name.clientWidth >= 24 && buttons.every(box => box.left >= row.left && box.right <= row.right);
    }), { timeout: 5000, message: '900px 宽度下姓名与四个账号入口仍应留在侧栏内' }).toBe(true);
    await page.setViewportSize({ width: 1280, height: 800 });

    await page.locator('#btnCommandPalette').click();
    await expect(page.locator('#cmdkModal')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.locator('#cmdkModal')).toBeHidden();
    await page.locator('#btnHelp').click();
    await expect(page.locator('#helpModal')).toBeVisible();
    await page.locator('#btnHelpClose').click();
    await expect(page.locator('#helpModal')).toBeHidden();

    await page.locator('#btnLogout').click();
    await expect(page.locator('.ui-dlg-msg')).toContainText('退出前会先保存改动');
    await page.locator('.ui-dlg').getByRole('button', { name: '取消', exact: true }).click();
    await expect(page.locator('#authScreen')).toBeHidden();

    const capture = page.locator('#qcText');
    await capture.fill('端到端速记内容 #回归');
    await page.locator('#qcSend').click();
    await expect(page.locator('#qcResult')).toBeVisible();
    await expect(page.locator('#qcResultText')).toContainText('已记下到');
    await expect(capture).toHaveValue('');
    assert.equal(await page.evaluate(() => document.activeElement && document.activeElement.id), 'qcText');

    await page.locator('#qcContinue').click();
    // Round35 B1：编辑器换 CM6 内核（contenteditable），断言/写入走 JJEd 门面（双后端通用）
    await expect.poll(() => page.evaluate(() => (window.JJEd ? JJEd.getText() : '')), { timeout: 15000 })
      .toContain('端到端速记内容');
    await page.evaluate(() => JJEd.setText('端到端速记内容\n第二行已编辑 #回归\n再次出现第二行已编辑\n\n| 列A | 列B |\n| --- | --- |\n| 甲 | 乙 |'));
    await expect(page.locator('#connTitle')).toHaveText('全部改动已同步', { timeout: 15000 });

    const regressionTag = page.locator('#tagList .tag-item').filter({ hasText: '#回归' });
    await expect(regressionTag).toBeVisible();
    await regressionTag.click({ button: 'right' });
    await expect(page.locator('.ctx-menu')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.locator('.ctx-menu')).toHaveCount(0);
    await regressionTag.click({ button: 'right' });
    await page.locator('.ctx-it').filter({ hasText: '删除标签' }).click();
    await expect(page.locator('.ui-dlg-msg')).toContainText('该标签用于 1 篇笔记');
    await page.locator('.ui-dlg').getByRole('button', { name: '删除标签', exact: true }).click();
    await expect(page.locator('#tagList .tag-item').filter({ hasText: '#回归' })).toHaveCount(0);
    await expect.poll(() => page.evaluate(() => (window.JJEd ? JJEd.getText() : '')), { timeout: 15000 })
      .not.toContain('#回归');
    await expect(page.locator('#connTitle')).toHaveText('全部改动已同步', { timeout: 15000 });

    await page.locator('#searchInput').fill('第二行已编辑');
    const searchHit = page.locator('.note-item').filter({ hasText: '端到端速记内容' });
    await expect(searchHit).toBeVisible({ timeout: 10000 });
    await searchHit.click();
    await page.locator('#modeSwitch [data-mode="preview"]').click();
    await expect(page.locator('#pvJump')).toBeVisible();
    await expect(page.locator('#pvJump .pv-jump-count')).toHaveText('1/2', { timeout: 10000 });
    // 预览切换后有 150ms 补渲染窗口：点击恰好落在重绘瞬间会派发给失联节点而被吞掉
    // （CI 慢机偶发，1.0.30 run#28 实证）——等窗口过去再点，断言也给足 CI 余量。
    await page.waitForTimeout(700);
    await page.locator('[data-pv-jump="next"]').click();
    await expect(page.locator('#pvJump .pv-jump-count')).toHaveText('2/2', { timeout: 10000 });
    await page.locator('[data-pv-jump="prev"]').click();
    await expect(page.locator('#pvJump .pv-jump-count')).toHaveText('1/2', { timeout: 10000 });
    await page.locator('[data-pv-jump="close"]').click();
    await expect(page.locator('#pvJump')).toBeHidden();

    const notes = await page.request.get(baseUrl + '/api/notes').then(r => r.json());
    const sharedNote = notes.notes.find(note => note.content.includes('第二行已编辑'));
    assert.ok(sharedNote, '已保存的笔记应可分享');
    const shareResult = await page.request.post(baseUrl + '/api/notes/' + sharedNote.id + '/share',
      { headers: { 'X-Jianji-CSRF': '1' } }).then(r => r.json());
    assert.ok(shareResult.token, '分享端点应返回令牌');
    const visitor = await browser.newContext();
    const sharePage = await visitor.newPage();
    const shareRequests = [];
    sharePage.on('request', request => { if (request.url().includes('/public/notes/')) shareRequests.push(request.url()); });
    await sharePage.goto(baseUrl + '/share.html?t=' + encodeURIComponent(shareResult.token));
    await expect(sharePage.locator('#card')).toContainText('第二行已编辑');
    // R7 审计 D3-002：分享页与主应用同一渲染单源（shared.js）。修复前 share.js 镜像
    // 缺表格分支，markdown 表格在分享页退化为竖线段落——本断言在修复前必红。
    await expect(sharePage.locator('#card .md-table')).toBeVisible();
    await expect(sharePage.locator('#card .md-table td')).toHaveText(['甲', '乙']);
    assert.deepEqual(shareRequests, [baseUrl + '/api/public/notes/' + shareResult.token]);
    assert.equal(await sharePage.locator('meta[name="robots"]').getAttribute('content'), 'noindex,nofollow,noarchive');

    // 2026-12-22 飞牛商店审核整改：附件下载要登录且归本人。分享页里的图片经「分享专用地址」取，
    // 匿名访客照常能看到；私有附件地址本身对访客仍然要登录。
    const pngUpload = await page.request.post(baseUrl + '/api/attachments/e2e.png', {
      data: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==', 'base64'),
      headers: { 'X-Jianji-CSRF': '1', 'Content-Type': 'image/png' },
    });
    assert.equal(pngUpload.status(), 200, '登录用户上传图片应成功');
    const attachUrl = (await pngUpload.json()).url;
    assert.equal((await visitor.request.get(baseUrl + attachUrl)).status(), 401, '私有附件地址对未登录访客应 401');
    // 用一篇独立的新笔记验证分享页图片与带密码分享——不改上面那篇（它后面还要被删除；在应用背后
    // 改一篇笔记的内容，应用会按「删除前已被别处改动」的保护取消那次删除）。
    const imageNote = { id: 'e2e-share-image', notebookId: sharedNote.notebookId, title: '端到端分享图文',
      content: '图文笔记\n\n![端到端图](' + attachUrl + ')', tags: [], createdAt: Date.now(), updatedAt: Date.now() };
    const createdNote = await page.request.post(baseUrl + '/api/notes/sync', {
      headers: { 'X-Jianji-CSRF': '1' }, data: { upsertNotes: [imageNote] } });
    assert.equal(createdNote.status(), 200, '新建带图笔记应成功');
    const imageShare = await page.request.post(baseUrl + '/api/notes/' + imageNote.id + '/share',
      { headers: { 'X-Jianji-CSRF': '1' } }).then(r => r.json());
    assert.ok(imageShare.token, '带图笔记的分享应成功');
    const imagePage = await visitor.newPage();
    await imagePage.goto(baseUrl + '/share.html?t=' + encodeURIComponent(imageShare.token));
    const sharedImage = imagePage.locator('#card img');
    await expect(sharedImage).toBeVisible();
    assert.ok((await sharedImage.getAttribute('src')).startsWith('/api/public/notes/' + imageShare.token + '/attachments/'),
      '分享页图片应走分享专用地址：' + await sharedImage.getAttribute('src'));
    assert.ok(await sharedImage.evaluate(img => img.complete && img.naturalWidth > 0), '匿名访客应能看到分享页里的图片');

    // 带密码的分享：密码框 → 输错有提示且不丢密码框 → 输对才见正文与图片。
    // 2026-09-30 起密码框被「分享内容加载失败」覆盖（share.js 的 401 分支被当成业务失败），这两条在修复前必红。
    const passShare = await page.request.post(baseUrl + '/api/notes/' + imageNote.id + '/share',
      { headers: { 'X-Jianji-CSRF': '1' }, data: { password: 'e2e-secret' } });
    assert.equal(passShare.status(), 200, '给分享设密码应成功');
    await imagePage.reload();
    await expect(imagePage.locator('#passInput')).toBeVisible({ timeout: 10000 });
    await expect(imagePage.locator('#card')).not.toContainText('加载失败');
    await imagePage.locator('#passInput').fill('wrong-pass');
    await imagePage.locator('#passInput').press('Enter');
    await expect(imagePage.locator('#card')).toContainText('访问密码错误');
    await expect(imagePage.locator('#passInput')).toBeVisible({ timeout: 10000 });
    assert.equal(await imagePage.locator('#card img').count(), 0, '密码不对时不应出现任何图片');
    await imagePage.locator('#passInput').fill('e2e-secret');
    await imagePage.locator('#passInput').press('Enter');
    await expect(imagePage.locator('#card')).toContainText('图文笔记');
    const lockedImage = imagePage.locator('#card img');
    await expect(lockedImage).toBeVisible();
    assert.match(await lockedImage.getAttribute('src'), /[?&]p=\d+\.[0-9a-f]{64}$/, '带密码分享的图片地址应带短效签名');
    assert.ok(await lockedImage.evaluate(img => img.complete && img.naturalWidth > 0), '密码正确后分享页图片应能加载');

    await page.request.delete(baseUrl + '/api/notes/' + sharedNote.id + '/share',
      { headers: { 'X-Jianji-CSRF': '1' } });
    await sharePage.reload();
    await expect(sharePage.locator('#card')).toContainText('分享不存在或已被撤销');
    await visitor.close();

    await page.locator('#searchInput').fill('');
    // 上面「端到端分享图文」是在应用背后用接口建的。应用收到服务器通知后，会把刷新排到 20 秒节流窗口的
    // 末尾再做，刷完弹普通提示「已同步其他设备的更新」——而普通提示会把带「撤销」按钮的提示整个顶掉。
    // 先等列表里出现这篇笔记（= 那次刷新已经做完），下面「删除→撤销」才不会被它撞上（实测约一半概率）。
    await expect(page.locator('.note-item').filter({ hasText: '端到端分享图文' })).toBeVisible({ timeout: 45000 });
    const deletableRow = page.locator('.note-item').filter({ hasText: '端到端速记内容' });
    await deletableRow.click({ button: 'right' });
    await page.locator('.ctx-it').filter({ hasText: /^删除$/ }).click();
    await expect(page.locator('.ui-dlg-msg')).toContainText('将移入回收站');
    await page.locator('.ui-dlg').getByRole('button', { name: '删除', exact: true }).click();
    await expect(page.locator('#toast')).toContainText('已移入回收站');
    await page.locator('#toast .toast-act').click();
    await expect(page.locator('.note-item').filter({ hasText: '端到端速记内容' })).toBeVisible({ timeout: 10000 });

    await page.locator('#btnUserManage').click();
    await expect(page.locator('#userManageModal')).toBeVisible();
    await expect(page.locator('#acSecurity')).toBeVisible();
    const settingsLayout = await page.evaluate(() => {
      const panel = document.getElementById('userManageBox').getBoundingClientRect();
      const nav = document.querySelector('.settings-nav').getBoundingClientRect();
      return {
        wide: panel.width >= 900,
        tall: panel.height >= 600,
        navBesideContent: nav.right < document.querySelector('.settings-content').getBoundingClientRect().right,
      };
    });
    assert.deepEqual(settingsLayout, { wide: true, tall: true, navBesideContent: true },
      '桌面设置中心应使用统一的大页面布局和左侧导航');
    await page.locator('.ac-tab[data-ac="ai"]').click();
    await expect(page.locator('#acAi')).toBeVisible();
    // 9 张卡：个人使用偏好 + 个人 AI 服务（Round45）+ 管理员六卡 + AI 定时任务（Round62）
    // （对话 / 个人 AI 服务限制（Round50，紧跟对话服务）/ 语音 / OCR / 语义 / 周报 / AI 定时任务）
    await expect(page.locator('#acAi .settings-card')).toHaveCount(9);
    await expect(page.locator('#acAi .settings-card h4')).toHaveText([
      'AI 定时任务', '个人使用偏好', '个人 AI 服务', '对话服务', '个人 AI 服务限制',
      '语音速记', '图片 OCR', '语义检索', '自动周报']);
    // Round50：管理员看到「允许填服务器本机地址」开关，隔离实例默认关，说明如实写着「已关闭（默认）」
    await expect(page.locator('#acAi label.switch:has(#aiPersonalAllowPrivate)')).toBeVisible();
    await expect(page.locator('#aiPersonalAllowPrivate')).not.toBeChecked();
    await expect(page.locator('#aiPersonalAllowMeta')).toHaveText(/^已关闭（默认）/);
    await expect(page.locator('#aiPersonalMode')).toBeVisible();
    await expect(page.locator('#btnSaveSettings')).toBeVisible();
    const saveActionInside = await page.evaluate(() => {
      const button = document.getElementById('btnSaveSettings').getBoundingClientRect();
      const panel = document.getElementById('userManageBox').getBoundingClientRect();
      return button.top >= panel.top && button.bottom <= panel.bottom;
    });
    assert.equal(saveActionInside, true, 'AI 设置保存按钮应完整位于设置中心可视区域内');
    await expect(page.locator('#acSecurity')).toBeHidden();
    await page.locator('.ac-tab[data-ac="dev"]').click();
    await page.locator('#webhookUrl').fill('https://example.com/jianji-e2e');
    await page.locator('#btnWebhookSave').click();
    await expect(page.locator('#webhookSecretBox')).toBeVisible();
    await expect(page.locator('#webhookSecretValue')).not.toHaveText('');
    await page.locator('#btnWebhookSave').click();
    await expect(page.locator('#webhookSecretBox')).toBeHidden();
    await expect(page.locator('#webhookSecretStatus')).toContainText('签名密钥已配置');

    /* ============ Round54：令牌权限与技能包（开发者工具区，真实按钮 + 真实服务端） ============ */
    // 「新建令牌」曾经直接绑了带参数的 createToken：点击事件对象被当成令牌名，命名框根本不弹
    // （2026-10 起）。修后必须弹框，并按输入的名称建出可读写令牌。
    await expect(page.locator('#mcpToolCount')).toHaveText('18 个');
    await expect(page.locator('#tokenList')).toContainText('还没有令牌');
    await page.locator('#btnTokenAdd').click();
    await expect(page.locator('.ui-dlg h3')).toHaveText('新建开放 API 令牌');
    await page.locator('.ui-dlg input').fill('端到端令牌');
    await page.locator('.ui-dlg').getByRole('button', { name: '创建', exact: true }).click();
    await expect(page.locator('#newTokenBox')).toHaveText(/^✓ 令牌已创建（仅此一次显示，请立即复制）：\s*jk8_\S+$/);
    await expect(page.locator('#tokenList .token-row')).toHaveCount(1);
    await expect(page.locator('#tokenList .tok-scope')).toHaveText(['可读写']);

    // 「新建只读令牌」：命名框说明这是只读令牌；建出来的令牌在服务端真的是只读
    await page.locator('#btnTokenAddRo').click();
    await expect(page.locator('.ui-dlg h3')).toHaveText('新建只读令牌');
    await expect(page.locator('.ui-dlg-msg')).toContainText('只能查询和读取，不能修改笔记');
    await page.locator('.ui-dlg input').fill('只给 AI 看笔记');
    await page.locator('.ui-dlg').getByRole('button', { name: '创建', exact: true }).click();
    await expect(page.locator('#newTokenBox')).toHaveText(/^✓ 只读令牌已创建（只能查询和读取；仅此一次显示，请立即复制）：\s*jk8_\S+$/);
    // 验令牌只带请求头、不带会话 cookie（page.request 会自动带 cookie，验不出令牌本身的权限）
    const readonlyPlaintext = (await page.locator('#newTokenBox').textContent()).match(/jk8_\S+/)[0];
    const asReadOnly = (method, apiPath, data) => fetch(baseUrl + apiPath, {
      method,
      headers: { 'X-Access-Token': readonlyPlaintext, 'Content-Type': 'application/json' },
      body: data ? JSON.stringify(data) : undefined,
    });
    assert.equal((await asReadOnly('POST', '/api/open/v1/notes', { title: '不该建出来', content: 'x' })).status, 403,
      '只读令牌建笔记必须被服务端拒绝');
    assert.equal((await asReadOnly('GET', '/api/open/v1/notes')).status, 200, '只读令牌读笔记照常');
    const tokenItems = (await (await page.request.get(`${baseUrl}/api/tokens`)).json()).items;
    const readOnly = tokenItems.find(t => t.name === '只给 AI 看笔记');
    const readWrite = tokenItems.find(t => t.name === '端到端令牌');
    assert.ok(readOnly && readOnly.scope === 'readonly', '「新建只读令牌」必须真的建出只读令牌');
    assert.ok(readWrite && readWrite.scope === 'full', '「新建令牌」建的是可读写令牌');
    await expect(page.locator('#tokenList .token-row')).toHaveCount(2);
    await expect(page.locator('#tokenList .token-row').filter({ hasText: '只给 AI 看笔记' }).locator('.tok-scope')).toHaveText('只读');
    await expect(page.locator('#tokenList .token-row').filter({ hasText: '端到端令牌' }).locator('.tok-scope')).toHaveText('可读写');

    // MCP 区：新建后自动选中只读令牌 → 下拉下方出现提示；换成可读写令牌 → 收起；下拉选项带权限
    await expect(page.locator('#mcpTokenSel')).toHaveValue(readOnly.id);
    await expect(page.locator('#mcpTokenSel option:checked')).toHaveText('只给 AI 看笔记（只读 · 新）');
    await expect(page.locator('#mcpRoTip')).toBeVisible();
    await expect(page.locator('#mcpRoText')).toHaveText('这个令牌只能查询，AI 不会修改笔记。想让 AI 也能改笔记，请点「生成 MCP 令牌」新建一个可读写的。');
    await page.locator('#mcpTokenSel').selectOption(readWrite.id);
    await expect(page.locator('#mcpRoTip')).toBeHidden();
    await page.locator('#btnMcpTokenRo').click();
    await expect(page.locator('#mcpTokenSel option:checked')).toHaveText('MCP（只读 · 新）');
    await expect(page.locator('#mcpRoTip')).toBeVisible();

    // 数据去向说明与技能包子块：文字与设计稿一致
    await expect(page.locator('#mcpFlow')).toHaveText('连接后，AI 客户端会把检索到的笔记内容发给它背后的模型服务商；不想让 AI 看到的笔记，可设为「不参与 AI」。');
    await expect(page.locator('#mcpSkillDesc')).toHaveText('一份给 AI 客户端看的说明：在简记里怎么找、怎么读、怎么改、改错了怎么撤。');
    await expect(page.locator('#btnSkillCopy')).toHaveAttribute('title', '把技能说明全文复制到剪贴板，可直接粘贴给 AI 客户端');
    await expect(page.locator('#btnSkillZip')).toHaveAttribute('title', '下载 jianji.zip（里面是 jianji/SKILL.md）');
    // 复制技能说明：无头浏览器里剪贴板不可靠，只把写入剪贴板那一步换成记录——验的是接线：
    // 取的是服务端那份文件、全文原样进剪贴板、有提示
    await page.evaluate(() => {
      window.__realCopyText = copyText;
      window.__copied = null;
      copyText = async (text) => { window.__copied = text; return true; };
    });
    await page.locator('#btnSkillCopy').click();
    await expect(page.locator('#toast')).toContainText('技能说明已复制');
    const skillCopied = await page.evaluate(() => { copyText = window.__realCopyText; return window.__copied; });
    // 服务端读文件时换行归一成 LF；磁盘上的文件在 Windows 全新检出里是 CRLF——比对前两边都归一
    const toLf = (s) => s.replace(/\r\n/g, '\n');
    const skillFile = toLf(fs.readFileSync(path.join(ROOT, 'frontend', 'skills', 'jianji', 'SKILL.md'), 'utf8'));
    assert.equal(toLf(skillCopied), skillFile, '复制的是服务端提供的 SKILL.md 全文');
    // 下载技能包：真实下载事件，zip 里就是那一个文件
    const [skillDownload] = await Promise.all([page.waitForEvent('download'), page.locator('#btnSkillZip').click()]);
    assert.equal(skillDownload.suggestedFilename(), 'jianji.zip');
    const zipOk = execFileSync(PYTHON, ['-c',
      'import sys, zipfile; norm = lambda s: s.replace(b"\\r\\n", b"\\n"); z = zipfile.ZipFile(sys.argv[1]); '
      + 'print(z.namelist() == ["jianji/SKILL.md"] and norm(z.read("jianji/SKILL.md")) == norm(open(sys.argv[2], "rb").read()))',
      await skillDownload.path(), path.join(ROOT, 'frontend', 'skills', 'jianji', 'SKILL.md')],
      { encoding: 'utf8', windowsHide: true }).trim();
    assert.equal(zipOk, 'True', '下载到的 jianji.zip 里应是 jianji/SKILL.md，内容与仓库一致');
    // R7 二期：设置中心第五个 Tab「关于与更新」——只断言渲染，不点检查按钮（避免 e2e 外呼更新源）
    await page.locator('.ac-tab[data-ac="about"]').click();
    await expect(page.locator('#acAbout')).toBeVisible();
    await expect(page.locator('#updCurVer')).toBeVisible();
    await expect(page.locator('#btnUpdCheck')).toBeVisible();
    // round26 去重：底部静态「各端升级方式」整块已并入可更新态直连行尾，静态三行不再存在
    await expect(page.locator('#acAbout .upd-step')).toHaveCount(0);
    await expect(page.locator('#acAbout')).toContainText('更新来源与校验机制');
    await page.locator('#btnUserClose').click();

    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('#mobileNav [data-pane="notebooks"]').click();
    await page.locator('#btnUserManage').click();
    const mobileSettingsLayout = await page.evaluate(() => {
      const panel = document.getElementById('userManageBox').getBoundingClientRect();
      const nav = document.querySelector('.settings-nav').getBoundingClientRect();
      const content = document.querySelector('.settings-content').getBoundingClientRect();
      return {
        fillsViewport: panel.width === window.innerWidth && panel.height === window.innerHeight,
        navAboveContent: nav.bottom <= content.top + 1,
      };
    });
    assert.deepEqual(mobileSettingsLayout, { fillsViewport: true, navAboveContent: true },
      '移动端设置中心应全屏显示并把分类导航放到内容上方');
    await page.locator('#btnUserClose').click();
    await page.setViewportSize({ width: 1280, height: 800 });
    // 2026-11-29 修复：手机宽度上切过栏（此刻停在「笔记本」），拉回桌面宽度后桌面布局必须原样——
    // 笔记本栏、笔记列表照常显示。此前手机导航借用桌面端的折叠开关，拉宽后这两栏保持折叠。
    // 晨雾：1280px 下两栏均取 clamp 的下限；等两栏过渡都结束再验折叠状态。
    const desktopWidths = { notebooksW: 222, notesW: 300 };
    await expect.poll(() => page.evaluate(() => ({
      notebooksW: document.querySelector('.pane-notebooks').offsetWidth,
      notesW: document.querySelector('.pane-notes').offsetWidth,
    })), { timeout: 5000, message: '拉回桌面宽度后两栏恢复晨雾布局' }).toEqual(desktopWidths);
    const afterTrip = await page.evaluate(() => ({
      toggles: [...document.getElementById('app').classList].filter(c => /-hidden$/.test(c)),
      notebooksW: Math.round(document.querySelector('.pane-notebooks').getBoundingClientRect().width),
      notesW: Math.round(document.querySelector('.pane-notes').getBoundingClientRect().width),
      mPane: document.getElementById('app').dataset.mPane,
    }));
    assert.deepEqual(afterTrip, { toggles: ['chat-hidden'], ...desktopWidths, mPane: 'notebooks' },
      '手机宽度往返后桌面布局原样：' + JSON.stringify(afterTrip));

    await page.locator('#btnImportCenterSide').click();
    await expect(page.locator('#importModal')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.locator('#importModal')).toBeHidden();

    await page.locator('#connState').click();
    await expect(page.locator('#syncPanel')).toBeVisible();
    await page.locator('#btnSyncClose').click();
    await expect(page.locator('#syncPanel')).toBeHidden();

    const timeoutMessage = await page.evaluate(async () => {
      const originalFetch = window.fetch;
      const originalSetTimeout = window.setTimeout;
      window.fetch = (_url, options) => new Promise((_resolve, reject) => {
        options.signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
      });
      window.setTimeout = (callback, delay, ...args) => originalSetTimeout(callback, delay === 120000 ? 0 : delay, ...args);
      try {
        await aiStream([], () => {}, () => {}, new AbortController(), () => true);
        return '未超时';
      } catch (error) {
        return error.message;
      } finally {
        window.fetch = originalFetch;
        window.setTimeout = originalSetTimeout;
      }
    });
    assert.match(timeoutMessage, /请求超时/);

    // 草稿按标签页隔离（2026-09-30 P1-C）：同一浏览器上下文里两个标签页各有自己的
    // sessionStorage 标签令牌 → 草稿键互不相同，B 的成功保存不会再抹掉 A 未发送的草稿。
    const secondTab = await mainContext.newPage();
    await secondTab.goto(baseUrl, { waitUntil: 'domcontentloaded' });
    // 等第二个标签页把会话解析完（currentUser 就绪），否则 recoveryStorageKey 会因未登录返回 null
    await secondTab.waitForFunction(() => typeof currentUser !== 'undefined' && !!currentUser, null, { timeout: 20000 });
    const tabProbe = p => p.evaluate(() => ({
      token: tabToken(),
      stored: sessionStorage.getItem('jianji.tabToken'),
      own: recoveryStorageKey(),
    }));
    const tabKeys = [await tabProbe(page), await tabProbe(secondTab)];
    await secondTab.close();
    assert.ok(tabKeys[0].token && tabKeys[1].token, '两个标签页都应各自生成标签令牌');
    assert.equal(tabKeys[0].stored, tabKeys[0].token, '标签令牌应持久在 sessionStorage 里（刷新不变）');
    assert.notEqual(tabKeys[0].token, tabKeys[1].token, '标签令牌必须按标签页不同');
    assert.ok(tabKeys[0].own && tabKeys[1].own, '两个标签页都应已登录并拿到草稿键');
    assert.notEqual(tabKeys[0].own, tabKeys[1].own, '两个标签页的草稿键必须互不相同');

    /* ============ Round51：历史版本来源与差异 /「不参与 AI」/ 个人 AI 指令 / 搜索相关度 ============ */
    const csrf = { headers: { 'X-Jianji-CSRF': '1' } };
    const getJson = async (p) => (await page.request.get(baseUrl + p)).json();
    const nbId = (await getJson('/api/notes')).notebooks[0].id;
    let stamp = Date.now() - 3600e3; // 逐次递增：同步的单调守卫只放行比服务端更新的写入
    const mk = (id, title, content, extra) => Object.assign(
      { id, title, content, notebookId: nbId, tags: [], pinned: false, createdAt: ++stamp, updatedAt: ++stamp }, extra);
    const sync = (notes, client) => page.request.post(baseUrl + '/api/notes/sync', {
      data: Object.assign({ upsertNotes: notes }, client ? { client } : {}), headers: csrf.headers });

    // ---- 1. 同步带客户端标记 → 来源如实记录；不带标记（旧客户端）照样保存、来源不猜 ----
    const src = mk('e2e-src', '来源用例', '第一版');
    assert.equal((await sync([src], 'android')).status(), 200);
    assert.equal((await sync([Object.assign({}, src, { content: '第二版', updatedAt: ++stamp })], 'android')).status(), 200);
    assert.equal((await sync([Object.assign({}, src, { content: '第三版', updatedAt: ++stamp })])).status(), 200,
      '不带客户端标记的同步照样保存');
    const srcNow = (await getJson('/api/notes')).notes.find(note => note.id === 'e2e-src');
    assert.equal(srcNow.content, '第三版');
    assert.equal(srcNow.contentSource, null, '最后一次写入没带客户端标记：来源不猜');
    assert.equal(srcNow.aiExcluded, false, '新笔记默认参与 AI');
    const srcRevs = await getJson('/api/notes/e2e-src/revisions');
    assert.deepEqual(srcRevs.items.map(r => [r.source, r.sourceText]), [['android', '安卓端'], ['android', '安卓端']],
      '两个历史版本都来自带安卓标记的写入（新 → 旧）');
    assert.equal(srcRevs.current.source, null);

    // ---- 2. 搜索按相关度：标题命中 > 标签命中 > 正文命中；「更新时间」的先后故意与排名相反 ----
    assert.equal((await sync([
      mk('e2e-rel-a', 'zqrel 标题命中', '正文里没有那个词'),
      mk('e2e-rel-b', '标签命中篇', '正文里没有那个词', { tags: ['zqrel'] }),
      mk('e2e-rel-c', '正文命中篇', '这里出现一次 zqrel'),
      mk('e2e-rel-d', '无关篇', '完全不相干的内容'),
    ], 'web')).status(), 200);
    const ranked = (await getJson('/api/search?q=zqrel')).hits.map(h => h.id);
    assert.deepEqual(ranked, ['e2e-rel-a', 'e2e-rel-b', 'e2e-rel-c'], '接口顺序：标题 → 标签 → 正文，无关篇不出现');
    await page.locator('#searchInput').fill('zqrel');
    // 等服务端结果渲染出来（带「X命中」徽标）——搜索生效前 / 实时刷新时，列表可能先画一版本地结果（按更新时间）
    await expect(page.locator('#noteList .hit-badge')).toHaveCount(3, { timeout: 10000 });
    assert.deepEqual(await page.locator('#noteList .note-item .note-title').allTextContents(),
      ['zqrel 标题命中', '标签命中篇', '正文命中篇'], '列表按接口顺序展示（此前的实现是按更新时间，正文命中会排第一）');
    assert.deepEqual(await page.locator('#noteList .hit-badge').allTextContents(), ['标题命中', '标签命中', '正文命中']);

    // ---- 2b. 多个词用空格分开 = 每个词都要出现（此前整串当一个关键词，「标签命中 zqrel」一篇都搜不到） ----
    const multi = (await getJson('/api/search?q=' + encodeURIComponent('标签命中 zqrel'))).hits.map(h => h.id);
    assert.deepEqual(multi, ['e2e-rel-b'], '接口：两个词都要出现；一个在标题、另一个只在标签里也算');
    await page.locator('#searchInput').fill('标签命中 zqrel');
    await expect(page.locator('#noteList .hit-badge')).toHaveCount(1, { timeout: 10000 });
    assert.deepEqual(await page.locator('#noteList .note-item .note-title').allTextContents(), ['标签命中篇'],
      '列表：只出现两个词都有的那篇；只含其中一个词的（zqrel 标题命中 / 正文命中篇）不出现');
    assert.deepEqual(await page.locator('#noteList .note-item .note-title mark').allTextContents(), ['标签命中'],
      '列表里每个词各亮各的');

    // ---- 3. 历史版本：网页端保存 → 来源「网页端」；差异视图 ----
    await page.locator('#searchInput').fill('');
    const mainRow = page.locator('.note-item').filter({ hasText: '端到端速记内容' }).first();
    await expect(page.locator('.pane-notes')).toBeVisible();
    await mainRow.click();
    const mainNote = () => getJson('/api/notes').then(all => all.notes.find(note => note.content.includes('端到端速记内容')));
    assert.equal((await mainNote()).contentSource, 'web', '网页端保存的笔记：来源记为网页端');
    await page.locator('#btnEditorMore').click();
    await page.locator('#btnHistory').click();
    await expect(page.locator('#historyModal')).toBeVisible();
    const revItems = page.locator('#revList .rev-item');
    await expect(revItems.first()).toContainText('当前版本');
    await expect(revItems.first()).toContainText('来自 网页端');
    assert.ok(await revItems.count() >= 2, '这篇笔记编辑过多次，应有历史版本');
    await expect(page.locator('#revList .rev-item.active')).not.toContainText('当前版本', '默认选中最新的历史版本');
    await page.locator('#revViewSeg [data-view="diff"]').click();
    await expect(page.locator('#revSum')).toContainText('相比版本');
    assert.ok(await page.locator('#revPreview .diff-view .dl.add, #revPreview .diff-view .dl.del').count() > 0, '差异视图有增删行');
    await page.locator('#btnHistClose').click();
    await expect(page.locator('#historyModal')).toBeHidden();

    // ---- 4. 不参与 AI：右键设为 → 列表标记 + 可撤销；服务端已记下 ----
    await mainRow.click({ button: 'right' });
    await page.locator('.ctx-it').filter({ hasText: /^不参与 AI$/ }).click();
    await expect(page.locator('#toast')).toContainText('已设为「不参与 AI」');
    await expect(page.locator('#toast .toast-act')).toHaveText('撤销');
    await expect(mainRow.locator('.no-ai-mark')).toBeVisible();
    assert.equal((await mainNote()).aiExcluded, true, '服务端已记下');
    // 右键项文字翻转
    await mainRow.click({ button: 'right' });
    await expect(page.locator('.ctx-it').filter({ hasText: /^恢复参与 AI$/ })).toBeVisible();
    await page.keyboard.press('Escape');
    // 切到别的笔记，界面跟着「当前是哪篇」走；切回来状态恢复（联动挂在编辑器重绘上，换笔记不经整页重绘）
    await page.locator('.note-item').filter({ hasText: '欢迎使用简记' }).first().click();
    await expect(page.locator('#btnAiAssist')).not.toBeDisabled();
    assert.equal(await page.evaluate(() => document.getElementById('chatNoteOff').hidden), true, '别的笔记：AI 面板没有提示条');
    await mainRow.click();
    await expect(page.locator('#btnAiAssist')).toBeDisabled();
    // 「更多」：AI 摘要禁用并就地写明原因；开关文字翻转
    await page.locator('#btnEditorMore').click();
    await expect(page.locator('#btnAiAssist')).toBeDisabled();
    await expect(page.locator('#aiExcludeHint')).toBeVisible();
    await expect(page.locator('#btnAiExclude')).toHaveText(/恢复参与 AI/);
    await page.keyboard.press('Escape');
    // AI 面板：输入框上方提示条 + 「恢复参与」（未配置 AI 时整个输入区是收起的，这里只核对状态）
    await page.locator('#btnToggleChat').click();
    assert.equal(await page.evaluate(() => document.getElementById('chatNoteOff').hidden), false, 'AI 面板出提示条');
    assert.equal(await page.evaluate(() => document.getElementById('chatCtxRow').hidden), true, '「当前笔记」不再有意义，隐藏');
    await page.evaluate(() => document.getElementById('btnAiExcludedResume').click());
    await expect.poll(() => page.evaluate(() => document.getElementById('chatNoteOff').hidden), { timeout: 10000 }).toBe(true);
    assert.equal((await mainNote()).aiExcluded, false, '恢复后服务端已记下');

    // ---- 4b. 多选工具条：Ctrl+点击两行 → 整批设为 / 整批恢复 ----
    const relRow = page.locator('.note-item').filter({ hasText: 'zqrel 标题命中' }).first();
    await expect(relRow).toHaveCount(1, { timeout: 20000 }); // 等实时刷新把经接口新建的笔记带进页面
    await mainRow.click({ modifiers: ['Control'] });
    await relRow.click({ modifiers: ['Control'] });
    await expect(page.locator('.selbar')).toBeVisible();
    await expect(page.locator('.selbar [data-a="ai"]')).toHaveText(/不参与 AI/);
    await page.locator('.selbar [data-a="ai"]').click();
    await expect(page.locator('#toast')).toContainText('已把 2 篇设为「不参与 AI」');
    await expect(page.locator('.selbar [data-a="ai"]')).toHaveText(/恢复参与 AI/);
    assert.deepEqual((await getJson('/api/notes')).notes.filter(note => note.aiExcluded).map(note => note.id).sort(),
      [(await mainNote()).id, 'e2e-rel-a'].sort(), '两篇都设为，其余不动');
    await page.locator('.selbar [data-a="ai"]').click();
    await expect(page.locator('#toast')).toContainText('已恢复 2 篇参与 AI');
    await page.locator('.selbar [data-a="cancel"]').click();
    await expect(page.locator('.selbar')).toHaveCount(0);
    assert.equal((await getJson('/api/notes')).notes.some(note => note.aiExcluded), false, '全部恢复');

    // ---- 5. 个人 AI 指令：回填 → 保存往返；超限就地标红且保存被拦下 ----
    // 偏好是切到 AI 页签后异步回填的：等这次接口回来再动输入框，否则测的可能是「回填前」的空输入框
    const openAiTab = async () => {
      await page.locator('#btnUserManage').click();
      const loaded = page.waitForResponse(r => r.url().includes('/api/ai/prefs') && r.request().method() === 'GET');
      await page.locator('.ac-tab[data-ac="ai"]').click();
      await loaded;
      await page.waitForTimeout(100);
    };
    await openAiTab();
    await expect(page.locator('#acAi')).toBeVisible();
    await expect(page.locator('#aiCustomInstructions')).toHaveValue('');
    const INS = '端到端：回答尽量用列表';
    await page.locator('#aiCustomInstructions').fill(INS);
    await expect(page.locator('#aiCustomInstructionsCount')).toHaveText(`${INS.length} / 2000`);
    await page.locator('#btnSaveSettings').click();
    await expect(page.locator('#toast')).toHaveText('设置已保存');
    assert.equal((await getJson('/api/ai/prefs')).customInstructions, INS, '服务端已保存');
    await openAiTab();
    await expect(page.locator('#aiCustomInstructions')).toHaveValue(INS);
    await page.evaluate(() => {
      const ta = document.getElementById('aiCustomInstructions');
      ta.value = '字'.repeat(2001);
      ta.dispatchEvent(new Event('input', { bubbles: true }));
    });
    await expect(page.locator('#aiCustomInstructionsCount')).toHaveText('超出 1 字');
    await page.locator('#btnSaveSettings').click();
    await expect(page.locator('#toast')).toContainText('最多 2000 字');
    assert.equal((await getJson('/api/ai/prefs')).customInstructions, INS, '超限的保存不生效，原值保留');

    const adminContext = await browser.newContext({ storageState: await page.context().storageState() });
    const adminPage = await adminContext.newPage();
    await adminPage.goto(baseUrl + '/admin.html');
    await expect(adminPage.locator('#gateNoAuth')).toBeHidden();
    await adminPage.locator('#btnNewUser').click();
    await adminPage.locator('#dlgInp').fill('浏览器检查用户');
    await adminPage.locator('#dlgOk').click();
    await expect(adminPage.locator('#dlgInp')).toHaveAttribute('type', 'password');
    await adminPage.locator('#dlgNo').click();

    /* 前后端契约回归（2026-09-29 全量审计）。过去 admin.js 把 {role} 发给裸
       PUT /api/users/{id}，该端点模型不认 role → Pydantic 静默丢弃，一条 UPDATE 都不执行
       却回 200，控制台 toast「已升权」而权限原样不动。本文件此前只测到「admin 页能打开」，
       后端单测又直接打正确的 /role —— 两头都没覆盖到这条链路，故在此把它钉成用例。 */
    await adminPage.locator('#btnNewUser').click();
    await adminPage.locator('#dlgInp').fill('权限契约成员');
    await adminPage.locator('#dlgOk').click();
    await adminPage.locator('#dlgInp').fill('contract-pass-2026');
    await adminPage.locator('#dlgOk').click();
    const memberRow = adminPage.locator('tr', { hasText: '权限契约成员' });
    await expect(memberRow).toBeVisible();
    const roleId = await memberRow.getAttribute('data-id');
    assert.ok(roleId, '用户行应带 data-id');
    const roleOf = async () => {
      const body = await (await adminPage.request.get(`${baseUrl}/api/users`)).json();
      return body.users.find(u => u.id === roleId).role;
    };
    assert.equal(await roleOf(), 'user', '经控制台新建的成员初始应为 user');

    await memberRow.locator('button[data-a="promote"]').click();
    await adminPage.locator('#dlgOk').click();
    // 注意：admin.html 用的是它自己那份 toast 容器 #acToast（admin.js:41），不是 index.html 的 #toast
    await expect(adminPage.locator('#acToast')).toContainText('已升权', { timeout: 5000 });
    assert.equal(await roleOf(), 'admin', '点「升为管理员」后库里的 role 必须真的变成 admin');

    const audited = await (await adminPage.request.get(`${baseUrl}/api/audit`)).json();
    assert.ok(audited.items.some(r => r.action === 'user.role' && /user → admin/.test(r.detail || '')),
      '角色变更必须留下 user.role 审计（静默无副作用即为本 bug 的原型）');

    await adminPage.locator('tr', { hasText: '权限契约成员' }).locator('button[data-a="demote"]').click();
    await adminPage.locator('#dlgOk').click();
    await expect(adminPage.locator('#acToast')).toContainText('已降级', { timeout: 5000 });
    assert.equal(await roleOf(), 'user', '「降为成员」同样必须落库');

    // Round54：停用 / 启用成员的提示写明公开分享随之暂停 / 恢复，行内按钮的悬停说明同步
    const statusRow = adminPage.locator('tr', { hasText: '权限契约成员' });
    await expect(statusRow.locator('button[data-a="disable"]')).toHaveAttribute('title', '停用：下线其全部会话，公开分享暂停访问');
    await statusRow.locator('button[data-a="disable"]').click();
    await expect(adminPage.locator('#acToast')).toContainText('已停用（其全部会话已下线，公开分享已暂停访问）', { timeout: 5000 });
    await expect(statusRow.locator('button[data-a="enable"]')).toHaveAttribute('title', '启用：可重新登录，公开分享恢复访问');
    await statusRow.locator('button[data-a="enable"]').click();
    await expect(adminPage.locator('#acToast')).toContainText('已启用（公开分享恢复访问）', { timeout: 5000 });

    const barePut = await adminPage.request.put(`${baseUrl}/api/users/${roleId}`, {
      data: { role: 'admin' }, headers: { 'X-Jianji-CSRF': '1' },
    });
    assert.equal(barePut.status(), 400, '裸 PUT /api/users/{id} 收 {role} 必须响亮失败，不能再静默回 200');
    assert.match((await barePut.json()).detail, /\/role/, '错误信息要指到正确的角色端点');

    await adminPage.request.post(baseUrl + '/api/auth/logout', { headers: { 'X-Jianji-CSRF': '1' } });
    await adminPage.evaluate(() => afetch('/api/me').catch(() => {}));
    await expect(adminPage.locator('#gateNoAuth')).toBeVisible();
    await adminContext.close();

    assert.deepEqual(pageErrors, [], '页面存在未捕获脚本错误');
    console.log(`[ok] E2E 核心冒烟通过：${baseUrl}`);
  } finally {
    if (browser) await browser.close();
    if (server.exitCode === null) server.kill();
    await new Promise(resolve => setTimeout(resolve, 300));
    cleanupDb(dbPath);
    fs.rmSync(dataDir, { recursive: true, force: true });
  }
}

// CI（GitHub 双核 windows runner）上交互时序抖动会偶发单点失败（1.0.30 run#28 跳转点击 /
// run#29 Esc 关菜单——两轮各挂在不同的交互点，均无法本机复现），整轮重试一次容错：
// main() 每轮自建隔离服务/临时库并在 finally 全量清理，重试即干净环境。
const runOnce = (label) => main().catch(error => {
  // 默认只报首行；排查偶发失败时设 SMOKE_VERBOSE=1 看完整调用日志（卡在哪个定位器上）
  const brief = error && error.message ? String(error.message) : error;
  console.error(`[smoke] ${label} 失败：`, process.env.SMOKE_VERBOSE ? brief : String(brief).split('\n')[0]);
  throw error;
});
runOnce('首轮').catch(() => {
  console.warn('[smoke] 首轮未过，自动重试一轮（CI 时序抖动容错）…');
  return runOnce('重试');
}).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
