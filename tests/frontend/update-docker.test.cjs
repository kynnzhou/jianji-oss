'use strict';

// 真实设置中心和脚本加载顺序，接口只记账，不触发真实下载或安装。
const assert = require('node:assert/strict');
const { fe, buildPage, withPage } = require('./_fixture.cjs');

async function main() {
  assert.ok(fe('sw.js').includes("'/update-docker.js'"));
  const html = buildPage({
    load: ['shared.js', 'update-docker.js', 'update.js'], // UPD_RELEASES_URL 自 Round67 起定义在 shared.js
    init: `
      var currentUser = { id:'a', role:'admin' };
      var sample = { ok:true, current:'1.0.40', latest:'9.9.9', updateAvailable:true,
        notes:'新版说明', publishedAt:'2026-12-14T10:00:00Z', serverPlatform:'docker',
        files:{ windows_setup:{urls:['w']}, fnos_fpk:{urls:['f']} } };
      var __respond = rec => rec.path.startsWith('/api/update/check') ? sample : {ok:true};
      async function copyText(text) { window.copied=text; return !window.failCopy; }
    `,
  });
  await withPage(html, 'update-deploy', async page => {
    await page.evaluate(async () => {
      $('#userManageModal').hidden = $('#acAbout').hidden = false;
      $('#acSecurity').hidden = true;
      updSetAutoInstall(true);
      localStorage.setItem(UPD_LAST_CHECK_KEY, String(Date.now()));
      await updOnTabShown(); // 启动静默检查过但面板还没填充
    });
    const text = () => page.locator('#updBody').innerText();
    const downloads = () => page.evaluate(() => __calls.filter(c => c.path === '/api/update/download').map(c => c.body.key));
    const command = 'docker compose pull && docker compose up -d';
    assert.equal(await page.locator('.upd-cmd').textContent(), command);
    assert.match(await text(), /新版说明[\s\S]*2026-12-14/);
    for (const [width, theme] of [[1280, 'light'], [360, 'dark']]) {
      await page.setViewportSize({ width, height: 800 });
      await page.evaluate(t => { document.documentElement.dataset.theme = t; }, theme);
      assert.ok(await page.locator('[data-upd-copy]').isVisible());
      assert.ok(await page.evaluate(() => ['.settings-content','#acAbout','.upd-cmd'].every(s => $(s).scrollWidth <= $(s).clientWidth + 1)), '命令和面板不横溢');
    }
    await page.click('[data-upd-copy]');
    assert.equal(await page.evaluate(() => window.copied), command);
    assert.match(await text(), /已复制/);
    await page.evaluate(() => { window.failCopy = true; });
    await page.click('[data-upd-copy]');
    assert.match(await text(), /手动复制/);
    await page.evaluate(async () => { currentUser = { id:'u',role:'user' }; await updOnTabShown(); });
    assert.match(await text(), /管理员/);
    assert.doesNotMatch(await text(), /docker compose/);
    for (const role of ['user', 'admin']) {
      for (const platform of ['docker', 'linux', 'unknown', 'store']) {
        await page.evaluate(([role, platform]) => {
          currentUser = {id:role, role};
          updRender(platform === 'store' ? {...sample, serverPlatform:'fnos', updateChannel:'store'} : {...sample, serverPlatform:platform});
        }, [role, platform]);
        assert.equal(await page.locator('#updAutoInstallChk,[data-upd-key]').count(), 0);
        assert.equal(await page.locator('#updVerifyHint').isVisible(), false);
        assert.doesNotMatch(await text(), /SHA-256/);
        if (platform === 'linux') assert.match(await text(), /更新代码后重启.*打开发布页/);
        if (platform === 'store') assert.doesNotMatch(await page.locator('#updBadge').textContent(), /可更新|已是最新/);
      }
    }
    assert.deepEqual(await downloads(), []);
    for (const [platform, key] of [['fnos','fnos_fpk'], ['windows','windows_setup']]) {
      await page.evaluate(([platform, key]) => {
        __calls.length = 0;
        const files = {...sample.files};
        delete files[key];
        updRender({...sample, serverPlatform:platform, files});
      }, [platform, key]);
      assert.deepEqual(await downloads(), [], '缺本平台产物不自动下载别的平台');
      await page.evaluate(p => updRender({...sample, serverPlatform:p}), platform);
      assert.deepEqual(await downloads(), [key]);
      assert.equal(await page.locator('[data-upd-key].primary').getAttribute('data-upd-key'), key);
      assert.ok(await page.locator('#updVerifyHint').isVisible());
      await page.uncheck('#updAutoInstallChk');
      await page.check('#updAutoInstallChk');
      assert.deepEqual(await downloads(), [key, key]);
      await page.evaluate(p => updRender({...sample, serverPlatform:p}), platform);
      assert.deepEqual(await downloads(), [key, key], '重复渲染不重复自动下载');
    }
    await page.evaluate(() => updRender({...sample, updateAvailable:false}));
    assert.match(await text(), /已是最新/);
    assert.equal(await page.locator('#updVerifyHint').isVisible(), false);
    await page.evaluate(() => updRender({...sample, ok:false, error:'测试断网'}));
    assert.match(await text(), /测试断网/);

    // ---- Round58：商店渠道指引卡（更新由飞牛应用中心托管，角色分视角，不给下载入口）----
    await page.evaluate(() => updRender({...sample, serverPlatform:'fnos', updateChannel:'store'}));
    assert.match(await text(), /飞牛应用中心版/);
    assert.match(await text(), /在飞牛应用中心查看更新/);
    assert.match(await text(), /无需下载或上传安装包/);
    assert.equal(await page.locator('[data-upd-key],[data-upd-apply],[data-upd-copy]').count(), 0, '商店渠道不给任何下载/更新入口');
    await page.evaluate(() => {
      currentUser = { id:'u', role:'user' };
      updRender({...sample, serverPlatform:'fnos', updateChannel:'store'});
    });
    assert.match(await text(), /简记由管理员在飞牛应用中心升级/);
    assert.doesNotMatch(await text(), /应用中心」，找到/);
  });
}

main().then(() => console.log('UPDATE_DEPLOY_OK')).catch(e => { console.error(e); process.exitCode = 1; });
