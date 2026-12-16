/* =========================================================================
 * 简记 · smart-views.js —— 智能视图：可保存筛选器 + 看板/表格（Round42，
 * 对照稿 design/round43-smart-views.html）。数据全部来自现有笔记
 * （标签/置顶/时间），零新存储模型；视图定义存本机 localStorage。
 * 交互：左栏条目点击激活（全宽工作区替代中栏+编辑器）；看板拖卡跨列=改标签
 * （乐观更新）；卡片点击退智能视图进编辑器；条件改动即时生效并自动保存。
 * ========================================================================= */
'use strict';

const SV_KEY = 'jianji.smartviews';
let smartViews = [];   // [{id,name,match:'any'|'all',include:[],exclude:[],days:0,mode:'board'|'table'}]
let svActiveId = null; // 当前激活视图（内存态，刷新回默认）
let svTempCols = [];   // 会话态临时列（「＋加入分组」点选的标签）

function svLoad() {
  try { smartViews = JSON.parse(localStorage.getItem(SV_KEY) || '[]') || []; }
  catch (e) { smartViews = []; }
}

function svPersist() {
  try { localStorage.setItem(SV_KEY, JSON.stringify(smartViews)); } catch (e) { /* 隐私态等：静默 */ }
}

function svById(id) { return smartViews.find(v => v.id === id) || null; }

function svMatch(note, v) {
  const tags = note.tags || [];
  if ((v.exclude || []).some(t => tags.includes(t))) return false;
  if (v.days > 0 && (note.updatedAt || 0) < Date.now() - v.days * 864e5) return false;
  const inc = v.include || [];
  if (!inc.length) return true;
  return v.match === 'all' ? inc.every(t => tags.includes(t)) : inc.some(t => tags.includes(t));
}

function svNotesOf(v) { return allNotesSorted().filter(n => svMatch(n, v)); }

/* ---------- 左栏 ---------- */
function svRenderSidebar() {
  const list = document.getElementById('svList');
  if (!list) return;
  list.innerHTML = '';
  for (const v of smartViews) {
    const count = svNotesOf(v).length;
    const btn = document.createElement('button');
    btn.className = 'sv-item' + (v.id === svActiveId ? ' active' : '');
    btn.dataset.sv = v.id;
    btn.innerHTML =
      '<svg class="ic" viewBox="0 0 24 24" style="width:15px;height:15px"><use href="#i-flash"/></svg>' +
      '<span class="sv-n"></span><span class="nb-count"></span>';
    btn.querySelector('.sv-n').textContent = v.name;
    btn.querySelector('.nb-count').textContent = count;
    btn.title = (v.mode === 'table' ? '表格' : '看板') + ' · ' + (v.include || []).map(t => '#' + t).join(' ');
    list.appendChild(btn);
  }
}

/* ---------- 激活/退出 ---------- */
function svOpen(id) {
  if (!svById(id)) return;
  svActiveId = id;
  const app = document.getElementById('app');
  app.classList.add('sv-mode');
  document.getElementById('svWorkspace').hidden = false;
  svRenderSidebar();
  svRenderWorkspace();
}

function svClose() {
  svActiveId = null;
  document.getElementById('app').classList.remove('sv-mode');
  document.getElementById('svWorkspace').hidden = true;
  svRenderSidebar();
  renderNotes();
}

function svRenderWorkspace() {
  const v = svById(svActiveId);
  if (!v) { svClose(); return; }
  const ws = document.getElementById('svWorkspace');
  const notes = svNotesOf(v);
  const inc = v.include || [];
  ws.innerHTML =
    '<div class="sv-head">' +
      '<button class="ghost-btn sm" id="svBack">← 返回</button>' +
      '<b></b>' +
      '<span class="sv-meta"></span>' +
      '<span style="flex:1"></span>' +
      '<div class="sv-mode-sw">' +
        '<button data-sv-mode="board" title="看板（按标签分组）">看板</button>' +
        '<button data-sv-mode="table" title="表格">表格</button>' +
      '</div>' +
      '<button class="ghost-btn sm sv-groupsw" id="svGroupSw" title="表格按标签分组（组头点击可折叠）" hidden>按标签分组</button>' +
      '<button class="ghost-btn sm" id="svEdit">编辑条件</button>' +
      '<button class="icon-btn" id="svDelete" title="删除此智能视图" aria-label="删除此智能视图" style="color:var(--danger)"><svg class="ic"><use href="#i-trash"/></svg></button>' +
    '</div>' +
    '<div class="sv-body" style="flex:1;min-height:0;display:flex;flex-direction:column"></div>';
  ws.querySelector('.sv-head b').textContent = v.name;
  const cond = (inc.length ? '含标签：' + inc.map(t => '#' + t).join('、') + (v.match === 'all' ? '（全部）' : '') : '全部笔记') +
    ((v.exclude || []).length ? ' · 排除：' + v.exclude.map(t => '#' + t).join('、') : '') +
    (v.days ? ' · 近 ' + v.days + ' 天' : '');
  ws.querySelector('.sv-meta').textContent = cond + ' · ' + notes.length + ' 篇';
  ws.querySelectorAll('.sv-mode-sw button').forEach(b => b.classList.toggle('on', b.dataset.svMode === v.mode));
  // Round44：表格分组开关（仅表格形态可见；视图定义内持久化）
  const gsw = ws.querySelector('#svGroupSw');
  gsw.hidden = v.mode !== 'table';
  gsw.classList.toggle('on', !!v.group);
  gsw.addEventListener('click', () => {
    v.group = v.group ? 0 : 1;
    svPersist();
    svRenderWorkspace();
  });
  const body = ws.querySelector('.sv-body');
  if (v.mode === 'table') svRenderTable(body, notes, v);
  else svRenderBoard(body, notes, v);
}

