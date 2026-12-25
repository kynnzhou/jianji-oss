'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..', '..');
const FE = path.join(ROOT, 'frontend');
const fe = (f) => fs.readFileSync(path.join(FE, f), 'utf8');

function makeCard() {
  return {
    hidden: true,
    _html: '',
    onclick: null,
    set innerHTML(v) { this._html = String(v); },
    get innerHTML() { return this._html; },
  };
}

function loadModule(ctxExtra) {
  const card = makeCard();
  const calls = [];
  const downloads = [];
  const ctx = Object.assign({
    document: { getElementById: (id) => (id === 'instanceBackupCard' ? card : null) },
    currentUser: { id: 'u1', name: 'admin', role: 'admin' },
    usersCache: [{ id: 'u1', role: 'admin' }],
    isAdminUser: (u) => !!(u && u.role === 'admin'),
    esc: (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])),
    downloadBlob: (blob, name) => downloads.push({ blob, name }),
    API_BASE: '',
    fetch: async (url, opts) => {
      calls.push({ url, opts });
      return { ok: true, blob: async () => ({ size: 128 }) };
    },
    apiFetch: async (url, opts) => {
      calls.push({ url, opts });
      if (url === '/api/admin/instance-backups') {
        return {
          ok: true, dir: '/var/lib/jianji/instance-backups', layout: 'docker', appVersion: '1.0.49', schemaVersion: 3,
          records: [
            { archive: '/var/lib/jianji/instance-backups/jianji-20261220T010203000000Z-' + 'a'.repeat(32) + '.zip', valid: true, compatible: true, sourceLayout: 'docker', appVersion: '1.0.49', schemaVersion: 3, noteCount: 12, attachmentCount: 3, attachmentBytes: 2097152, hasConfig: true, hasHostPort: false, sha256: 'b'.repeat(64), warnings: [] },
          ],
        };
      }
      if (url.endsWith('/restore-plan')) {
        return { ok: true, record: { archive: 'x.zip' }, commands: { native: 'python tools/instance_backup.py restore a --target b', docker: 'python tools/instance_backup.py restore a --target b --layout docker', fnos: 'python tools/instance_backup.py restore a --target b --layout fnos' }, note: '不覆盖当前实例' };
      }
      if (url.endsWith('/rotate')) {
        return { ok: true, applied: !!(opts && opts.body && opts.body.apply), keep: 3, skipped: 0, candidates: ['old.zip'] };
      }
      if (url.endsWith('/verify')) {
        return { ok: true, record: { archive: 'jianji-20261220T010203000000Z-' + 'a'.repeat(32) + '.zip', valid: true, compatible: true, sourceLayout: 'docker', appVersion: '1.0.49', schemaVersion: 3, noteCount: 12, attachmentCount: 3, attachmentBytes: 2097152, hasConfig: true, sha256: 'b'.repeat(64), warnings: [] } };
      }
      return { ok: true };
    },
  }, ctxExtra || {});
  vm.createContext(ctx);
  vm.runInContext(fe('instance-backup.js'), ctx, { filename: 'frontend/instance-backup.js' });
  return { ctx, card, calls, downloads };
}

test('接线、SW 预缓存与 300 行上限守卫（Round61 实例备份）', () => {
  const index = require('./_fixture.cjs').settingsMarkup();
  const sw = fe('sw.js');
  const users = fe('users.js');
  const css = fe('style.css');
  const src = fe('instance-backup.js');
  assert.ok(index.includes('id="instanceBackupCard"'), 'index.html 必须包含 #instanceBackupCard');
  assert.ok(index.includes('<script src="instance-backup.js"></script>'), 'index.html 必须挂载 instance-backup.js');
  assert.ok(sw.includes("'/instance-backup.js'"), 'sw.js 必须预缓存 /instance-backup.js');
  assert.ok(sw.includes('jianji-static-v100'), 'sw.js 缓存版本必须升至 v95');
  assert.ok(users.includes('loadInstanceBackups()'), 'users.js acSwitchTab(data) 必须驱动 loadInstanceBackups()');
  assert.ok(users.includes('clearInstanceBackupsUi()'), 'users.js 登出必须清理 clearInstanceBackupsUi()');
  assert.ok(css.includes('.ib-record'), 'style.css 必须包含 Round61 实例备份样式');
  assert.ok(src.split(/\r?\n/).length <= 300, 'instance-backup.js 不得超过 300 行');
});

test('管理员视图渲染、隔离恢复命令、轮转预览与普通成员隐藏', async () => {
  const { ctx, card, calls } = loadModule();
  await ctx.loadInstanceBackups();
  assert.equal(card.hidden, false);
  assert.ok(card.innerHTML.includes('立即创建备份'));
  assert.ok(card.innerHTML.includes('jianji-20261220T010203000000Z-'));
  assert.equal(typeof card.onclick, 'function');

  await card.onclick({ target: { closest: () => ({ dataset: { ib: 'plan', idx: '0' } }) } });
  assert.ok(card.innerHTML.includes('--layout docker'));
  assert.ok(card.innerHTML.includes('不覆盖当前实例'));

  await card.onclick({ target: { closest: () => ({ dataset: { ib: 'rotate-preview' } }) } });
  assert.ok(card.innerHTML.includes('确认清理这 1 份'));

  // 切换到普通成员后立即隐藏并清空 DOM
  ctx.currentUser = { id: 'u2', name: 'member', role: 'user' };
  ctx.clearInstanceBackupsUi();
  await ctx.loadInstanceBackups();
  assert.equal(card.hidden, true);
  assert.equal(card.innerHTML, '');
  assert.ok(calls.length >= 3);
});
