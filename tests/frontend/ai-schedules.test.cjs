'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..', '..');
const FE = path.join(ROOT, 'frontend');
const fe = (f) => fs.readFileSync(path.join(FE, f), 'utf8');

function makeEl(tag) {
  const el = {
    tagName: String(tag || 'div').toUpperCase(),
    className: '',
    _html: '',
    _attrs: {},
    dataset: {},
    children: [],
    parentNode: null,
    disabled: false,
    value: '',
    hidden: false,
    listeners: {},
    setAttribute(k, v) { this._attrs[k] = String(v); },
    getAttribute(k) { return this._attrs[k]; },
    removeAttribute(k) { delete this._attrs[k]; },
    append(child) { child.parentNode = this; this.children.push(child); },
    replaceChildren(...nodes) {
      this.children.forEach(c => { c.parentNode = null; });
      this.children = [];
      nodes.forEach(n => this.append(n));
    },
    addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); },
    querySelector(sel) {
      if (sel === 'textarea, .sched-detail strong[tabindex]') return makeEl('textarea');
      const m = sel.match(/\[data-sched="([^"]+)"\]/);
      if (m) return { focus() {} };
      return null;
    },
    querySelectorAll() { return []; },
    focus() {},
    scrollIntoView() {},
    closest(sel) {
      if (sel === '[data-sched]') return this._schedBtn || null;
      if (sel === 'article') return this._article || null;
      return null;
    },
    set innerHTML(html) { this._html = String(html); },
    get innerHTML() { return this._html; },
  };
  return el;
}

test('接线、SW 预缓存与 300 行上限守卫（Round62 AI 定时任务）', () => {
  const index = require('./_fixture.cjs').settingsMarkup();
  const sw = fe('sw.js');
  const users = fe('users.js');
  const css = fe('style.css');
  const src = fe('ai-schedules.js');
  assert.ok(index.includes('id="aiSchedules"'), 'index.html 必须包含 #aiSchedules 卡片容器');
  assert.ok(index.includes('<script src="ai-schedules.js"></script>'), 'index.html 必须挂载 ai-schedules.js');
  assert.ok(sw.includes("'/ai-schedules.js'"), 'sw.js 必须预缓存 /ai-schedules.js');
  assert.ok(sw.includes('jianji-static-v100'), 'sw.js 缓存版本必须升至 v95');
  assert.ok(users.includes("loadAiSchedules()"), 'users.js acSwitchTab(ai) 必须驱动 loadAiSchedules()');
  assert.ok(users.includes("clearAiSchedulesUi()"), 'users.js 登出必须清理 clearAiSchedulesUi()');
  assert.ok(css.includes('.ai-schedules'), 'style.css 必须包含 .ai-schedules 样式');
  assert.ok(src.split(/\r?\n/).length <= 300, 'ai-schedules.js 不得超过 300 行');
});

