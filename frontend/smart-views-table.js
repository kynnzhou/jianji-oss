'use strict';

const svTableFold = {};  // viewId -> Set(组名)

/* 与看板同语义：每篇笔记归入第一个命中列（include 优先、临时列其次），剩下的进「未分组」 */
function svGroups(notes, v, includeEmpty = false) {
  const inc = v.include || [];
  const cols = inc.concat((svTempCols[svActiveId] || []).filter(t => !inc.includes(t)));
  const placed = new Set();
  const groups = [];
  for (const tag of cols) {
    const rows = notes.filter(n => !placed.has(n.id) && (n.tags || []).includes(tag));
    rows.forEach(n => placed.add(n.id));
    if (includeEmpty || rows.length) groups.push({ tag, rows });
  }
  const rest = notes.filter(n => !placed.has(n.id));
  if (rest.length) groups.push({ tag: '', rows: rest });
  return groups;
}

function svRow(n, table) {
  const snippet = table ? '' : String(n.content || '').split('\n').map(l => l.trim())
    .find(l => l && !/^(```|>|---|\*\*\*|___|#)/.test(l)) || '（空）';
  return { id: n.id, title: n.title || '无标题笔记', updated: relativeTime(n.updatedAt),
    pinned: !!n.pinned, tags: n.tags || [], notebook: table ? notebookById(n.notebookId)?.name || '—' : '',
    snippet: snippet.slice(0, 60) };
}
