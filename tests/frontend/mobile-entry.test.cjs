'use strict';

// Round67「手机上用」卡片：真实 index.html 结构 + 真实样式 + 真实二维码库；接口只记账（夹具桩）。
// 覆盖：二维码画的是「服务器地址/mobile.html」且四周留足白边 / 三类地址的说明 / 本机地址时取局域网候选并可切换 /
//       复制反馈 / 窄屏与安卓下的收起 / 安装包地址只认 shared.js 一处 / 接线锚点。
// 运行：node tests/frontend/mobile-entry.test.cjs

const assert = require('node:assert/strict');
const { fe, fnSource, buildPage, withPage, until } = require('./_fixture.cjs');

async function main() {
  // ---- 接线（文本锚点）----
  const html = require('./_fixture.cjs').settingsMarkup();
  const order = (a, b) => html.indexOf(a) !== -1 && html.indexOf(a) < html.indexOf(b);
  assert.ok(order('<div class="ac-pane settings-pane" id="acAbout" hidden', '<section class="settings-card" id="mobileEntryCard">'), '卡片在「关于与更新」页里');
  assert.ok(order('id="updVerifyHint"', '<section class="settings-card" id="mobileEntryCard">'), '卡片排在「当前版本」之后');
  assert.ok(order('<script src="vendor/qrcode-generator.js"></script>', '<script src="mobile-entry.js"></script>'), '二维码库先于画码脚本');
  assert.ok(order('<script src="shared.js"></script>', '<script src="mobile-entry.js"></script>'), '发布页地址来自 shared.js');
  assert.ok(order('<script src="access-hint.js"></script>', '<script src="mobile-entry.js"></script>'), '地址像不像公网来自 access-hint.js');
  assert.ok(fe('users.js').includes("name === 'about' && typeof mobileEntryOnTabShown === 'function') mobileEntryOnTabShown()"), '切到「关于与更新」时画卡片');
  for (const f of ['mobile-entry.js']) assert.ok(fe(f).split('\n').length <= 300, `${f} 超过 300 行，先拆再继续`);
  // 公开发布页地址全前端只写一处（AGENTS 11）
  const url = 'https://github.com/kynnzhou/jianji-release/releases';
  const holders = ['shared.js', 'update.js', 'update-docker.js', 'update-apply.js', 'mobile-entry.js', 'mobile.js']
    .filter((f) => fe(f).includes(url));
  assert.deepEqual(holders, ['shared.js'], `发布页地址应只在 shared.js，实际在：${holders}`);
  // 扫码落地页：三个脚本都挂、没有内联脚本（CSP script-src 'self'）
  const bridge = fe('mobile.html');
  for (const s of ['shared.js', 'mobile-entry.js', 'mobile.js', 'boot.js']) assert.ok(bridge.includes(`<script src="${s}"></script>`), `mobile.html 缺少 ${s}`);
  assert.ok(!bridge.includes('qrcode-generator'), '落地页不画码，不加载二维码库');
  assert.ok((bridge.match(/<script\b[^>]*>/g) || []).every((t) => t.includes('src=')), 'mobile.html 不得有内联脚本');
  assert.ok(fe('sw.js').includes("'/mobile.html'") && fe('sw.js').includes("'/mobile.js'"));

  const pageHtml = buildPage({
    load: ['shared.js', 'vendor/qrcode-generator.js', 'events-status.js', 'access-hint.js', 'access-guide.js', 'mobile-entry.js'],
    init: `
      var usersCache = [];
      var currentUser = { id: 'u1', role: 'user' };
      var __hint = { ok: true, state: 'lan', publicHost: false };
      var __addresses = { ok: true, addresses: ['http://192.168.1.30:8008', 'http://192.168.1.31:8008'], serverPlatform: 'windows' };
      window.__respond = function (rec) {
        if (rec.path === '/api/access/hint') return window.__hint;
        if (rec.path === '/api/access/addresses') {
          if (window.__addressesFail) throw new Error('断网');
          return window.__addresses;
        }
        return { ok: true };
      };
      async function copyText(text) { window.copied = text; return !window.__failCopy; }
    `,
    extra: fnSource('frontend/users.js', 'function acSwitchTab(', 'function openAccountCenter') + `
      // 测试页面是 file://：把「浏览器当前地址」换成可控的
      _mobileEntryPageOrigin = function () { return window.__origin || location.origin; };
    `,
  });

  await withPage(pageHtml, 'mobile-entry', async (page) => {
    const count = (path) => page.evaluate((p) => __calls.filter((c) => c.path === p).length, path);
    const card = () => page.evaluate(() => ({
      qrLabel: $('#mobileEntryQr').getAttribute('aria-label'),
      qrModules: +$('#mobileEntryQr svg').getAttribute('viewBox').split(' ')[2],
      addr: $('#mobileEntryAddr').textContent,
      hint: $('#mobileEntryHint').textContent,
      options: [...document.querySelectorAll('#mobileEntrySel option')].map((o) => o.value),
      pickShown: !$('#mobileEntryPick').hidden,
      dl: { href: $('#mobileEntryDl').href, target: $('#mobileEntryDl').target, rel: $('#mobileEntryDl').rel },
    }));
    await until(page, () => $('#secStateTitle').textContent !== '读取中…', null, '启动取判定');

    // ---- 纯判断 ----
    const pure = await page.evaluate(() => ({
      local: ['http://localhost:8008', 'http://127.0.0.1:8008', 'http://[::1]:8008', 'http://0.0.0.0:8008', 'http://x.localhost:8008']
        .map((o) => mobileEntryIsLocal(o)).concat(
          ['http://192.168.1.30:8008', 'https://notes.example.com', 'http://localhost.evil.com', 'file:///', 'not a url', ''].map((o) => mobileEntryIsLocal(o))),
      lan: mobileEntryPlan('http://192.168.1.30:8008', false, null),
      pubHttps: mobileEntryPlan('https://notes.example.com', true, { addresses: ['http://10.0.0.1:8008'] }),
      pubHttp: mobileEntryPlan('http://kynn.top:8000', true, null),
      localFound: mobileEntryPlan('http://localhost:8008', false, { addresses: ['http://192.168.1.30:8008', 'javascript:alert(1)', 'http://x/a', 42, 'http://192.168.1.31:8008'], serverPlatform: 'windows' }),
      localDocker: mobileEntryPlan('http://localhost:8008', true, { addresses: ['http://172.17.0.2:8008'], serverPlatform: 'docker' }),
      localFnos: mobileEntryPlan('http://localhost:8008', false, { addresses: ['http://172.18.0.2:8008'], serverPlatform: 'fnos' }),
      localNone: [null, { ok: true, addresses: [], serverPlatform: 'windows' }, { addresses: ['javascript:alert(1)'] }].map((d) => mobileEntryPlan('http://localhost:8008', false, d)),
      link: ['http://192.168.1.30:8008', 'https://notes.example.com:8443'].map((o) => mobileEntryDeepLink(o)),
    }));
    assert.deepEqual(pure.local, [true, true, true, true, true, false, false, false, false, false, false]);
    assert.deepEqual(pure.lan, { origin: 'http://192.168.1.30:8008', candidates: [], hint: 'iPhone 或不想装 App：用手机浏览器直接打开上面的地址就能用。' });
    assert.equal(pure.pubHttps.hint, '这是加密的公网地址：人在外面也能连，建议安卓 App 就用这个地址。');
    assert.equal(pure.pubHttps.origin, 'https://notes.example.com', '不是本机地址就不换，哪怕接口回了候选');
    assert.equal(pure.pubHttp.hint, '这是公网地址，人在外面也能连；不过它没有加密，建议先按「账号与安全 → 访问加密」开启加密。');
    assert.deepEqual(pure.localFound, {
      origin: 'http://192.168.1.30:8008', candidates: ['http://192.168.1.30:8008', 'http://192.168.1.31:8008'],
      hint: '你现在是用本机地址（localhost）打开的，手机扫了连不上。已换成这台电脑的局域网地址；连不上就在上面换一个。',
    }, '不像地址的候选被丢掉');
    assert.match(pure.localDocker.hint, /容器/);
    assert.match(pure.localFnos.hint, /容器/, '飞牛（含商店版）里简记也在容器内');
    for (const plan of pure.localNone) {
      assert.equal(plan.origin, 'http://localhost:8008');
      assert.deepEqual(plan.candidates, []);
      assert.match(plan.hint, /没能探测到这台机器的局域网地址/);
    }
    assert.deepEqual(pure.link, ['jianji://connect?server=http%3A%2F%2F192.168.1.30%3A8008', 'jianji://connect?server=https%3A%2F%2Fnotes.example.com%3A8443']);

    // ---- 局域网地址打开（最常见）：二维码就是当前地址 /mobile.html，不问探测接口 ----
    const addressesBefore = await count('/api/access/addresses');
    await page.evaluate(() => { window.__origin = 'http://192.168.1.30:8008'; $('#userManageModal').hidden = false; acSwitchTab('about'); });
    await until(page, () => $('#mobileEntryAddr').textContent !== '', null, '卡片画出地址');
    let c = await card();
    assert.equal(c.addr, 'http://192.168.1.30:8008');
    assert.equal(c.qrLabel, '二维码：http://192.168.1.30:8008/mobile.html');
    assert.equal(c.hint, 'iPhone 或不想装 App：用手机浏览器直接打开上面的地址就能用。');
    assert.equal(c.pickShown, false);
    assert.equal(c.dl.href, 'https://github.com/kynnzhou/jianji-release/releases');
    assert.equal(c.dl.target, '_blank');
    assert.match(c.dl.rel, /noopener/);
    assert.equal(await count('/api/access/addresses'), addressesBefore, '不是本机地址就不探测');
    // 二维码：四周留 4 个模块白边；把画出来的 SVG 真正渲染成位图后逐格核对。
    // 光数模块个数不够——2026-12-24 抓到过「每行画成三角形」的缺陷：个数对、形状错，屏幕上扫不出来。
    const qrOk = await page.evaluate(async () => {
      const svg = $('#mobileEntryQr svg');
      const size = +svg.getAttribute('viewBox').split(' ')[2];
      const probe = qrcode(0, 'M'); probe.addData('http://192.168.1.30:8008/mobile.html'); probe.make();
      const n = probe.getModuleCount(), margin = (size - n) / 2, k = 10; // 每格 10 像素
      const img = new Image();
      img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(new XMLSerializer().serializeToString(svg));
      await img.decode();
      const c = document.createElement('canvas'); c.width = c.height = size * k;
      const g = c.getContext('2d'); g.drawImage(img, 0, 0, c.width, c.height);
      const darkAt = (x, y) => { const d = g.getImageData(Math.floor(x), Math.floor(y), 1, 1).data; return d[0] < 128 && d[1] < 128 && d[2] < 128; };
      // 每格取中心与四个偏移点：整格都得是同一个颜色（半格、斜角都算错）
      const OFF = [[0, 0], [-3, -3], [3, -3], [-3, 3], [3, 3]];
      let wrong = 0, firstWrong = '';
      for (let r = -margin; r < n + margin; r++) for (let col = -margin; col < n + margin; col++) {
        const dark = r >= 0 && r < n && col >= 0 && col < n && probe.isDark(r, col);
        for (const [dx, dy] of OFF) {
          if (darkAt((col + margin + 0.5) * k + dx, (r + margin + 0.5) * k + dy) !== dark) {
            wrong++;
            if (!firstWrong) firstWrong = `第 ${r} 行第 ${col} 格应为${dark ? '黑' : '白'}`;
          }
        }
      }
      return { size, n, margin, wrong, firstWrong };
    });
    assert.deepEqual({ viewBox: qrOk.size, expect: qrOk.n + 8, margin: qrOk.margin, wrongPixels: qrOk.wrong },
      { viewBox: qrOk.n + 8, expect: qrOk.n + 8, margin: 4, wrongPixels: 0 }, qrOk.firstWrong);
    for (const [width, height] of [[1280, 900], [360, 740]]) {
      await page.setViewportSize({ width, height });
      assert.ok(await page.evaluate(() => ['.settings-content', '#acAbout', '#mobileEntryCard'].every((s) => $(s).scrollWidth <= $(s).clientWidth + 1)), `卡片在 ${width}px 不横向溢出`);
    }
    await page.setViewportSize({ width: 1280, height: 900 });

    // ---- 本机地址打开：取局域网候选，第一个用来画码，下拉可切换 ----
    await page.evaluate(() => { window.__origin = 'http://localhost:8008'; acSwitchTab('about'); });
    await until(page, () => !$('#mobileEntryPick').hidden, null, '出现候选下拉');
    c = await card();
    assert.equal(c.addr, 'http://192.168.1.30:8008');
    assert.equal(c.qrLabel, '二维码：http://192.168.1.30:8008/mobile.html');
    assert.deepEqual(c.options, ['http://192.168.1.30:8008', 'http://192.168.1.31:8008']);
    assert.match(c.hint, /手机扫了连不上。已换成这台电脑的局域网地址/);
    await page.selectOption('#mobileEntrySel', 'http://192.168.1.31:8008');
    c = await card();
    assert.equal(c.addr, 'http://192.168.1.31:8008', '换一个候选：地址跟着换');
    assert.equal(c.qrLabel, '二维码：http://192.168.1.31:8008/mobile.html');
    assert.deepEqual(c.options, ['http://192.168.1.30:8008', 'http://192.168.1.31:8008'], '候选列表不丢');
    assert.match(c.hint, /已换成这台电脑的局域网地址/, '说明不丢');
    // 复制的是当前选中的地址；按钮原地变「已复制」再换回来
    await page.click('#btnMobileEntryCopy');
    assert.equal(await page.evaluate(() => window.copied), 'http://192.168.1.31:8008');
    assert.equal(await page.locator('#mobileEntryCopied').isVisible(), true);
    assert.equal(await page.locator('#btnMobileEntryCopy').isVisible(), false);
    await until(page, () => !$('#btnMobileEntryCopy').hidden, null, '复制反馈到点还原');
    await page.evaluate(() => { window.__failCopy = true; });
    await page.click('#btnMobileEntryCopy');
    assert.match(await page.locator('#toast').innerText(), /复制失败/);
    assert.equal(await page.locator('#mobileEntryCopied').isVisible(), false, '复制失败不显示「已复制」');
    await page.evaluate(() => { window.__failCopy = false; });
    // 容器部署 / 探测不到 / 接口失败
    for (const [addresses, platform, fail, origin, hint] of [
      [['http://172.17.0.2:8008'], 'docker', false, 'http://172.17.0.2:8008', /容器内部地址/],
      [[], 'windows', false, 'http://localhost:8008', /没能探测到/],
      [['http://192.168.1.30:8008'], 'windows', true, 'http://localhost:8008', /没能探测到/],
    ]) {
      await page.evaluate(([a, p, f]) => {
        __addresses = { ok: true, addresses: a, serverPlatform: p };
        __addressesFail = f;
        acSwitchTab('security');
        return acSwitchTab('about');
      }, [addresses, platform, fail]);
      await until(page, () => $('#mobileEntryAddr').textContent !== 'http://192.168.1.31:8008', null, '卡片按新情况重画');
      c = await card();
      assert.equal(c.addr, origin);
      assert.equal(c.pickShown, false, '只剩一个（或没有）候选时不出下拉');
      assert.match(c.hint, hint);
    }
    await page.evaluate(() => { __addressesFail = false; });

    // ---- 窄屏：不显示二维码；「打开简记 App」只在安卓上出现 ----
    await page.evaluate(() => { __origin = 'http://192.168.1.30:8008'; acSwitchTab('about'); });
    await page.setViewportSize({ width: 360, height: 740 });
    assert.equal(await page.locator('#mobileEntryQr').isVisible(), false);
    assert.equal(await page.locator('#mobileEntryCard .qr-only').first().isVisible(), false);
    assert.equal(await page.locator('#mobileEntryCard .on-phone').isVisible(), false, '非安卓（iPhone 等）没有原生 App，不给这个按钮');
    await page.evaluate(() => { Object.defineProperty(navigator, 'userAgent', { value: 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/126 Mobile Safari/537.36', configurable: true }); acSwitchTab('security'); return acSwitchTab('about'); });
    assert.equal(await page.locator('#mobileEntryCard .on-phone').isVisible(), true);
    assert.match(await page.locator('#mobileEntryCard .on-phone').innerText(), /打开简记 App/);
    await page.setViewportSize({ width: 1280, height: 900 });
    assert.equal(await page.locator('#mobileEntryCard .on-phone').isVisible(), false, '宽屏（安卓平板等）仍走扫码说明');
  });
}

main().then(() => console.log('MOBILE_ENTRY_TESTS_OK'));