/* ---------- 看板 ---------- */
function svRenderBoard(body, notes, v) {
  const board = document.createElement('div');
  board.className = 'sv-board';
  const inc = v.include || [];
  const cols = inc.concat((svTempCols[svActiveId] || []).filter(t => !inc.includes(t)));
  const placed = new Set();
  for (const tag of cols) {
    const colNotes = notes.filter(n => (n.tags || []).includes(tag) && !placed.has(n.id));
    colNotes.forEach(n => placed.add(n.id));
    board.appendChild(svBuildCol(tag, colNotes, v));
  }
  // 溢出列：命中筛选但不属于任何列的笔记
  const rest = notes.filter(n => !placed.has(n.id));
  if (rest.length) board.appendChild(svBuildCol('', rest, v));
  // 「＋加入分组」：点选当前未成列的标签临时插列
  const hotTags = allTags().filter(([t]) => !cols.includes(t)).sort((a, b) => b[1] - a[1]).slice(0, 6);
  const add = document.createElement('button');
  add.className = 'sv-addcol';
  add.textContent = '＋ 加入分组';
  add.title = hotTags.length ? '可选：' + hotTags.map(([t]) => '#' + t).join(' ') : '暂无其他标签';
  add.addEventListener('click', () => {
    if (!hotTags.length) { toast('没有其他标签可加入'); return; }
    const t = hotTags[0][0];
    (svTempCols[svActiveId] = svTempCols[svActiveId] || []).push(t);
    svRenderWorkspace();
  });
  board.appendChild(add);
  body.appendChild(board);
}

