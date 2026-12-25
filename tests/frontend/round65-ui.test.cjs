'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..', '..');
const FE = path.join(ROOT, 'frontend');
const fe = (f) => fs.readFileSync(path.join(FE, f), 'utf8');

test('Round65 4 项新增 UI 接线、SW v94 预缓存与 300 行上限守卫', () => {
  const index = require('./_fixture.cjs').settingsMarkup();
  const sw = fe('sw.js');
  const users = fe('users.js');
  const css = fe('style.css');
  const panels = fe('events-panels.js');
  const eff = fe('efficiency.js');
  const events = fe('events.js');

  assert.ok(index.includes('<script src="chat-history.js"></script>'), 'index.html 必须挂载 chat-history.js');
  assert.ok(index.includes('<script src="mcp-tools-admin.js"></script>'), 'index.html 必须挂载 mcp-tools-admin.js');
  assert.ok(sw.includes("'/chat-history.js'") && sw.includes("'/mcp-tools-admin.js'"), 'sw.js 必须预缓存两个新模块');
  assert.ok(sw.includes('jianji-static-v100'), 'sw.js 必须升至 v95');
  assert.ok(users.includes('loadMcpAdminTools()'), 'users.js 切换 dev 页签驱动 loadMcpAdminTools()');
  assert.ok(users.includes('clearMcpAdminToolsUi()') && users.includes('resetConvModalUi()'), '登出清理 MCP 开关与对话搜索态');
  assert.ok(index.includes('id="convSearch"') && index.includes('data-conv-filter="archived"'), '历史会话搜索与已归档切换');
  assert.ok(index.includes('id="mcpAdminTools"'), '管理员 MCP 工具开关容器');
  assert.ok(index.includes('id="btnPunctToEn"') && index.includes('id="btnPunctToZh"'), '编辑器更多菜单标点转换入口');
  assert.ok(index.includes('id="dropMdModal"') && index.includes('data-drop-md-act="new"'), '拖入 .md 自选处理弹窗');
  assert.ok(panels.includes('convertEditorPunctuation('), 'events-panels.js 委托标点转换点击');
  assert.ok(eff.includes("convertEditorPunctuation('to-en')") && eff.includes("convertEditorPunctuation('to-zh')"), '命令面板 Ctrl+P 包含标点转换');
  assert.ok(events.includes('closeDropMdModal()'), 'Esc 两级取消链包含 dropMdModal');
  assert.ok(css.includes('.mcp-tool-grid') && css.includes('.drop-md-choice') && css.includes('.conv-item'), 'style.css 样式就绪');

  for (const file of ['chat-history.js', 'mcp-tools-admin.js', 'events-editfmt.js', 'note-uploads.js', 'events-panels.js']) {
    const lines = fe(file).split(/\r?\n/).length;
    assert.ok(lines <= 300, `${file} 不得超过 300 行（当前 ${lines}）`);
  }
});

test('chat-history.js 搜索、归档切换与还原流程', async () => {
  const els = {
    convModal: { hidden: true, addEventListener() {} },
    convSearch: { value: '', focus() {}, addEventListener() {} },
    convList: { _html: '', set innerHTML(v) { this._html = v; }, get innerHTML() { return this._html; }, querySelectorAll() { return []; } },
  };
  const calls = [];
  const ctx = {
    URLSearchParams, setTimeout, clearTimeout,
    document: {
      getElementById: (id) => els[id] || null,
      querySelectorAll: () => [],
    },
    esc: (s) => String(s || ''),
    fmtDateTime: (t) => String(t),
    toast: () => {},
    uiConfirm: async () => true,
    loadConversation: () => {},
    currentConvId: null,
    apiFetch: async (url, opts) => {
      calls.push({ url, opts });
      if (url.startsWith('/api/ai/conversations?')) {
        return { ok: true, items: [{ id: 'c1', title: '季度复盘', count: 4, updatedAt: 1000, archived: url.includes('archived=1') }] };
      }
      return { ok: true };
    },
  };
  vm.createContext(ctx);
  vm.runInContext(fe('chat-history.js'), ctx, { filename: 'frontend/chat-history.js' });

  await ctx.openConvModal();
  assert.equal(els.convModal.hidden, false);
  assert.ok(calls[0].url.includes('archived=0'));
  assert.ok(els.convList.innerHTML.includes('季度复盘'));
  assert.ok(els.convList.innerHTML.includes('data-conv-archive="c1"'));

  els.convSearch.value = '飞牛';
  await ctx._convFetchList();
  assert.ok(calls[1].url.includes('q=%E9%A3%9E%E7%89%9B'));

  await ctx._convToggleArchive('c1', true);
  assert.ok(calls.some((c) => c.url === '/api/ai/conversations/c1' && c.opts.method === 'PATCH' && c.opts.body.archived === true));
});

