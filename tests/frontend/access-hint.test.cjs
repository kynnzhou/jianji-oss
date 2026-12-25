'use strict';

// Round67 访问加密提醒：真实 index.html 结构 + 真实样式；接口只记账（夹具桩），不碰真实服务。
// 覆盖：登录卡片提醒条 / 顶部提示条（知道了 + 撤销 + 30 天 + 工作区让位）/ 设置「访问加密」三态 /
// 指引弹窗（管理员三条路线按安装方式、成员一句话 + 管理员名字）/「识别错了」按地址记 / 接线锚点。
// 运行：node tests/frontend/access-hint.test.cjs

const assert = require('node:assert/strict');
const { fe, src, fnSource, buildPage, withPage, until } = require('./_fixture.cjs');

async function main() {
  // ---- 接线（文本锚点）----
  const html = require('./_fixture.cjs').settingsMarkup() + src('web/workspace/AuthCard.vue');
  const order = (a, b) => html.indexOf(a) !== -1 && html.indexOf(a) < html.indexOf(b);
  assert.ok(order('<script src="access-hint.js"></script>', '<script src="access-guide.js"></script>'), '指引弹窗在提醒之后加载（用到它的关闭函数）');
  assert.ok(order('<script src="shared.js"></script>', '<script src="access-hint.js"></script>'), '指引文案用到 shared.js 的 esc');
  assert.ok(order('<div class="http-banner" id="httpBanner" role="status" hidden></div>', '<div class="app chat-hidden" id="app">'), '提示条是 #app 的前一个兄弟节点');
  assert.ok(order('<div class="auth-hint" id="authHint" role="note" hidden>', '<div id="authLoginView"'), '提醒条在登录输入框上方');
  assert.ok(html.includes('id="btnAccessDoc" href="https://github.com/kynnzhou/jianji-oss/blob/main/docs/https.md" target="_blank" rel="noopener noreferrer"'), '完整说明：公开仓文档，新标签页打开且不带来源');
  assert.ok(fe('users.js').includes("name === 'security' && typeof accessHintOnTabShown === 'function') accessHintOnTabShown()"), '切到「账号与安全」要重取判定');
  const escChain = fnSource('frontend/events.js', "else if (!$('#importModal').hidden) closeImportCenter();", "else if (!$('#userManageModal').hidden)");
  assert.ok(escChain.includes('accessGuideClose()'), 'Esc 先关指引弹窗，再轮到底下的设置中心');
  for (const f of ['access-hint.js', 'access-guide.js']) {
    const asset = "'" + "/" + f + "'";
    assert.ok(fe('sw.js').includes(asset), `sw.js 预缓存清单缺少 ${asset}`);
    assert.ok(fe(f).split('\n').length <= 300, `${f} 超过 300 行，先拆再继续`);
  }
  assert.ok(fe('style.css').includes('body.http-banner-on > #app'), '提示条显示时工作区要让出这一行');

  const pageHtml = buildPage({
    load: ['shared.js', 'events-status.js', 'access-hint.js', 'access-guide.js'],
    init: `
      var usersCache = [];
      var currentUser = null;
      var __hint = { ok: true, state: 'plain' };
      var __guide = { ok: true, state: 'plain', serverPlatform: 'fnos', updateChannel: 'store', admins: ['周可', '张三'] };
      window.__respond = function (rec) {
        if (rec.path === '/api/access/hint') { if (window.__hintFail) throw new Error('断网'); return window.__hint; }
        if (rec.path === '/api/access/guide') { if (window.__guideFail) throw new Error('断网'); return window.__guide; }
        return { ok: true };
      };
      async function copyText(text) { window.copied = text; return !window.__failCopy; }
    `,
    // 真实的两个函数从 users.js 里截出来；测试页面是 file://（没有主机名），把「当前访问地址」换成可控的
    extra: fnSource('frontend/users.js', 'function isAdminUser', '// 创建用户（服务器 API）') + '\n' +
      fnSource('frontend/users.js', 'function acSwitchTab(', 'function openAccountCenter') + `
      var __realHost = _accessHost;
      _accessHost = function () { return window.__host || __realHost(); };
    `,
  });

  await withPage(pageHtml, 'access-hint', async (page) => {
    const count = (path) => page.evaluate((p) => __calls.filter((c) => c.path === p).length, path);
    const shown = (sel) => page.locator(sel).isVisible();
    const section = () => page.evaluate(() => ({
      title: $('#secStateTitle').textContent, sub: $('#secStateSub').textContent,
      tone: $('#secAccessState').dataset.state, btn: $('#btnAccessGuideTx').textContent,
    }));
    await until(page, () => $('#secStateTitle').textContent !== '读取中…', null, '启动时取一次判定');
    assert.equal(await count('/api/access/hint'), 1, '启动只取一次判定，指引数据等打开弹窗才取');
    assert.equal(await count('/api/access/guide'), 0);

    // ---- 纯判断 ----
    const pure = await page.evaluate(() => ({
      muted: [accessHintIsMuted(['a:1'], 'a:1'), accessHintIsMuted(['a:1'], 'a:2'), accessHintIsMuted([], ''), accessHintIsMuted(['x'], null)],
      hosts: [accessHintMutedHosts('{"a":1,"b":0,"c":1}'), accessHintMutedHosts('not json'), accessHintMutedHosts(null), accessHintMutedHosts('[1,2]')],
      dismissed: [httpBannerDismissed(String(Date.now() + 1000), Date.now()), httpBannerDismissed(String(Date.now() - 1000), Date.now()),
        httpBannerDismissed(null, Date.now()), httpBannerDismissed('abc', Date.now())],
      vis: [accessHintVisible('plain', false, false, true), accessHintVisible('plain', false, false, false),
        accessHintVisible('plain', true, false, false), accessHintVisible('plain', false, true, false), accessHintVisible('plain', false, true, true),
        accessHintVisible('lan', false, false, false), accessHintVisible('https', false, false, true), accessHintVisible(null, false, false, true)],
    }));
    assert.deepEqual(pure.muted, [true, false, false, false]);
    assert.deepEqual(pure.hosts, [['a', 'c'], [], [], []]);
    assert.deepEqual(pure.dismissed, [true, false, false, false]);
    assert.deepEqual(pure.vis, [
      { strip: true, banner: false }, { strip: false, banner: true },     // 未登录 → 登录条；登录后 → 顶部条
      { strip: false, banner: false },                                     // 识别错了：都不提醒
      { strip: false, banner: false }, { strip: true, banner: false },     // 30 天内：顶部条不出现，登录条照常
      { strip: false, banner: false }, { strip: false, banner: false }, { strip: false, banner: false }, // 非 plain / 未知：一律不提醒
    ]);

    // ---- 未登录 + 公网未加密：登录卡片出提醒条，顶部条不出 ----
    await page.evaluate(() => { window.__host = 'notes.example.com:8000'; $('#authScreen').hidden = false; return accessHintRefresh(); });
    assert.equal(await shown('#authHint'), true);
    assert.equal(await shown('#httpBanner'), false);
    assert.deepEqual(await section(), { title: '未加密的公网连接', sub: '地址 notes.example.com:8000 · 以 http 方式访问 · 建议开启加密', tone: 'pending', btn: '查看加密方法' });
    for (const width of [1280, 360]) {
      await page.setViewportSize({ width, height: 800 });
      const ok = await page.evaluate(() => ({
        above: $('#authHint').getBoundingClientRect().bottom <= $('#authName').getBoundingClientRect().top,
        inside: $('#authHint').getBoundingClientRect().left >= $('#authScreen .auth-card').getBoundingClientRect().left,
        noOverflow: $('#authHint').scrollWidth <= $('#authHint').clientWidth + 1,
      }));
      assert.deepEqual(ok, { above: true, inside: true, noOverflow: true }, `登录卡片 ${width}px：提醒条在输入框上方、不出卡片`);
    }
    assert.match(await page.locator('#authHint').innerText(), /公网地址、未加密.*怎么加密？/);
    assert.equal(await shown('#authMore'), false);
    await page.click('#authMoreLink');
    assert.equal(await shown('#authMore'), true, '「怎么加密？」卡片内展开');
    assert.equal(await page.locator('#authMoreLink').getAttribute('aria-expanded'), 'true');
    await page.keyboard.press('Escape');
    assert.equal(await shown('#authMore'), false, 'Esc 收起展开的说明');
    assert.equal(await page.locator('#authMoreLink').getAttribute('aria-expanded'), 'false');

    // ---- 登录后：顶部条出现，登录条消失；工作区让出这一行 ----
    await page.evaluate(() => { currentUser = { id: 'u1', role: 'user' }; $('#authScreen').hidden = true; });
    await until(page, () => !$('#httpBanner').hidden, null, '登录后顶部提示条出现');
    assert.equal(await shown('#authHint'), false);
    assert.match(await page.locator('#httpBanner').innerText(), /连接未加密：你是通过公网地址、以 http 方式访问的，密码和笔记在传输途中可能被他人看到。\s*如何加密\s*知道了/);
    assert.match(await page.locator('#httpBanner [data-act="guide"]').getAttribute('title'), /加密访问/);
    assert.match(await page.locator('#httpBanner [data-act="ok"]').getAttribute('title'), /30 天内不再提醒/);
    for (const [width, height] of [[1280, 900], [360, 740]]) {
      await page.setViewportSize({ width, height });
      const box = await page.evaluate(() => ({
        bannerTop: $('#httpBanner').offsetTop, bannerBottom: $('#httpBanner').offsetTop + $('#httpBanner').offsetHeight, appTop: $('#app').offsetTop, appBottom: $('#app').offsetTop + $('#app').offsetHeight,
        padBottom: parseFloat(getComputedStyle(document.body).paddingBottom), vh: innerHeight,
        scrollH: document.documentElement.scrollHeight, bodyOn: document.body.classList.contains('http-banner-on'),
        noOverflow: $('#httpBanner').scrollWidth <= $('#httpBanner').clientWidth + 1,
      }));
      assert.equal(box.bodyOn, true);
      // 用布局值（offset*）而不是屏幕坐标：提示条入场有一段 180ms 的位移动画，屏幕坐标会跟着抖
      assert.ok(Math.abs(box.bannerBottom - box.appTop) < 1, '提示条紧贴在工作区上方');
      assert.ok(Math.abs(box.appBottom + box.padBottom - box.vh) < 1, '工作区底边 + 底栏 = 视口高度（底栏没被顶出屏幕）');
      assert.ok(box.scrollH <= box.vh + 1, '页面不出现纵向滚动');
      assert.ok(box.noOverflow, '提示条不横向溢出');
    }
    await page.setViewportSize({ width: 1280, height: 900 });

    // 「知道了」= 30 天内不再提醒，先给一个撤销窗口
    await page.click('#httpBanner [data-act="ok"]');
    const left = await page.evaluate(() => Number(localStorage.getItem(HTTP_BANNER_UNTIL_KEY)) - Date.now());
    assert.ok(left > 29 * 86400000 && left < 31 * 86400000, '「知道了」记的是 30 天后');
    assert.match(await page.locator('#httpBanner').innerText(), /已收起，30 天内不再提醒。\s*撤销/);
    assert.equal(await shown('#httpBanner'), true, '撤销窗口期内提示条还在');
    await page.evaluate(() => { clearTimeout(_httpUndoTimer); _httpUndoTimer = null; accessHintApply(); }); // 窗口到点，不等 8 秒
    assert.equal(await shown('#httpBanner'), false);
    assert.equal(await page.evaluate(() => document.body.classList.contains('http-banner-on')), false, '收起后页面布局还原');
    await page.evaluate(() => accessHintRefresh());
    assert.equal(await shown('#httpBanner'), false, '30 天内重新取判定也不出现');
    await page.evaluate(() => { localStorage.setItem(HTTP_BANNER_UNTIL_KEY, String(Date.now() - 1)); return accessHintRefresh(); });
    await until(page, () => !$('#httpBanner').hidden, null, '30 天过后提示条重新出现');
    await page.click('#httpBanner [data-act="ok"]');
    await page.click('#httpBanner [data-act="undo"]');
    assert.equal(await page.evaluate(() => localStorage.getItem(HTTP_BANNER_UNTIL_KEY)), null, '撤销清掉 30 天记录');
    assert.equal(await page.locator('#httpBanner [data-act="ok"]').count(), 1, '撤销后回到提醒本身');
    // 退出登录：顶部条收起；「知道了」只管顶部条，登录卡片照常提醒
    await page.evaluate(() => { localStorage.setItem(HTTP_BANNER_UNTIL_KEY, String(Date.now() + 86400000)); currentUser = null; $('#authScreen').hidden = false; });
    assert.equal(await shown('#httpBanner'), false);
    assert.equal(await shown('#authHint'), true);

    // ---- 指引弹窗：普通成员 ----
    await page.evaluate(() => { localStorage.removeItem(HTTP_BANNER_UNTIL_KEY); currentUser = { id: 'u1', role: 'user' }; $('#authScreen').hidden = true; });
    await until(page, () => !$('#httpBanner').hidden, null, '回到提醒');
    await page.click('#httpBanner [data-act="guide"]');
    await until(page, () => $('#accessGuideAdmins').textContent.includes('周可'), null, '成员版拿到管理员名字');
    assert.equal(await count('/api/access/guide'), 1, '打开弹窗才取指引数据');
    assert.equal(await shown('#accessGuideAdmin'), false);
    assert.equal(await shown('#accessGuideMember'), true);
    assert.equal(await page.locator('#accessGuideMemberIntro').innerText(), '你现在是通过未加密的公网连接访问简记的。加密需要管理员在服务器上配置，你自己这边做不了。');
    assert.equal(await page.locator('#accessGuideAdmins').innerText(), '周可、张三');
    const quote = '简记现在是 http 公网访问，麻烦按「账号与安全 → 访问加密」里的方法开启 https。';
    assert.equal(await page.locator('#accessGuideQuote').innerText(), quote);
    assert.equal(await page.locator('#accessGuideModal .modal').getAttribute('aria-labelledby'), 'accessGuideTitleMember');
    assert.equal(await shown('#accessGuideWrongMember'), true);
    await page.click('#btnAccessCopyQuote');
    assert.equal(await page.evaluate(() => window.copied), quote);
    assert.match(await page.locator('#toast').innerText(), /这句话已复制/);
    // 「识别错了」：按地址记下 → 提醒收起、弹窗关闭；设置页照常如实显示并注明
    await page.click('#accessGuideWrongMember [data-access-mute]');
    assert.equal(await shown('#accessGuideModal'), false);
    assert.deepEqual(await page.evaluate(() => accessHintMutedHosts(localStorage.getItem(HTTP_HINT_MUTED_KEY))), ['notes.example.com:8000']);
    assert.equal(await shown('#httpBanner'), false);
    assert.deepEqual(await section(), { title: '未加密的公网连接', sub: '地址 notes.example.com:8000 · 以 http 方式访问 · 建议开启加密 · 已设为不再提醒', tone: 'pending', btn: '查看加密方法' });
    await page.evaluate(() => { currentUser = null; $('#authScreen').hidden = false; });
    assert.equal(await shown('#authHint'), false, '识别错了：登录卡片的提醒也收起');
    // 换一个地址访问：名单只管点过的那个地址
    await page.evaluate(() => { window.__host = 'other.example.com'; return accessHintRefresh(); });
    assert.equal(await shown('#authHint'), true, '别的地址照常提醒');
    await page.evaluate(() => { window.__host = 'notes.example.com:8000'; return accessHintRefresh(); });
    assert.equal(await shown('#authHint'), false);

    // ---- 指引弹窗：管理员 ----
    await page.evaluate(() => { localStorage.removeItem(HTTP_HINT_MUTED_KEY); currentUser = { id: 'a1', role: 'admin' }; $('#authScreen').hidden = true; });
    const before = await count('/api/access/hint');
    await page.evaluate(() => { $('#userManageModal').hidden = false; acSwitchTab('security'); });
    assert.equal(await count('/api/access/hint'), before + 1, '打开设置（默认停在账号与安全）会重取判定');
    await page.evaluate(() => acSwitchTab('about'));
    assert.equal(await count('/api/access/hint'), before + 1, '别的页签不重取');
    await page.evaluate(() => acSwitchTab('security'));
    await page.click('#btnAccessGuide');
    await until(page, () => $('#accessGuideDeploy').textContent.includes('飞牛'), null, '管理员版拿到安装方式');
    assert.equal(await shown('#accessGuideMember'), false);
    assert.equal(await shown('#accessGuideAdmin'), true);
    assert.equal(await page.locator('#accessGuideModal .modal').getAttribute('aria-labelledby'), 'accessGuideTitle');
    assert.match(await page.locator('#accessGuideAdmin').innerText(), /最省事：出门在外时「回家」再访问[\s\S]*有域名：反向代理 \+ 免费证书[\s\S]*在用内网穿透：换成带 https 的隧道/);
    assert.match(await page.locator('#accessGuideDeploy').innerText(), /^飞牛：在飞牛的「应用中心」装一个反向代理应用.*不是 127\.0\.0\.1。$/);
    assert.match(await page.locator('#accessGuideAdmin').innerText(), /活跃会话.*重启简记才生效/, '拿不准填什么有自助办法');
    assert.equal(await page.locator('#btnAccessDoc').getAttribute('target'), '_blank');
    await page.click('#btnAccessCopyAddr');
    assert.equal(await page.evaluate(() => window.copied), await page.evaluate(() => location.origin));
    await page.evaluate(() => { window.__failCopy = true; });
    await page.click('#btnAccessCopyAddr');
    assert.match(await page.locator('#toast').innerText(), /复制失败/);
    await page.evaluate(() => { window.__failCopy = false; });
    for (const [platform, needle, banned] of [
      ['windows', /Windows 版.*127\.0\.0\.1/, null], ['linux', /Linux.*127\.0\.0\.1/, null],
      ['docker', /^Docker 部署.*不是 127\.0\.0\.1。$/, null], ['fnos', /^飞牛：.*不是 127\.0\.0\.1。$/, null],
      ['unknown', /装好反向代理即可/, /127\.0\.0\.1/], [undefined, /装好反向代理即可/, /127\.0\.0\.1/],
    ]) {
      const text = await page.evaluate((p) => { accessGuideRender('plain', { serverPlatform: p }); return $('#accessGuideDeploy').textContent; }, platform);
      assert.match(text, needle, `安装方式 ${platform}`);
      if (banned) assert.doesNotMatch(text, banned);
    }
    for (const [state, intro, wrong] of [
      ['plain', /地址在公网上，但连接没有加密/, true], ['lan', /本机或局域网里访问[\s\S]*想出门在外也能安全地打开/, false],
      ['https', /加密访问的，不需要再设置/, false], [null, /暂时没能判断/, false],
    ]) {
      await page.evaluate((s) => accessGuideRender(s, { serverPlatform: 'docker' }), state);
      assert.match(await page.locator('#accessGuideIntro').innerText(), intro);
      assert.equal(await shown('#accessGuideWrong'), wrong, `「识别错了」只在要提醒的状态出现（${state}）`);
    }
    // 访问源进 HTML 前转义
    const injectedHtml = await page.evaluate(() => accessGuideIntro('plain', '<img src=x onerror=alert(1)>', true));
    assert.ok(!/<img/.test(injectedHtml) && injectedHtml.includes('&lt;img'), '访问源被转义');
    await page.evaluate(() => { currentUser = { id: 'u1', role: 'user' }; accessGuideRender('plain', { admins: ['<img src=x onerror=alert(1)>', '', 42, null] }); });
    assert.equal(await page.locator('#accessGuideAdmins').innerText(), '<img src=x onerror=alert(1)>', '管理员名字只当文字');
    assert.equal(await page.locator('#accessGuideAdmins img').count(), 0);
    await page.evaluate(() => accessGuideRender('plain', { admins: [] }));
    assert.equal(await page.locator('#accessGuideAdmins').innerText(), '管理员', '没拿到管理员名字时的兜底称呼');
    for (const [state, quoteText, ask, wrong] of [
      ['lan', '简记目前只能在局域网里用，麻烦按「账号与安全 → 访问加密」里的方法开启 https，出门在外也能安全访问。', true, false],
      ['https', null, false, false], [null, null, false, false],
    ]) {
      await page.evaluate((s) => accessGuideRender(s, { serverPlatform: 'docker' }), state);
      assert.equal(await shown('#accessGuideMemberAsk'), ask, `成员版 ${state}：要不要找管理员`);
      assert.equal(await shown('#accessGuideWrongMember'), wrong);
      if (quoteText) assert.equal(await page.locator('#accessGuideQuote').innerText(), quoteText);
    }
    // 指引数据取不到（接口失败）：弹窗照常能开，退回通用说法，不抛错
    await page.evaluate(() => { window.__guideFail = true; $('#accessGuideModal').hidden = true; });
    await page.click('#btnAccessGuide');
    await until(page, () => !$('#accessGuideModal').hidden, null, '接口失败时弹窗仍能打开');
    await page.waitForTimeout(200);
    assert.equal(await page.locator('#accessGuideAdmins').innerText(), '管理员');
    await page.evaluate(() => { window.__guideFail = false; });
    // 关闭：按钮 / 点遮罩；关后焦点回到打开它的按钮
    await page.click('#btnAccessGuideClose');
    assert.equal(await shown('#accessGuideModal'), false);
    assert.equal(await page.evaluate(() => accessGuideClose()), false, '本来就没开');
    await page.click('#btnAccessGuide');
    await page.mouse.click(5, 5);
    assert.equal(await shown('#accessGuideModal'), false, '点遮罩关闭');
    await page.click('#btnAccessGuide');
    await page.click('#btnAccessGuideClose');
    assert.equal(await page.evaluate(() => document.activeElement && document.activeElement.id), 'btnAccessGuide', '关闭后焦点回到打开它的按钮');

    // ---- 其余两态与「判断不出来」：一律不提醒，设置页如实显示 ----
    await page.evaluate(() => { $('#userManageModal').hidden = true; localStorage.removeItem(HTTP_HINT_MUTED_KEY); });
    const unknown = { title: '未能判断当前连接', sub: '暂时拿不到判定结果，请关闭设置后重新打开', tone: '', btn: '查看加密方法' };
    const cases = [  // [返回的 state, 接口是否失败, 期望的设置页文案]
      ['lan', false, { title: '局域网内访问', sub: '地址 notes.example.com:8000 · 未加密，仅限家里或办公室网络内使用', tone: '', btn: '了解怎么在外安全访问' }],
      ['https', false, { title: '已加密', sub: '地址 notes.example.com:8000 · 以 https 方式访问', tone: 'synced', btn: '查看加密方法' }],
      ['weird', false, unknown], ['plain', true, unknown], [undefined, false, unknown],
    ];
    for (const [state, fail, want] of cases) {
      await page.evaluate(([s, f]) => { window.__hintFail = f; __hint = { ok: true, state: s }; return accessHintRefresh(); }, [state, fail]);
      assert.deepEqual(await section(), want, `state=${state} 接口失败=${fail}`);
      assert.equal(await shown('#httpBanner'), false, `state=${state} 接口失败=${fail}`);
      await page.evaluate(() => { currentUser = null; $('#authScreen').hidden = false; });
      assert.equal(await shown('#authHint'), false, `state=${state} 接口失败=${fail}`);
      await page.evaluate(() => { currentUser = { id: 'u1', role: 'user' }; $('#authScreen').hidden = true; });
    }
  });
}

main().then(() => console.log('ACCESS_HINT_TESTS_OK'));