test('ai-schedules.js 全流程交互：空态 → 示例 → 预览 → 确认启用 → 运行记录/跳笔记 → 停用 → 取消 → 登出清理', async () => {
  const calls = [];
  let selectedNoteId = null;
  const fakeTasks = [];
  const sandbox = {
    $: () => null,
    esc: (s) => String(s ?? ''),
    fmtDateTime: (ms) => 'T:' + ms,
    apiFetch: async () => ({ ok: true }),
    selectNote: (id) => { selectedNoteId = id; },
    document: { createElement: (t) => makeEl(t) },
    console, Date, Math, Array, Object, Number, String, Error, Promise, encodeURIComponent,
  };
  vm.createContext(sandbox);
  vm.runInContext(fe('ai-schedules.js'), sandbox);

  const root = makeEl('section');
  const req = async (url, opts = {}) => {
    const method = opts.method || 'GET';
    calls.push([method, url, opts.body || null]);
    if (method === 'GET' && url === '/api/ai/tasks') return { ok: true, tasks: fakeTasks.slice(), serverTime: 1000 };
    if (method === 'POST' && url === '/api/ai/tasks/preview') {
      return { ok: true, summary: '每周五 18:00', task: { title: '总结本周笔记', prompt: '总结本周笔记', schedule: { kind: 'weekly', weekday: 4, time: '18:00' } } };
    }
    if (method === 'POST' && url === '/api/ai/tasks') {
      const t = { id: 't1', title: opts.body.title, prompt: opts.body.prompt, schedule: opts.body.schedule, summary: '每周五 18:00', enabled: opts.body.enabled, status: opts.body.enabled ? 'active' : 'paused', nextRunAt: 9999, lastRun: { status: 'success', startedAt: 5000, noteId: 'n-gen-1', message: '已生成新笔记' } };
      fakeTasks.unshift(t);
      return { ok: true, task: t };
    }
    if (method === 'GET' && url === '/api/ai/tasks/t1/runs') {
      return { ok: true, runs: [{ id: 'r1', taskId: 't1', scheduledAt: 5000, startedAt: 5000, status: 'success', noteId: 'n-gen-1', message: '已生成新笔记' }] };
    }
    if (method === 'PATCH' && url === '/api/ai/tasks/t1') {
      fakeTasks[0].enabled = opts.body.enabled;
      fakeTasks[0].status = opts.body.enabled ? 'active' : 'paused';
      return { ok: true, task: fakeTasks[0] };
    }
    if (method === 'DELETE' && url === '/api/ai/tasks/t1') {
      fakeTasks[0].enabled = false;
      fakeTasks[0].status = 'cancelled';
      return { ok: true, task: fakeTasks[0] };
    }
    throw new Error('unexpected ' + method + ' ' + url);
  };

  sandbox.mountAiSchedules(root, req);
  await new Promise(r => setTimeout(r, 10));
  const host = root.children[0];
  assert.ok(host.innerHTML.includes('0 个已启用'), '首次加载后应展示 0 个已启用');
  assert.ok(host.innerHTML.includes('还没有待执行的任务'), '空态提示应可见');

  // 点击示例 -> 预览 -> 确认并启用
  const click = (action, taskId = '', noteId = '') => {
    const art = taskId ? { dataset: { task: taskId } } : null;
    const btn = { dataset: { sched: action, noteId }, closest: (s) => (s === 'article' ? art : null) };
    host.listeners.click.forEach(fn => fn({
      target: { closest: (s) => (s === '[data-sched]' ? btn : art) },
    }));
  };
  click('new');
  assert.ok(host.innerHTML.includes('想让 AI 什么时候做什么'));
  click('ex3');
  assert.ok(host.innerHTML.includes('每周五下午 6 点总结本周笔记'));
  click('preview');
  await new Promise(r => setTimeout(r, 10));
  assert.ok(host.innerHTML.includes('确认任务'));
  click('activate');
  await new Promise(r => setTimeout(r, 10));
  assert.ok(host.innerHTML.includes('1 个已启用'));
  assert.ok(host.innerHTML.includes('总结本周笔记'));

  // 查看运行记录并点「查看笔记」跳转到生成的笔记
  click('runs', 't1');
  await new Promise(r => setTimeout(r, 10));
  assert.ok(host.innerHTML.includes('运行记录') && host.innerHTML.includes('data-noteid="n-gen-1"'));
  click('open-note', 't1', 'n-gen-1');
  assert.equal(selectedNoteId, 'n-gen-1', '点查看笔记必须跳到生成的笔记');

  // 停用 -> 取消 -> 已结束页签
  click('toggle', 't1');
  await new Promise(r => setTimeout(r, 10));
  assert.ok(host.innerHTML.includes('0 个已启用'));
  click('cancel', 't1');
  assert.ok(host.innerHTML.includes('确认取消'));
  click('remove', 't1');
  await new Promise(r => setTimeout(r, 10));
  assert.ok(host.innerHTML.includes('已结束 1'));
  click('ended');
  assert.ok(host.innerHTML.includes('总结本周笔记'));

  // 登出清空 DOM
  sandbox.$ = () => root;
  sandbox.clearAiSchedulesUi();
  assert.equal(root.children.length, 0, '登出必须清空定时任务列表 DOM');
});