test('mcp-tools-admin.js 管理员逐个开关与普通成员隐藏', async () => {
  const box = { hidden: true, _html: '', onclick: null, set innerHTML(v) { this._html = v; }, get innerHTML() { return this._html; } };
  const puts = [];
  let disabled = ['delete_note'];
  const ctx = {
    document: { getElementById: (id) => (id === 'mcpAdminTools' ? box : null) },
    currentUser: { id: 'u1', role: 'admin' },
    usersCache: [{ id: 'u1', role: 'admin' }],
    isAdminUser: (u) => !!(u && u.role === 'admin'),
    esc: (s) => String(s || ''),
    apiFetch: async (url, opts) => {
      if (!opts || opts.method !== 'PUT') {
        return {
          ok: true, disabled: disabled.slice(),
          items: [
            { name: 'search_notes', isWrite: false, enabled: !disabled.includes('search_notes'), description: '全文搜索' },
            { name: 'delete_note', isWrite: true, enabled: !disabled.includes('delete_note'), description: '移入回收站' },
          ],
        };
      }
      disabled = opts.body.disabled.slice();
      puts.push(disabled);
      return { ok: true, disabled: disabled.slice() };
    },
  };
  vm.createContext(ctx);
  vm.runInContext(fe('mcp-tools-admin.js'), ctx, { filename: 'frontend/mcp-tools-admin.js' });

  await ctx.loadMcpAdminTools();
  assert.equal(box.hidden, false);
  assert.ok(box.innerHTML.includes('已启用 1 / 2'));
  assert.ok(box.innerHTML.includes('只读工具（1 个'));
  assert.ok(box.innerHTML.includes('写入工具（1 个'));

  await box.onclick({ target: { closest: () => ({ dataset: { mcpReset: '1' } }) } });
  assert.deepEqual(Array.from(puts[0]), []);
  assert.ok(box.innerHTML.includes('已启用 2 / 2'));

  ctx.currentUser = { id: 'u2', role: 'user' };
  ctx.clearMcpAdminToolsUi();
  await ctx.loadMcpAdminTools();
  assert.equal(box.hidden, true);
  assert.equal(box.innerHTML, '');
});

test('convertEditorPunctuation 与 note-uploads.js 拖入 .md 三去向', async () => {
  const toasts = [];
  let docText = '你好，世界！`code，ok` v1.0.49';
  let replaced = null;
  const modal = { hidden: true, addEventListener() {} };
  const titleEl = { textContent: '' };
  const metaEl = { textContent: '' };
  const remEl = { checked: false };
  const storage = {};
  const ctx = {
    localStorage: { getItem: (k) => storage[k] || null, setItem: (k, v) => { storage[k] = v; }, removeItem: (k) => { delete storage[k]; } },
    document: { getElementById: (id) => ({ dropMdModal: modal, dropMdTitle: titleEl, dropMdMeta: metaEl, dropMdRemember: remEl }[id] || null) },
    toast: (m) => toasts.push(m),
    JJEd: {
      has: () => true,
      getText: () => docText,
      getSel: () => ({ start: 0, end: 6 }),
      replaceRange: (s, e, txt) => { replaced = { s, e, txt }; docText = docText.slice(0, s) + txt + docText.slice(e); },
    },
    handleEditorDocChange: () => {},
    currentNote: () => ({ id: 'n1', title: '测试' }),
    UPLOAD_MAX: 10 * 1024 * 1024,
    FileReader: class {
      readAsText() { this.result = '# 导入标题\n正文内容'; this.onload(); }
    },
  };
  vm.createContext(ctx);
  vm.runInContext(fe('punctuation.js'), ctx, { filename: 'frontend/punctuation.js' });
  vm.runInContext(fe('events-editfmt.js'), ctx, { filename: 'frontend/events-editfmt.js' });
  vm.runInContext(fe('note-uploads.js'), ctx, { filename: 'frontend/note-uploads.js' });

  // 仅转换前 6 字选区「你好，世界！」，行内代码与版本号不受影响
  ctx.convertEditorPunctuation('to-en');
  assert.equal(replaced.txt, '你好,世界!');
  assert.ok(docText.includes('`code，ok` v1.0.49'));

  // 拖入 .md 文件弹窗 + 插入正文 + 记住选择
  ctx.handleDroppedFiles([{ name: '复盘.md', size: 2048 }]);
  assert.equal(modal.hidden, false);
  assert.ok(titleEl.textContent.includes('复盘.md'));
  remEl.checked = true;
  ctx._dropMdSetPref('insert', true);
  await ctx._runDropMdBatch([{ name: '复盘.md', size: 2048 }], 'insert');
  assert.ok(docText.includes('# 导入标题'));
  assert.equal(storage['jianji.dropMdAction'], 'insert');
});
