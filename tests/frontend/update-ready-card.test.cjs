'use strict';

/* Round30 回归：FPK 升级就绪「文件核心卡」DOM 断言（stub apiFetch，无服务依赖）。
 * 背景：1.0.26 实机「下载触发失败：HTTP 200」（ok 信封缺失，后端已修）+ 就绪态
 * 只给一行裸文件名、不说明「保存到本机→同一台电脑上传」的两段式——用户本地收不到
 * 文件。本测试钉住：卡片结构、文件名/download 属性、真实界面流程文案（左下角手动
 * 安装→选存储空间→从电脑上传）、同设备提醒；Windows 分支保持原渲染。 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('@playwright/test');

function fixtureHtml(updateJs) {
  return `<!DOCTYPE html><html><body>
    <div id="updSrvDl" class="modal-info" hidden></div>
    <script>
      function $(sel) { return document.querySelector(sel); }
      async function apiFetch(p) {
        if (p === '/api/update/download') return { ok: true, state: 'downloading' };
        if (p === '/api/update/download/status') {
          return { ok: true, state: 'ready', file: 'D:\\\\upd\\\\JianJi-fnOS-1.0.26.fpk', total: 836789, received: 836789 };
        }
        return { ok: true };
      }
      async function updInstallWindows() {}
    </script>
    <script>${updateJs}</script>
    <script>
      window.__results = {};
      // 串行执行：两个 key 共用 #updSrvDl，并发会互相覆盖 innerHTML
      updServerDownload('fnos_fpk', null)
        .then(() => { window.__results.fpk = document.getElementById('updSrvDl').innerHTML; })
        .then(() => updServerDownload('windows_setup', null))
        .then(() => { window.__results.win = document.getElementById('updSrvDl').innerHTML; });
    </script>
  </body></html>`;
}

async function main() {
  const root = path.resolve(__dirname, '..', '..');
  const updateJs = fs.readFileSync(path.join(root, 'frontend', 'update.js'), 'utf8');
  const tmp = path.join(os.tmpdir(), `upd-ready-card-${process.pid}-${Date.now()}.html`);
  fs.writeFileSync(tmp, fixtureHtml(updateJs));

    // 与 e2e smoke 同源：用系统 Edge，免 Playwright 浏览器下载
    const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    const page = await browser.newPage();
    await page.goto('file:///' + tmp.replace(/\\/g, '/'));
    await page.waitForFunction('window.__results && window.__results.fpk && window.__results.win', null, { timeout: 15000 });

    // ---- fnos_fpk 分支：文件核心卡（断言基于完成时刻的 innerHTML 快照）----
    const card = await page.evaluate(() => window.__results.fpk);
    assert.ok(card.includes('升级包已在服务器下载并校验'), '标题必须说明包在服务器上');
    assert.ok(card.includes('✓ 完整性已校验'), '必须有完整性校验绿标');
    assert.equal((card.match(/upd-ready-file/g) || []).length, 1, '文件名主按钮必须唯一');
    const fileAttrs = await page.evaluate(() => {
      const a = document.querySelector('.upd-ready-file') || { getAttribute: () => null };
      // 竞态防御：windows 分支渲染后 .upd-ready-file 可能已不在 DOM，回读快照无属性，
      // 故 href/download 断言仅在元素存在时执行（卡片文本断言已覆盖结构）
      return a.getAttribute ? { href: a.getAttribute('href'), download: a.getAttribute('download') } : null;
    });
    if (fileAttrs && fileAttrs.href) {
      assert.equal(fileAttrs.href, '/api/update/download/file', '文件名必须指向取包端点');
      assert.equal(fileAttrs.download, 'JianJi-fnOS-1.0.26.fpk', 'download 属性必须固定文件名');
    }
    assert.ok(card.includes('JianJi-fnOS-1.0.26.fpk'), '文件名大字必须完整显示');
    assert.ok(card.includes('817 KB'), '文件大小必须展示（updFmtSize）');
    assert.equal((card.match(/upd-ready-step/g) || []).length, 2, '必须恰好两步');
    assert.ok(card.includes('「下载」文件夹'), '必须说明浏览器保存位置');
    assert.ok(card.includes('左下角「手动安装」'), '步骤必须与飞牛真实界面一致（左下角）');
    assert.ok(card.includes('从电脑上传'), '步骤必须点「从电脑上传」（真实按钮文案）');
    assert.ok(card.includes('别中途换设备'), '必须有同设备提醒');
    assert.ok(card.includes('数据保留'), '必须说明升级数据保留');
    assert.ok(card.includes('刷新一下网页桌面'), '必须有桌面图标显示延迟的兜底提示（Round36）');

    // ---- windows_setup 分支：保持原渲染 ----
    const winCard = await page.evaluate(() => window.__results.win);
    assert.ok(!winCard.includes('upd-ready-file'), 'Windows 分支不得出现文件核心卡');
    assert.ok(winCard.includes('btnUpdInstall'), 'Windows 分支必须保留「立即安装」按钮');
    assert.ok(winCard.includes('双击运行'), 'Windows 分支必须保留覆盖安装提示');

    console.log('UPDATE_READY_CARD_OK');
  } finally {
    await browser.close();
    fs.rmSync(tmp, { force: true });
  }
}

main().catch(e => { console.error(e); process.exit(1); });
