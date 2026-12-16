'use strict';

function tabToken() {
  // 残余风险（审计）：sessionStorage 被禁时降级为常量 'shared' —— 同机多标签共键，
  // B 标签保存成功的清键会抹掉 A 标签未发送草稿。属极罕见浏览器配置，接受此取舍。
  let t = null;
  try { t = sessionStorage.getItem(TAB_TOKEN_KEY); } catch (e) { return 'shared'; }
  if (!t) {
    t = uid() + '-' + Date.now().toString(36);
    try { sessionStorage.setItem(TAB_TOKEN_KEY, t); } catch (e) { return 'shared'; }
  }
  return t;
}

function recoveryBaseKey() {
  return currentUser ? userStorageKey(RECOVERY_KEY) : null;
}

// 只指向本标签自己的草稿位——persist 永远只写这一把，绝不动别的标签的键。
function recoveryStorageKey() {
  const base = recoveryBaseKey();
  return base ? base + '.' + tabToken() : null;
}

function readRecoveryRecord(key) {
  if (!key) return null;
  try {
    const saved = JSON.parse(localStorage.getItem(key) || 'null');
    return saved && saved.version === 1 ? saved : null;
  } catch (e) { return null; }
}

// 本标签没有草稿时，收养同用户遗留的最新一份——否则「关光浏览器再重开找回草稿」这条会失效。
// 收养是复制不是搬走：不去删别人的键（那正是这次要修的抹除行为）；只有陈旧超过一天的
// 无人认领副本才顺手清掉，避免键无限堆积。极端情况下两个标签各持一份同一草稿，保存时由
// 服务端按 updatedAt 裁决并走既有的冲突分支，不会静默丢内容。
function adoptRecoveryRecord() {
  const base = recoveryBaseKey();
  if (!base) return null;
  const mine = base + '.' + tabToken();
  const own = readRecoveryRecord(mine);
  if (own) return own;
  let best = null, bestKey = null;
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i);
    if (!k || k === mine) continue;
    // k === base：升级前旧版草稿键没有 tabToken 后缀——收养扫描一并覆盖（一次性迁移路径，
    // 审计 R4：旧键收养不到会永远孤儿化，用户升级瞬间恰有未发送草稿即丢线索）。
    if (!k.startsWith(base + '.') && k !== base) continue;
    const rec = readRecoveryRecord(k);
    if (rec && (!best || (Number(rec.at) || 0) > (Number(best.at) || 0))) { best = rec; bestKey = k; }
  }
  if (!best) return null;
  const now = Date.now();
  let copied = false;
  try { localStorage.setItem(mine, JSON.stringify({ version: 1, at: now, body: best.body })); copied = true; }
  catch (e) { /* 配额满：本标签按无草稿继续启动，不阻断 */ }
  // 陈旧清扫只在复制成功后执行——收养是复制不是搬走，复制失败就删源键等于真丢一份
  // （审计 R4：原实现 catch 吞掉失败后仍无条件删源键）。
  if (copied && now - (Number(best.at) || 0) > RECOVERY_STALE_MS) {
    try { localStorage.removeItem(bestKey); } catch (e) { /* 清不掉也只是多留一个键 */ }
  }
  return best;
}

// 同时保留在途请求和后续编辑；只有服务端确认成功后才从本机草稿移除。
function recoveryBody() {
  const notebooks = new Map((savingBody?.upsertNotebooks || []).map(n => [n.id, n]));
  const notes = new Map((savingBody?.upsertNotes || []).map(n => [n.id, n]));
  const delNotebooks = new Set(savingBody?.deleteNotebookIds || []);
  const delNotes = new Set(savingBody?.deleteNoteIds || []);
  const delNoteVersions = new Map(Object.entries(savingBody?.deleteNoteVersions || {}));
  for (const id of dirty.notebooks) {
    const n = notebookById(id);
    if (n) notebooks.set(id, n);
    delNotebooks.delete(id);
  }
  for (const id of dirty.notes) {
    const n = noteById(id);
    if (n) notes.set(id, n);
    delNotes.delete(id);
    delNoteVersions.delete(id);
  }
  for (const id of dirty.delNotebooks) { notebooks.delete(id); delNotebooks.add(id); }
  for (const id of dirty.delNotes) {
    notes.delete(id);
    delNotes.add(id);
    if (dirty.delNoteVersions.has(id)) delNoteVersions.set(id, dirty.delNoteVersions.get(id));
  }
  return {
    upsertNotebooks: [...notebooks.values()], upsertNotes: [...notes.values()],
    deleteNotebookIds: [...delNotebooks], deleteNoteIds: [...delNotes],
    deleteNoteVersions: Object.fromEntries(delNoteVersions),
  };
}

