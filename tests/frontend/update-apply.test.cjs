'use strict';

// Round66 前端守卫：Docker 部署「一键更新」——按钮出现条件（applySupported + 管理员）、
// 点击触发、进行中禁连点、成功/失败/恢复态视图、applySupported 缺省回退手动命令卡（向后兼容）。

const assert = require('node:assert/strict');
const { fe, buildPage, withPage } = require('./_fixture.cjs');

async function main() {
  assert.ok(fe('sw.js').includes("'/update-apply.js'"), 'sw.js 必须预缓存 /update-apply.js');
  assert.ok(fe('index.html').includes('<script src="update-apply.js"></script>'), 'index.html 必须挂载 update-apply.js');
  assert.ok(fe('update-apply.js').split(/\r?\n/).length <= 300, 'update-apply.js 必须不超过 300 行');

  const html = buildPage({
    load: ['shared.js', 'update-docker.js', 'update-apply.js', 'update-safety.js', 'update.js'], // UPD_RELEASES_URL 自 Round67 起定义在 shared.js
    init: `
      var currentUser = { id:'a', role:'admin' };
      var sample = { ok:true, current:'1.0.47', latest:'9.9.9', updateAvailable:true,
        notes:'新版说明', publishedAt:'2026-12-14T10:00:00Z', serverPlatform:'docker',
        applySupported:true, files:{} };
      window.__applyResp = { ok:true, state:'running', target:'9.9.9', stage:'pull', detail:'' };
      window.__applyStatus = { ok:true, state:'idle' };
      window.__healthVer = '1.0.47';
      window.UPD_APPLY_POLL_MS_OVERRIDE = 40;
      var __respond = rec => {
        if (rec.path.startsWith('/api/update/check')) return sample;
        if (rec.path === '/api/update/apply') { window.__applies = (window.__applies||0)+1; return window.__applyResp; }
        if (rec.path === '/api/update/apply/status') return window.__applyStatus;
        if (rec.path === '/api/health') return { ok:true, appVersion: window.__healthVer };
        return { ok:true };
      };
      async function copyText(text) { window.copied=text; return true; }
    `,
  });

  await withPage(html, 'update-apply', async page => {
    await page.evaluate(async () => {
      $('#userManageModal').hidden = $('#acAbout').hidden = false;
      $('#acSecurity').hidden = true;
      localStorage.setItem(UPD_LAST_CHECK_KEY, String(Date.now()));
      await updOnTabShown();
    });
    const text = () => page.locator('#updBody').innerText();

    // ① 一键卡出现：按钮、安全卡槽位、details 手动退路
    assert.ok(await page.locator('[data-upd-apply]').isVisible());
    assert.match(await page.locator('[data-upd-apply]').textContent(), /立即更新到 9\.9\.9/);
    assert.ok(await page.locator('#updSafetySlot .upd-safety').isVisible(), '安全说明必须落在卡内槽位');
    assert.ok(await page.locator('.upd-deploy details.manu summary').isVisible());
    for (const [width, theme] of [[1280, 'light'], [360, 'dark']]) {
      await page.setViewportSize({ width, height: 800 });
      await page.evaluate(t => { document.documentElement.dataset.theme = t; }, theme);
      assert.ok(await page.evaluate(() => ['#acAbout', '.upd-deploy'].every(s => $(s).scrollWidth <= $(s).clientWidth + 1)), '一键卡不横溢');
    }

    // ② 点击 → 触发 POST + 进行中（按钮禁用、进度条、无二次弹窗）
    await page.click('[data-upd-apply]');
    await page.waitForSelector('.upd-progress.indet');
    assert.equal(await page.evaluate(() => window.__applies), 1);
    assert.equal(await page.locator('[data-upd-apply]').count(), 0, '进行中不给可点的按钮（防连点）');

    // ③ 健康版本追上目标 → 完成视图
    await page.evaluate(() => { window.__healthVer = '9.9.9'; });
    await page.waitForSelector('.upd-ok-tag');
    assert.match(await text(), /已更新到 9\.9\.9/);

    // ④ 失败态：重试按钮 + 手动命令退路；重试再发一次 POST
    await page.evaluate(() => updRender(sample));
    await page.evaluate(() => {
      window.__applyResp = { ok:true, state:'running', target:'9.9.9', stage:'pull' };
      window.__applyStatus = { ok:true, state:'failed', detail:'拉取超时（网络不可达）', updatedAt: Math.floor(Date.now()/1000) };
    });
    await page.click('[data-upd-apply]');
    await page.waitForSelector('.upd-apply-note.warn');
    assert.match(await text(), /已自动回滚/);
    assert.match(await text(), /拉取超时/);
    assert.ok(await page.locator('[data-upd-apply]').isVisible(), '失败给重试按钮');
    assert.ok(await page.locator('.upd-cmd').isVisible(), '失败态给手动命令退路');
    await page.click('[data-upd-apply]');
    assert.equal(await page.evaluate(() => window.__applies), 3, '重试按钮重新发起触发（②首点 1 + ④复现 2 + 重试 3）');

    // ⑤ 恢复态：面板重渲染时按共享状态文件的 done 呈现完成视图（后台跑完没人看的场景）
    await page.evaluate(() => {
      window.__applyStatus = { ok:true, state:'done', target:'9.9.9', updatedAt: Math.floor(Date.now()/1000) };
      updRender(sample);
    });
    await page.waitForSelector('.upd-ok-tag');
    assert.match(await text(), /已更新到 9\.9\.9/);

    // ⑥ applySupported 缺省（老部署文件）→ 原样手动命令卡，无一键按钮（向后兼容）
    await page.evaluate(() => updRender({ ...sample, applySupported: undefined }));
    assert.equal(await page.locator('[data-upd-apply]').count(), 0);
    assert.match(await text(), /在服务器上升级/);
    assert.ok(await page.locator('[data-upd-copy]').isVisible());

    // ⑦ 普通成员：不给一键按钮，提示由管理员升级（现状口径不变）
    await page.evaluate(async () => {
      currentUser = { id:'u', role:'user' };
      window.__applyStatus = { ok:true, state:'idle' };
      await updOnTabShown();
    });
    assert.equal(await page.locator('[data-upd-apply]').count(), 0);
    assert.match(await text(), /管理员/);
  });
}

main().then(() => console.log('UPDATE_APPLY_OK')).catch(e => { console.error(e); process.exitCode = 1; });
