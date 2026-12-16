/* =========================================================================
 * 简记 · smart-views-table.js —— 智能视图·表格形态（Round44 自 smart-views.js 拆出：
 * 该文件已贴 300 行上限，按组件拆分规则表格独立成模块）
 * 在原表格上加三件事（对标 Obsidian Bases 1.14.x 的高频小能力）：
 *  · 按标签分组（视图定义 v.group；组顺序与看板列一致：include + 临时列 + 未分组）
 *  · 组头折叠（会话态 svTableFold，不持久化）与组内计数
 *  · 表尾汇总行（共 N 篇 · M 组）
 * ========================================================================= */
'use strict';

const svTableFold = {};  // viewId -> Set(组名)

/* 与看板同语义：每篇笔记归入第一个命中列（include 优先、临时列其次），剩下的进「未分组」 */
function _svTableGroups(notes, v) {
  const inc = v.include || [];
  const cols = inc.concat((svTempCols[svActiveId] || []).filter(t => !inc.includes(t)));
  const placed = new Set();
  const groups = [];
  for (const tag of cols) {
    const rows = notes.filter(n => !placed.has(n.id) && (n.tags || []).includes(tag));
    rows.forEach(n => placed.add(n.id));
    if (rows.length) groups.push({ tag, rows });
  }
  const rest = notes.filter(n => !placed.has(n.id));
  if (rest.length) groups.push({ tag: '', rows: rest });
  return groups;
}

function _svTableRow(tr, n) {
  const nb = notebookById(n.notebookId);
  tr.innerHTML =
    '<td class="sv-t"></td>' +
    '<td class="sv-tags"></td>' +
    '<td></td>' +
    '<td style="color:var(--text-3)">' + relativeTime(n.updatedAt) + '</td>';
  tr.querySelector('.sv-t').textContent = n.title || '无标题笔记';
  const tagsEl = tr.querySelector('.sv-tags');
  for (const t of (n.tags || [])) {
    const s = document.createElement('span');
    s.className = 'note-tag';
    s.style.setProperty('--th', tagHue(t));
    s.textContent = '#' + t;
    tagsEl.appendChild(s);
  }
  tr.querySelector('td:nth-child(3)').textContent = nb ? nb.name : '—';
  tr.querySelector('.sv-t').addEventListener('click', () => { svClose(); openNote(n.id); });
}

function svRenderTable(body, notes, v) {
  const wrap = document.createElement('div');
  wrap.className = 'sv-table-wrap';
  const table = document.createElement('table');
  table.className = 'sv-table';
  table.innerHTML = '<thead><tr>' +
    '<th style="width:36%">标题</th><th>标签</th><th>笔记本</th><th style="width:110px">更新时间</th>' +
    '</tr></thead><tbody></tbody>';
  const tb = table.querySelector('tbody');
  let groupCount = 0;
  if (v.group) {
    const groups = _svTableGroups(notes, v);
    groupCount = groups.length;
    const folded = svTableFold[svActiveId] || (svTableFold[svActiveId] = new Set());
    for (const g of groups) {
      const isFold = folded.has(g.tag);
      const gh = document.createElement('tr');
      gh.className = 'sv-tgroup' + (isFold ? ' fold' : '');
      gh.innerHTML = '<th colspan="4"><span class="sv-chev">▾</span><span class="sv-gname"></span>' +
        '<span class="sv-gcnt">' + g.rows.length + ' 篇</span></th>';
      gh.querySelector('.sv-gname').textContent = g.tag ? '#' + g.tag : '未分组';
      gh.title = isFold ? '展开分组' : '折叠分组';
      gh.addEventListener('click', () => {
        if (folded.has(g.tag)) folded.delete(g.tag); else folded.add(g.tag);
        svRenderWorkspace();
      });
      tb.appendChild(gh);
      if (!isFold) {
        for (const n of g.rows) {
          const tr = document.createElement('tr');
          _svTableRow(tr, n);
          tb.appendChild(tr);
        }
      }
    }
  } else {
    for (const n of notes) {
      const tr = document.createElement('tr');
      _svTableRow(tr, n);
      tb.appendChild(tr);
    }
  }
  const foot = document.createElement('tfoot');
  foot.innerHTML = '<tr><th colspan="4"></th></tr>';
  foot.querySelector('th').textContent =
    '共 ' + notes.length + ' 篇' + (v.group ? ' · ' + groupCount + ' 组' : '');
  table.appendChild(foot);
  wrap.appendChild(table);
  body.appendChild(wrap);
}