function svBuildCol(tag, colNotes, v) {
  const col = document.createElement('div');
  col.className = 'sv-col';
  col.dataset.tag = tag;
  const hue = tag ? tagHue(tag) : 0;
  col.innerHTML =
    '<div class="sv-col-h"><span class="sv-dot" style="background:' + (tag ? 'hsl(' + hue + ',70%,55%)' : 'var(--text-3)') + '"></span>' +
    '<b></b><span class="sv-cnt">' + colNotes.length + '</span></div>' +
    '<div class="sv-col-body"></div>';
  col.querySelector('b').textContent = tag ? '#' + tag : '未分组';
  const bodyEl = col.querySelector('.sv-col-body');
  for (const n of colNotes) {
    const card = document.createElement('div');
    card.className = 'sv-card';
    card.draggable = true;
    card.dataset.noteId = n.id;
    card.dataset.fromTag = tag;
    const snippet = String(n.content || '').split('\n').map(l => l.trim())
      .find(l => l && !/^(```|>|---|\*\*\*|___|#)/.test(l)) || '（空）';
    card.innerHTML =
      '<div class="t"></div><div class="s"></div>' +
      '<div class="m"><span>🕒 ' + relativeTime(n.updatedAt) + '</span>' +
      (n.pinned ? '<span title="置顶">📌</span>' : '') + '</div>';
    card.querySelector('.t').textContent = n.title || '无标题笔记';
    card.querySelector('.s').textContent = snippet.slice(0, 60);
    card.addEventListener('click', () => { svClose(); openNote(n.id); });
    card.addEventListener('dragstart', (e) => {
      e.dataTransfer.setData('text/plain', JSON.stringify({ noteId: n.id, fromTag: tag }));
      e.dataTransfer.effectAllowed = 'move';
    });
    bodyEl.appendChild(card);
  }
  col.addEventListener('dragover', (e) => { e.preventDefault(); col.classList.add('sv-drop'); });
  col.addEventListener('dragleave', () => col.classList.remove('sv-drop'));
  col.addEventListener('drop', (e) => {
    e.preventDefault();
    col.classList.remove('sv-drop');
    let payload = null;
    try { payload = JSON.parse(e.dataTransfer.getData('text/plain')); } catch (err) { return; }
    if (!payload || !payload.noteId) return;
    svDragRetag(payload.noteId, payload.fromTag, tag, v);
  });
  return col;
}

/* 拖卡跨列 = 改标签：移除来源列标签、加入目标列（乐观更新，保存失败由既有 toast 兜底） */
function svDragRetag(noteId, fromTag, toTag, v) {
  const n = noteById(noteId);
  if (!n) return;
  if (fromTag === toTag) return;
  const tags = new Set(n.tags || []);
  if (fromTag) tags.delete(fromTag);
  if (toTag) tags.add(toTag);
  n.tags = Array.from(tags);
  n.updatedAt = Date.now();
  markNote(noteId);
  scheduleSave();
  scheduleListRefresh();
  svRenderWorkspace();
}

/* ---------- 表格（Round44 起在 smart-views-table.js：分组折叠+汇总） ---------- */

/* ---------- 新建/编辑弹窗 ---------- */
function svOpenEditor(viewId) {
  const v = viewId ? svById(viewId) : { id: 'sv' + Date.now().toString(36), name: '', match: 'any', include: [], exclude: [], days: 0, mode: 'board' };
  if (!viewId) smartViews.push(v);
  const allTagNames = allTags().map(([t]) => t).sort((a, b) => a.localeCompare(b, 'zh'));
  const mask = document.createElement('div');
  mask.className = 'modal-mask';
  mask.innerHTML =
    '<div class="modal" style="width:520px" role="dialog" aria-modal="true">' +
      '<h3>' + (viewId ? '编辑智能视图' : '新建智能视图') + '</h3>' +
      '<div class="sv-form-row"><span>名称</span><input class="modal-input" id="svfName" value=""></div>' +
      '<div class="sv-form-row"><span>含标签</span><div class="sv-chips" id="svfInc"></div></div>' +
      '<div class="sv-form-row"><span>匹配</span><div class="sv-chips" id="svfMatch">' +
        '<span class="sv-chip" data-m="any">任一标签即可</span><span class="sv-chip" data-m="all">须包含全部</span></div></div>' +
      '<div class="sv-form-row"><span>排除标签</span><div class="sv-chips" id="svfEx"></div></div>' +
      '<div class="sv-form-row"><span>更新时间</span><div class="sv-chips" id="svfDays">' +
        '<span class="sv-chip" data-d="0">全部</span><span class="sv-chip" data-d="30">近 30 天</span>' +
        '<span class="sv-chip" data-d="7">近 7 天</span><span class="sv-chip" data-d="1">今天</span></div></div>' +
      '<div class="sv-form-row"><span>默认形态</span><div class="sv-chips" id="svfMode">' +
        '<span class="sv-chip" data-m="board">看板（按标签分组）</span><span class="sv-chip" data-m="table">表格</span></div></div>' +
      '<div class="modal-info">看板中拖动卡片到其他列 = 改笔记标签（可撤销）。视图定义保存在本机。</div>' +
      '<div class="modal-actions">' +
        '<button class="ghost-btn" id="svfCancel">取消</button>' +
        '<button class="ghost-btn primary" id="svfSave">保存视图</button>' +
      '</div>' +
    '</div>';
  document.body.appendChild(mask);
  const $ = (s) => mask.querySelector(s);
  $('#svfName').value = v.name;
  const chip = (text, on, cls, extra) => {
    const s = document.createElement('span');
    s.className = 'sv-chip' + (cls ? ' ' + cls : '') + (on ? ' on' : '');
    s.textContent = text;
    Object.assign(s.dataset, extra || {});
    return s;
  };
  const incBox = $('#svfInc'), exBox = $('#svfEx');
  for (const t of allTagNames) {
    incBox.appendChild(chip('#' + t, (v.include || []).includes(t), '', { tag: t }));
    exBox.appendChild(chip('#' + t, (v.exclude || []).includes(t), 'ex', { tag: t }));
  }
  const syncChips = (box, key) => box.addEventListener('click', (e) => {
    const c = e.target.closest('.sv-chip');
    if (!c) return;
    c.classList.toggle('on');
    if (key === 'inc') v.include = Array.from(box.querySelectorAll('.on')).map(x => x.dataset.tag);
    if (key === 'ex') v.exclude = Array.from(box.querySelectorAll('.on')).map(x => x.dataset.tag);
  });
  syncChips(incBox, 'inc');
  syncChips(exBox, 'ex');
  const seg = (boxSel, attr, key) => $(boxSel).addEventListener('click', (e) => {
    const c = e.target.closest('.sv-chip');
    if (!c) return;
    $(boxSel).querySelectorAll('.sv-chip').forEach(x => x.classList.toggle('on', x === c));
    v[key] = attr === 'd' ? Number(c.dataset.d) : c.dataset[attr];
  });
  seg('#svfMatch', 'm', 'match');
  seg('#svfDays', 'd', 'days');
  seg('#svfMode', 'm', 'mode');
  $('#svfCancel').addEventListener('click', () => {
    if (!viewId) smartViews = smartViews.filter(x => x.id !== v.id); // 取消新建：撤掉占位
    mask.remove();
  });
  mask.addEventListener('click', (e) => { if (e.target === mask) $('#svfCancel').click(); });
  $('#svfSave').addEventListener('click', () => {
    v.name = ($('#svfName').value || '').trim() || '未命名视图';
    svPersist();
    mask.remove();
    svRenderSidebar();
    svOpen(v.id);
    toast('智能视图已保存');
  });
}
