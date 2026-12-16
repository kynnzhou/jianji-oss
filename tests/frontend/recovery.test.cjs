const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = ['store.js', 'draft-recovery.js', 'note-sync.js']
  .map(name => fs.readFileSync(path.join(__dirname, '..', '..', 'frontend', name), 'utf8')).join('\n');

// 每个 harness = 一个浏览器标签页：sessionStorage 各自独立（标签令牌只在本标签生命周期内稳定），
// 但共享同一个 storage（localStorage）——这正是跨标签互相看得见的部分。
// uid 桩必须跨 harness 唯一：真实实现是 时间戳+随机位（core.js:22），不会撞。
// 早先每个 context 各自从 1 计数，同一毫秒创建的两个标签页会生成相同令牌 → keyB === keyA，
// 表现为约 1/3 概率的偶发失败（是测试桩不忠实，不是产品缺陷）。
let uidSeq = 0;

function harness(storage, request) {
  const notices = [];
  const session = new Map();
  const context = vm.createContext({
    localStorage: storage,
    sessionStorage: {
      getItem: key => session.get(key) ?? null,
      setItem: (key, value) => session.set(key, String(value)),
      removeItem: key => session.delete(key),
    },
    window: { matchMedia: () => ({ matches: false }) },
    document: { dispatchEvent() {} },
    CustomEvent: class { constructor(type, options) { this.type = type; this.detail = options.detail; } },
    loadSession: () => null,
    userStorageKey: key => key + '.u1',
    uid: () => 'generated-' + (++uidSeq),
    $: () => null,
    toast: message => notices.push(message),
    apiFetch: request,
    setTimeout, clearTimeout, Date, JSON, Number, Array, Object,
  });
  vm.runInContext(source, context);
  vm.runInContext(`currentUser = { id: 'u1' }; state = {
    notebooks: [{ id: 'b1', name: '工作' }],
    notes: [{ id: 'n1', notebookId: 'b1', title: '标题', content: '旧内容', updatedAt: 1, tags: [] }]
  };`, context);
  const run = code => vm.runInContext(code, context);
  return {
    context, notices, run,
    draftKey: () => run('recoveryStorageKey()'),
    draftBody: () => JSON.parse(run('localStorage.getItem(recoveryStorageKey()) || "null"') || 'null')?.body ?? null,
  };
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

function sharedStorage() {
  const map = new Map();
  // 必须带 length / key(i)：收养逻辑靠遍历枚举同用户的其它标签键，缺了它收养永远不触发
  return {
    getItem: key => map.get(key) ?? null,
    setItem: (key, value) => { map.set(key, String(value)); },
    removeItem: key => map.delete(key),
    key: i => [...map.keys()][i] ?? null,
    get length() { return map.size; },
    has: key => map.has(key),
    keys: () => [...map.keys()],
  };
}

const flush = () => new Promise(resolve => setImmediate(resolve));

async function checkSyncRaces() {
  const initial = version => ({ notebooks: [{id:'b1',name:'工作'}], notes: [
    {id:'n1',notebookId:'b1',title:'标题',content:'服务器',updatedAt:version,tags:[]},
    {id:'n2',notebookId:'b1',title:'恢复的笔记',updatedAt:2,tags:[]} ] });
  const firstGet = deferred(), post = deferred();
  let reads = 0;
  const race = harness(sharedStorage(), path => path.endsWith('sync') ? post.promise :
    ++reads === 1 ? firstGet.promise : Promise.resolve(initial(4)));
  race.run('function renderAll() {} resetSyncSession(); currentNoteId="n1";');
  const refresh = race.run('reloadAllFromServer()');
  const pushing = race.run('currentNote().content="在途";markNote("n1");save()');
  race.run('currentNote().content="后续正文";currentNote().tags.push("重要");markNote("n1");');
  post.resolve({applied:{},noteVersions:{n1:4}});
  await pushing;
  firstGet.resolve(initial(1));
  await refresh;
  assert.equal(reads, 2, '不能使用写入确认前发起的旧读取结果');
  assert.equal(race.run('currentNote().content'), '后续正文');
  assert.deepEqual(race.draftBody().upsertNotes[0].tags,['重要']);
  assert.ok(race.run('noteById("n2") && dirty.notes.has("n1")'));
  const replayStorage = sharedStorage();
  const replay = harness(replayStorage, () => Promise.reject(new Error('offline')));
  await replay.run('resetSyncSession();state.notes=[];markNoteDeleted("n1",99);save()');
  assert.equal(replay.draftBody().deleteNoteVersions.n1,1,'保留服务端确认过的版本');
  const restored = harness(replayStorage, () => assert.fail('过期删除不得再次发送'));
  restored.run('state.notes[0].updatedAt=2;resetSyncSession();restoreRecovery(true);save()');
  assert.ok(restored.run('noteById("n1") && !hasPendingChanges()'));
  const stale = harness(sharedStorage(), path => Promise.resolve(path.endsWith('sync') ?
    {applied:{stale:1,staleDeleteNoteIds:['n1']}} : initial(7)));
  await stale.run('function renderAll() {} resetSyncSession();state.notes=[];markNoteDeleted("n1",1);save()');
  await flush();
  assert.equal(stale.run('noteById("n1").updatedAt'),7);
  assert.equal(stale.run('hasPendingChanges()'),false);
  assert.equal(stale.draftBody(),null);
  const offline = harness(sharedStorage(), path => path.endsWith('sync') ? Promise.reject(Error('offline')) : Promise.resolve(initial(1)));
  await offline.run('function renderAll() {} state.notes[0].content="保留正文";markNote("n1");save()');
  await offline.run('reloadAllFromServer()');
  assert.equal(offline.run('saveStatus'), 'error');
  assert.equal(offline.draftBody().upsertNotes[0].content, '保留正文');
}

async function main() {
  await checkSyncRaces();
  const storage = sharedStorage();

  // ---- 单标签：在途/编辑/刷新回放/成功后清理 ----
  const first = deferred();
  const second = deferred();
  const queue = [first, second];
  const app = harness(storage, () => queue.shift().promise);
  app.run("state.notes[0].content = '第一稿'; markNote('n1'); save();");
  assert.equal(app.draftBody().upsertNotes[0].content, '第一稿', '在途请求仍有本机草稿');

  app.run("state.notes[0].content = '第二稿'; markNote('n1'); persistRecovery();");
  assert.equal(app.draftBody().upsertNotes[0].content, '第二稿', '在途编辑更新草稿');
  const tabKey = app.draftKey();
  assert.match(tabKey, /^jianji\.pending\.v1\.u1\./, '草稿键须按标签页分把');

  const reloaded = harness(storage, () => Promise.resolve({ applied: {} }));
  assert.notEqual(reloaded.draftKey(), tabKey, '新标签页应有自己的键');
  assert.equal(reloaded.run('restoreRecovery(true)'), true, '新标签页须收养遗留草稿（关浏览器重开仍能找回）');
  assert.equal(reloaded.run('state.notes[0].content'), '第二稿', '刷新后恢复最新编辑');

  first.resolve({ applied: {} });
  await flush();
  assert.equal(app.draftBody().upsertNotes[0].content, '第二稿', '旧请求成功不清除新编辑');
  app.run('save()');
  second.resolve({ applied: {} });
  await flush();
  assert.equal(storage.has(tabKey), false, '全部保存成功后清除本机草稿');

  // ---- 跨标签：B 标签保存成功不得抹掉 A 标签未发送的草稿（本次修的正是这个）----
  const tabA = harness(storage, () => Promise.resolve({ applied: {} }));
  tabA.run("state.notes[0].content = 'A 未发送稿'; markNote('n1'); persistRecovery();");
  const keyA = tabA.draftKey();
  const tabB = harness(storage, () => Promise.resolve({ applied: {} }));
  const keyB = tabB.draftKey();
  // 真实浏览器里 B 打开时会先走启动回放：它应「收养」A 的遗留副本而不是搬走
  tabB.run('restoreRecovery(true)');
  assert.equal(JSON.parse(storage.getItem(keyA)).body.upsertNotes[0].content, 'A 未发送稿',
    '收养只能是复制：A 的键与内容必须原样还在');
  tabB.run("state.notes[0].content = 'B 稿'; markNote('n1'); save();");   // B 保存成功 → 只清自己
  await flush();
  assert.equal(storage.has(keyA), true, 'A 的草稿键不得被 B 的成功保存清掉');
  assert.equal(JSON.parse(storage.getItem(keyA)).body.upsertNotes[0].content, 'A 未发送稿', 'A 草稿内容须原样保留');
  assert.equal(storage.has(keyB), false, 'B 自己成功后应清掉自己的键');

  // ---- 离线失败 / 冲突 / 拒绝删除意图 ----
  const offline = deferred();
  const retry = deferred();
  const offlineQueue = [offline, retry];
  const unstable = harness(storage, () => offlineQueue.shift().promise);
  unstable.run("state.notes[0].content = '离线稿'; markNote('n1'); save();");
  offline.reject(new Error('offline'));
  await flush();
  assert.equal(unstable.run('saveStatus'), 'error', '网络失败显示失败状态');
  assert.equal(unstable.draftBody().upsertNotes[0].content, '离线稿');
  unstable.run('save()');
  retry.resolve({ applied: {} });
  await flush();
  assert.equal(storage.has(unstable.draftKey()), false, '重试成功后清除草稿');

  const conflict = harness(storage, () => Promise.resolve({ applied: { stale: 1 } }));
  conflict.run("state.notes[0].content = '冲突稿'; markNote('n1'); save();");
  await flush();
  assert.equal(storage.has(conflict.draftKey()), true, '冲突时保留草稿');
  assert.equal(conflict.run('saveStatus'), 'error', '冲突显示失败状态');
  assert.ok(conflict.notices.some(message => message.includes('冲突')));

  const deleted = harness(storage, () => Promise.resolve({ applied: { rejected: ['n1'] } }));
  deleted.run("state.notes = []; markNoteDeleted('n1'); save();");
  await flush();
  assert.deepEqual(deleted.draftBody().deleteNoteIds, ['n1'], '服务端拒绝时保留待删除意图');

  // ---- F7：登出清扫本用户残影，但绝不抹掉唯一一份未发送内容 ----
  const listDraftKeys = box => box.run(
    "(function(){const o=[];for(let i=0;i<localStorage.length;i++){const k=localStorage.key(i);" +
    "if(k&&k.startsWith('jianji.pending.v1.u1'))o.push(k);}return o;})()");
  const logoutStorage = sharedStorage();
  const logout = harness(logoutStorage, () => Promise.resolve({ applied: {} }));
  logout.run(`localStorage.setItem('jianji.chat.history.u1', '[]');
              localStorage.setItem('jianji.chat.config.u1', '{}');
              localStorage.setItem('jianji.ai.model.u1', 'some-model');
              localStorage.setItem('jianji.savedFilters.v1.u1', '[]');
              localStorage.setItem('jianji.chat.history.u2', '[{"type":"user","content":"别人的会话"}]');
              state.notes[0].content = '没发送的草稿'; markNote('n1'); persistRecovery();`);
  assert.ok(listDraftKeys(logout).length === 1, '登出前应有一份本机草稿');
  assert.equal(logout.run('purgeUserDataForLogout({ id: "u1" }, true)'), false,
    '保留草稿时必须回报「没清干净」，让调用方说出来');
  assert.equal(logoutStorage.has('jianji.chat.history.u1'), false, '聊天历史属服务器已有数据，登出应清掉');
  assert.equal(logoutStorage.has('jianji.chat.config.u1'), false, '聊天配置应清掉');
  assert.equal(logoutStorage.has('jianji.ai.model.u1'), false, '模型选择应清掉（Round44-2）');
  assert.equal(logoutStorage.has('jianji.savedFilters.v1.u1'), false, '保存的筛选应清掉');
  assert.equal(listDraftKeys(logout).length, 1, '未发送的草稿不能随登出一起抹掉');
  assert.equal(logoutStorage.has('jianji.chat.history.u2'), true, '清扫只针对本用户键族，不动别人的');
  assert.equal(logout.run('purgeUserDataForLogout({ id: "u1" }, false)'), true,
    '草稿已落盘的分支应连草稿键一并清干净');
  assert.equal(listDraftKeys(logout).length, 0, 'keepDrafts=false 时草稿键应被清除');

  // ---- 陈旧无人认领副本要能被回收，不无限堆积（用独立 storage，避免被前面阶段留下的更新键干扰）----
  const staleStorage = sharedStorage();
  const staleKey = 'jianji.pending.v1.u1.stale-tab';
  staleStorage.setItem(staleKey, JSON.stringify({ version: 1, at: Date.now() - 25 * 3600 * 1000,
    body: { upsertNotebooks: [], upsertNotes: [{ id: 'n1', notebookId: 'b1', title: '标题', content: '陈旧稿', updatedAt: 2, tags: [] }], deleteNotebookIds: [], deleteNoteIds: [] } }));
  const sweeper = harness(staleStorage, () => Promise.resolve({ applied: {} }));
  assert.equal(sweeper.run('restoreRecovery(true)'), true, '陈旧副本同样被收养');
  assert.equal(sweeper.run('state.notes[0].content'), '陈旧稿', '收养到陈旧副本内容');
  assert.equal(staleStorage.has(staleKey), false, '超过一天的无人认领副本应被清掉');
  assert.equal(staleStorage.has(sweeper.draftKey()), true, '收养后内容留在本标签自己的键里');
}

main().catch(error => { console.error(error); process.exitCode = 1; });