function persistRecovery() {
  clearTimeout(recoveryTimer);
  recoveryTimer = null;
  const key = recoveryStorageKey();
  if (!key) return false;
  const body = recoveryBody();
  try {
    if (body.upsertNotebooks.length || body.upsertNotes.length || body.deleteNotebookIds.length || body.deleteNoteIds.length) {
      localStorage.setItem(key, JSON.stringify({ version: 1, at: Date.now(), body }));
    } else localStorage.removeItem(key);
    recoveryWarningShown = false;
    return true;
  } catch (e) {
    if (!recoveryWarningShown) {
      recoveryWarningShown = true;
      toast('本机草稿保存失败，请先导出当前笔记，暂勿刷新页面');
    }
    return false;
  }
}

function scheduleRecovery() {
  clearTimeout(recoveryTimer);
  recoveryTimer = setTimeout(persistRecovery, 100);
}

// 登出/切号时抹掉本机的用户数据残影（2026-09-30 审计 F7）。键族集中声明便于审计：
// 聊天配置/历史（chat.js:14-15）、保存的筛选（efficiency.js:117）、本机草稿（RECOVERY_KEY）。
// 唯一例外：还有没送上服务器的草稿时**保留草稿键**（那是用户唯一一份内容，宁可留本机明文
// 也不能抹掉），并返回 false 让调用方在界面上如实说明。
const PER_USER_DATA_KEYS = ['jianji.chat.config', 'jianji.chat.history', 'jianji.ai.model', 'jianji.savedFilters.v1', RECOVERY_KEY];

function purgeUserDataForLogout(user, keepDrafts) {
  if (!user || !user.id) return true;
  let draftsKept = 0;
  for (let i = localStorage.length - 1; i >= 0; i--) {
    const k = localStorage.key(i);
    if (!k) continue;
    for (const fam of PER_USER_DATA_KEYS) {
      const base = fam + '.' + user.id;
      if (k !== base && !k.startsWith(base + '.')) continue;
      if (fam === RECOVERY_KEY && keepDrafts) { draftsKept++; break; }
      try { localStorage.removeItem(k); } catch (e) { /* 清不掉也只是多留一个键，不阻断登出 */ }
      break;
    }
  }
  return draftsKept === 0;
}

// 该用户在本机是否留有任意标签位的草稿键（含升级前无后缀旧键）——
// 登出清扫的 keepDrafts 判定不能只看当前标签的 hasPendingChanges()：
// 另一个标签落盘的崩溃恢复草稿会被「本标签无改动」的登出误清（审计 R4）。
function anyRecoveryKeyFor(user) {
  if (!user || !user.id) return false;
  const base = RECOVERY_KEY + '.' + user.id;
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i);
    if (k && (k === base || k.startsWith(base + '.'))) return true;
  }
  return false;
}

function restoreRecovery(serverHadData) {
  if (!currentUser) return false;
  const record = adoptRecoveryRecord();
  const body = record ? record.body : null;
  if (!body || !Array.isArray(body.upsertNotebooks) || !Array.isArray(body.upsertNotes) ||
      !Array.isArray(body.deleteNotebookIds) || !Array.isArray(body.deleteNoteIds)) return false;
  const deleteVersions = body.deleteNoteVersions && typeof body.deleteNoteVersions === 'object'
    ? body.deleteNoteVersions : {};
  if (!serverHadData && body.upsertNotebooks.length) state = { notebooks: [], notes: [] };
  for (const nb of body.upsertNotebooks) {
    if (!nb?.id) continue;
    const i = state.notebooks.findIndex(x => x.id === nb.id);
    if (i < 0) state.notebooks.push(nb); else state.notebooks[i] = nb;
    dirty.notebooks.add(nb.id);
  }
  for (const n of body.upsertNotes) {
    if (!n?.id) continue;
    const i = state.notes.findIndex(x => x.id === n.id);
    if (i < 0) state.notes.push(n); else state.notes[i] = n;
    dirty.notes.add(n.id);
  }
  for (const id of body.deleteNotebookIds) {
    state.notebooks = state.notebooks.filter(n => n.id !== id);
    state.notes = state.notes.filter(n => n.notebookId !== id);
    dirty.delNotebooks.add(id);
  }
  let cancelled = false;
  for (const id of body.deleteNoteIds) {
    // 旧草稿没有版本或该笔记已经恢复时，不可把当前版本补给过期的删除请求。
    const current = noteById(id);
    if (!current || !Number.isSafeInteger(deleteVersions[id]) || current.updatedAt !== deleteVersions[id]) {
      cancelled = true;
      continue;
    }
    state.notes = state.notes.filter(n => n.id !== id);
    dirty.delNotes.add(id);
    dirty.delNoteVersions.set(id, deleteVersions[id]);
  }
  if (!state.notebooks.length) state = defaultState();
  if (cancelled) {
    persistRecovery();
    toast('已取消过期的删除操作，请核对笔记列表');
  }
  if (!hasPendingChanges()) return false;
  emitSaveState('dirty');
  return true;
}
