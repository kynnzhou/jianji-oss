const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', '..', 'frontend', 'events-status.js'), 'utf8');
const attributes = new Map();
const focusEvents = [];
const panel = {
  hidden: true,
  offsetWidth: 340,
  offsetHeight: 216,
  style: { removeProperty(name) { delete this[name]; } },
};
const connection = { setAttribute(name, value) { attributes.set('connState.' + name, value); } };
const quickCapture = {
  id: 'qcSyncDetails',
  setAttribute(name, value) { attributes.set('qcSyncDetails.' + name, value); },
  getBoundingClientRect: () => ({ left: 205, right: 287, top: 147, bottom: 177 }),
  focus: () => focusEvents.push('qcSyncDetails'),
};
const saveBadge = {
  id: 'saveBadge',
  setAttribute(name, value) { attributes.set('saveBadge.' + name, value); },
  getBoundingClientRect: () => ({ left: 280, right: 320, top: 790, bottom: 820 }),
  focus: () => focusEvents.push('saveBadge'),
};
const elements = {
  '#syncPanel': panel,
  '#connState': connection,
  '#saveBadge': saveBadge,
  '#qcSyncDetails': quickCapture,
  '#btnSyncClose': { focus: () => focusEvents.push('btnSyncClose') },
};
const context = vm.createContext({
  document: {
    addEventListener() {},
    getElementById: id => id === quickCapture.id ? quickCapture : id === saveBadge.id ? saveBadge : null,
  },
  window: { innerWidth: 390, innerHeight: 844 },
  $: selector => elements[selector] ?? null,
  connUpdate() {},
});
vm.runInContext(source, context);

context.toggleSyncPanel(quickCapture);
assert.equal(panel.hidden, false, '捕获入口应打开同步面板');
assert.equal(panel.style.left, '42px', '面板应在窄屏内横向夹紧');
assert.equal(panel.style.top, '185px', '面板应优先显示在捕获入口下方');
assert.equal(attributes.get('qcSyncDetails.aria-expanded'), 'true');
assert.deepEqual(focusEvents, ['btnSyncClose'], '打开面板后焦点进入关闭按钮');

context.closeSyncPanel();
assert.equal(panel.hidden, true, '关闭动作应隐藏面板');
assert.equal(attributes.get('qcSyncDetails.aria-expanded'), 'false');
assert.deepEqual(focusEvents, ['btnSyncClose', 'qcSyncDetails'], '关闭后焦点返回捕获入口');

quickCapture.getBoundingClientRect = () => ({ left: 330, right: 380, top: 760, bottom: 790 });
context.toggleSyncPanel(quickCapture);
assert.equal(panel.style.left, '42px', '靠近右边缘时面板不得溢出视口');
assert.equal(panel.style.top, '536px', '下方空间不足时面板应翻到入口上方');

context.toggleSyncPanel(saveBadge);
assert.equal(panel.style.left, '8px', '保存徽标入口继续沿用右对齐并限制在视口内');
assert.equal(panel.style.top, '620px', '保存徽标入口继续沿用下方夹紧位置');
assert.equal(attributes.get('saveBadge.aria-expanded'), 'true');
assert.equal(attributes.get('qcSyncDetails.aria-expanded'), 'false', '面板从其它入口打开时捕获按钮保持收起状态');

const captureSource = fs.readFileSync(path.join(__dirname, '..', '..', 'frontend', 'capture-feedback.js'), 'utf8');
let activeElement;
const focusTarget = id => ({ id, hidden: false, setAttribute() {}, focus() { activeElement = this; } });
const close = focusTarget('btnSyncClose');
const details = focusTarget('qcSyncDetails');
const continueButton = focusTarget('qcContinue');
const captureInput = focusTarget('qcText');
const capturePanel = { hidden: false, contains: element => element === close };
const originalText = { textContent: '' };
const original = { hidden: false, dataset: {}, open: false, querySelector: () => originalText };
const captureResult = { hidden: false, dataset: {}, contains: element => element === details || element === continueButton };
const captureElements = {
  '#qcResult': captureResult,
  '#qcOriginal': original,
  '#qcSyncDetails': details,
  '#qcResultText': { textContent: '' },
  '#qcNext': { hidden: true },
  '#qcExport': { hidden: true },
  '#qcRetry': { hidden: true, textContent: '' },
  '#qcContinue': continueButton,
  '#qcText': captureInput,
  '#syncPanel': capturePanel,
};
const captureContext = vm.createContext({
  document: { activeElement },
  syncTriggerId: '',
  $: selector => captureElements[selector] ?? null,
  clearTimeout() {},
  setTimeout: () => 1,
  closeSyncPanel() { capturePanel.hidden = true; captureContext.syncTriggerId = ''; },
});
vm.runInContext(captureSource, captureContext);
vm.runInContext(`captureReceipts.set('n1', { id:'n1', title:'临时笔记', content:'内容', book:'收件箱', status:'saved', local:true }); captureShown='n1'; syncTriggerId='qcSyncDetails';`, captureContext);
activeElement = close;
captureContext.document.activeElement = close;
vm.runInContext('renderCaptureFeedback()', captureContext);
assert.equal(details.hidden, true, '服务器确认后隐藏捕获入口');
assert.equal(capturePanel.hidden, true, '服务器确认后关闭由捕获入口打开的面板');
assert.equal(activeElement, continueButton, '入口隐藏时焦点移动到仍可见的继续操作');

vm.runInContext(`captureReceipts.clear(); captureShown=''; syncTriggerId='';`, captureContext);
activeElement = details;
captureContext.document.activeElement = details;
vm.runInContext('renderCaptureFeedback()', captureContext);
assert.equal(captureResult.hidden, true, '没有待展示捕获回执时隐藏结果区');
assert.equal(activeElement, captureInput, '捕获结果清空时焦点回到输入框');

console.log('sync-panel placement and focus checks passed');
