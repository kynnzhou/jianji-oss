'use strict';

const assert = require('node:assert/strict');
const {
  DEFAULT_ZOOM,
  MIN_ZOOM,
  MAX_ZOOM,
  ZOOM_STEP,
  normalizeTextSelection,
  isCollapsedSelection,
  captureInputSelection,
  restoreInputSelection,
  captureScrollPosition,
  restoreScrollPosition,
  normalizeCollapsedIds,
  isCollapsed,
  toggleCollapsed,
  setCollapsed,
  clampZoom,
  zoomIn,
  zoomOut,
  zoomReset,
} = require('../fixtures/round60-reading-state.js');

assert.deepEqual(normalizeTextSelection({ start: 12, end: 4, direction: 'backward' }, 10), {
  start: 4,
  end: 10,
  direction: 'backward',
}, '文本选择应排序并限制在文档长度内');
assert.equal(normalizeTextSelection(null, 10), null, '缺少选择时返回空');
assert.equal(isCollapsedSelection({ start: 4, end: 4 }), true, '相同起止位置是局部选择空态');
assert.equal(isCollapsedSelection({ start: 4, end: 6 }), false, '不同起止位置是有效局部选择');

const input = {
  value: '0123456789',
  selectionStart: 8,
  selectionEnd: 3,
  selectionDirection: 'backward',
  setSelectionRange(start, end, direction) {
    this.selectionStart = start;
    this.selectionEnd = end;
    this.selectionDirection = direction;
  },
};
assert.deepEqual(captureInputSelection(input), {
  start: 3,
  end: 8,
  direction: 'backward',
}, '输入框选择快照保留方向');
input.value = '0123';
assert.equal(restoreInputSelection(input, { start: 2, end: 20, direction: 'forward' }), true, '选择可恢复且自动限制长度');
assert.deepEqual([input.selectionStart, input.selectionEnd, input.selectionDirection], [2, 4, 'forward'], '恢复后的选择落在新文本范围');
assert.equal(restoreInputSelection(null, { start: 0, end: 1 }), false, '没有输入框时不执行恢复');

const scroller = { scrollTop: 240, scrollHeight: 1240, clientHeight: 640 };
assert.deepEqual(captureScrollPosition(scroller), { fraction: 0.4, top: 240 }, '滚动快照使用可复现比例');
scroller.scrollTop = 0;
assert.equal(restoreScrollPosition(scroller, { fraction: 0.75 }), 450, '恢复滚动位置按新内容高度计算');
assert.equal(scroller.scrollTop, 450, '恢复会写入目标滚动容器');
assert.equal(restoreScrollPosition(scroller, null), 0, '没有快照时不改动并返回零');

assert.deepEqual(normalizeCollapsedIds(['js', 'js', '', null, 'css']), ['js', 'css'], '折叠 id 去重并丢弃空值');
assert.equal(isCollapsed(['js'], 'js'), true, '可查询代码块折叠状态');
assert.deepEqual(toggleCollapsed(['js'], 'js'), [], '再次切换会展开代码块');
assert.deepEqual(toggleCollapsed([], 'js'), ['js'], '切换未折叠代码块会折叠');
assert.deepEqual(setCollapsed(['js'], 'js', true), ['js'], '设置同一状态保持幂等');
assert.deepEqual(setCollapsed(['js'], 'js', false), [], '可显式展开目标代码块');

assert.equal(clampZoom(1.36), 1.36, '缩放值保留两位小数');
assert.equal(clampZoom(99), MAX_ZOOM, '缩放不超过上限');
assert.equal(clampZoom(0.1), MIN_ZOOM, '缩放不低于下限');
assert.equal(zoomIn(DEFAULT_ZOOM), 1.1, '放大使用统一步长');
assert.equal(zoomOut(DEFAULT_ZOOM), 0.9, '缩小使用统一步长');
assert.equal(zoomReset(), DEFAULT_ZOOM, '重置回默认缩放');
assert.equal(ZOOM_STEP, 0.1, '缩放步长固定');

console.log('READING_STATE_OK');
