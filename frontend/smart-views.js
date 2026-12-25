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

function svSortNotes(notes, v) {
  const list = Array.isArray(notes) ? notes.slice() : [];
  const by = v && v.sortBy;
  if (!by || by === 'default') return list;
  const dir = v && v.sortDir === 'asc' ? 1 : -1;
  list.sort((a, b) => {
    let cmp = 0;
    if (by === 'updatedAt' || by === 'createdAt') {
      cmp = (Number(a[by] || 0) - Number(b[by] || 0)) * dir;
    } else if (by === 'title') {
      cmp = String(a.title || '').localeCompare(String(b.title || ''), 'zh') * dir;
    }
    if (cmp !== 0) return cmp;
    const u = Number(b.updatedAt || 0) - Number(a.updatedAt || 0);
    return u !== 0 ? u : String(a.id || '').localeCompare(String(b.id || ''));
  });
  return list;
}

function svSortLabel(v) {
  const by = v && v.sortBy;
  if (!by || by === 'default') return '';
  const asc = v && v.sortDir === 'asc';
  if (by === 'updatedAt') return '按更新时间（' + (asc ? '最早在前' : '最新在前') + '）';
  if (by === 'createdAt') return '按创建时间（' + (asc ? '最早在前' : '最新在前') + '）';
  if (by === 'title') return '按标题（' + (asc ? 'A → Z' : 'Z → A') + '）';
  return '';
}

function svNotesOf(v) {
  return svSortNotes(allNotesSorted().filter(n => svMatch(n, v)), v);
}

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
  if (typeof urlSyncPush === 'function') urlSyncPush();
}

function svClose() {
  svActiveId = null;
  document.getElementById('app').classList.remove('sv-mode');
  document.getElementById('svWorkspace').hidden = true;
  svRenderSidebar();
  renderNotes();
  if (typeof urlSyncPush === 'function') urlSyncPush();
}

function svRenderWorkspace() {
  const v = svById(svActiveId);
  if (!v) { svClose(); return; }
  const ws = document.getElementById('svWorkspace');
  const notes = svNotesOf(v);
  const inc = v.include || [];
  const cond = (inc.length ? '含标签：' + inc.map(t => '#' + t).join('、') + (v.match === 'all' ? '（全部）' : '') : '全部笔记') +
    ((v.exclude || []).length ? ' · 排除：' + v.exclude.map(t => '#' + t).join('、') : '') +
    (v.days ? ' · 近 ' + v.days + ' 天' : '') +
    (svSortLabel(v) ? ' · ' + svSortLabel(v) : '');
  const table = v.mode === 'table';
  const grouped = table && !!v.group;
  const groups = table && !grouped ? [{ tag: '', rows: notes }] : svGroups(notes, v, !table);
  const folded = svTableFold[v.id] || (svTableFold[v.id] = new Set());
  const cols = new Set(groups.map(g => g.tag));
  const hotTags = table ? [] : allTags().filter(([t]) => !cols.has(t)).sort((a,b) => b[1]-a[1]).slice(0,6).map(([t]) => t);
  JianjiWorkspace.smart(ws, {
    name: v.name, meta: cond + ' · ' + notes.length + ' 篇', table, grouped, hotTags, count: notes.length,
    groups: groups.map(g => ({ tag: g.tag, rows: g.rows.map(n => svRow(n, table)), folded: folded.has(g.tag) })),
    onOpen(id) { svClose(); openNote(id); },
    onToggle() { v.group = v.group ? 0 : 1; svPersist(); svRenderWorkspace(); },
    onFold(tag) { if (folded.has(tag)) folded.delete(tag); else folded.add(tag); svRenderWorkspace(); },
    onAdd() {
      if (!hotTags.length) { toast('没有其他标签可加入'); return; }
      (svTempCols[v.id] = svTempCols[v.id] || []).push(hotTags[0]);
      svRenderWorkspace();
    },
    onRetag(id, from, to) { svDragRetag(id, from, to, v); },
  });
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
/* ---------- 新建/编辑弹窗（Round63 起在 smart-view-editor.js：含排序条件） ---------- */
