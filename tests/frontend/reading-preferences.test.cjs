'use strict';

const assert = require('node:assert/strict');
const {
  preferenceKey,
  normalizePreferences,
  isNotebookHidden,
  setNotebookHidden,
  toggleNotebookHidden,
  filterAllNotes,
  countVisibleAllNotes,
  loadUserPreferences,
  saveUserPreferences,
  removeUserPreferences,
} = require('../fixtures/round60-reading-preferences.js');

function memoryStorage() {
  const data = new Map();
  return {
    getItem(key) { return data.has(key) ? data.get(key) : null; },
    setItem(key, value) { data.set(key, String(value)); },
    removeItem(key) { data.delete(key); },
  };
}

const notes = [
  { id: 'n1', notebookId: 'work', title: '工作' },
  { id: 'n2', notebookId: 'private', title: '生活' },
  { id: 'n3', notebookId: 'work', title: '计划' },
  { id: 'n4', notebookId: '', title: '无笔记本' },
];

assert.deepEqual(normalizePreferences({ hiddenNotebookIds: ['work', 'work', '', 3] }), {
  hiddenNotebookIds: ['work', '3'],
}, '偏好应去重、丢弃空 id，并统一为字符串');
assert.equal(preferenceKey('u/42'), 'jianji.reading.v1.u%2F42', '用户键必须按用户隔离并编码');

let preferences = { hiddenNotebookIds: ['private'] };
assert.equal(isNotebookHidden(preferences, 'private'), true, '隐藏状态可查询');
assert.equal(isNotebookHidden(preferences, 'work'), false, '未隐藏笔记本保持可见');
assert.deepEqual(setNotebookHidden(preferences, 'work', true), {
  hiddenNotebookIds: ['private', 'work'],
}, '设置隐藏只增加目标笔记本');
assert.deepEqual(setNotebookHidden(preferences, 'private', false), {
  hiddenNotebookIds: [],
}, '取消隐藏只移除目标笔记本');
assert.deepEqual(toggleNotebookHidden(preferences, 'private'), {
  hiddenNotebookIds: [],
}, '切换已隐藏笔记本应恢复可见');
assert.deepEqual(toggleNotebookHidden({ hiddenNotebookIds: [] }, 'work'), {
  hiddenNotebookIds: ['work'],
}, '切换可见笔记本应隐藏');

const hiddenWork = { hiddenNotebookIds: ['work'] };
const visible = filterAllNotes(notes, hiddenWork);
assert.deepEqual(visible.map((note) => note.id), ['n2', 'n4'], '全部笔记过滤只排除隐藏笔记本');
assert.deepEqual(notes.map((note) => note.id), ['n1', 'n2', 'n3', 'n4'], '过滤不得修改原数组');
assert.equal(countVisibleAllNotes(notes, hiddenWork), 2, '可见计数与过滤结果一致');
assert.deepEqual(filterAllNotes(notes, null), notes, '无偏好时返回原内容的新数组');
assert.notEqual(filterAllNotes(notes, null), notes, '无偏好时也不暴露原数组引用');

const storage = memoryStorage();
saveUserPreferences(storage, 'alice', { hiddenNotebookIds: ['private'] });
saveUserPreferences(storage, 'bob', { hiddenNotebookIds: ['work'] });
assert.deepEqual(loadUserPreferences(storage, 'alice'), { hiddenNotebookIds: ['private'] }, '用户 A 偏好可恢复');
assert.deepEqual(loadUserPreferences(storage, 'bob'), { hiddenNotebookIds: ['work'] }, '用户 B 偏好不串户');
removeUserPreferences(storage, 'alice');
assert.deepEqual(loadUserPreferences(storage, 'alice'), { hiddenNotebookIds: [] }, '清理用户偏好后回到默认值');

storage.setItem(preferenceKey('broken'), '{not-json');
assert.deepEqual(loadUserPreferences(storage, 'broken'), { hiddenNotebookIds: [] }, '损坏的本地偏好安全回退');

const { filterView } = require('../fixtures/round60-reading-preferences.js');
for (const context of [{showAllNotes:false}, {showAllNotes:true, activeTag:'工作'},
  {showAllNotes:true, searchHits:[]}, {showAllNotes:true,searchQuery:'计划'}]) {
  assert.deepEqual(filterView(notes,hiddenWork,context),notes,'指定笔记本、标签和搜索均保留隐藏笔记本内容');
}
assert.deepEqual(filterView(notes,hiddenWork,{showAllNotes:true,searchQuery:'  '}),visible);
assert.equal(visible[0],notes[1]);
assert.equal(preferenceKey(null),null);
saveUserPreferences(storage,null,hiddenWork);
assert.deepEqual(loadUserPreferences(storage,'anonymous'),{hiddenNotebookIds:[]});
let failed = false;
assert.deepEqual(saveUserPreferences({setItem(){throw Error('full');}},'alice',hiddenWork,()=>failed=true),hiddenWork);
assert.equal(failed,true,'存储拒绝时可通知用户，并继续使用本次偏好');
assert.deepEqual(normalizePreferences({hiddenNotebookIds:[null,{},true,'b',' b ']}),{hiddenNotebookIds:['b']});
console.log('READING_PREFERENCES_OK');
