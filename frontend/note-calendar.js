'use strict';

// 时间轴视图：按创建日分组（今天在前），组内按时间正序
function renderTimeline(list, notes) {
  const groups = new Map(); // dayKey -> [{note, hhmm}]
  for (const n of notes) {
    const d = new Date(n.createdAt || n.updatedAt);
    const key = fmtDate(d);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push({ note: n, hhmm: fmtTime(d) });
  }
  const dayLabel = (key) => {
    const today = new Date();
    const t0 = fmtDate(today);
    if (key === t0) return '今天';
    const y = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
    const yk = fmtDate(y);
    if (key === yk) return '昨天';
    return key;
  };
  const rows = [];
  for (const key of [...groups.keys()].sort().reverse()) {
    const items = groups.get(key).sort((a,b) => (a.note.createdAt || 0) - (b.note.createdAt || 0));
    items.forEach(({note, hhmm}, i) => {
      const first = String(note.content || '').split('\n').find(line => line.trim());
      rows.push({id:note.id, title:note.title, time:hhmm, timeline:true, tags:[],
        snippet:first?.slice(0,60), heading:i ? '' : dayLabel(key), count:items.length});
    });
  }
  return {rows, timeline:true, empty:rows.length ? '' : '还没有笔记，用上方输入框记一条'};
}

// 日历视图：月网格（圆点=当天新建篇数，来自 /api/stats/daily）+ 选中日的笔记列表
function renderCalendar(list) {
  const today = new Date();
  if (!calYear) { calYear = today.getFullYear(); calMonth = today.getMonth(); }
  const first = new Date(calYear, calMonth, 1);
  const daysInMonth = new Date(calYear, calMonth + 1, 0).getDate();
  const lead = (first.getDay() + 6) % 7; // 周一为每列首行
  const todayKey = fmtDate(today);

  const days = Array.from({length:daysInMonth}, (_, i) => {
    const key = fmtDate(new Date(calYear, calMonth, i+1));
    return {key, count:calDataCache?.[key] || 0};
  });
  const rows = calSelected ? state.notes.filter(n => {
    const d = new Date(n.createdAt || 0);
    return fmtDate(d) === calSelected;
  }).sort((a,b) => (b.createdAt || 0) - (a.createdAt || 0)).map(n => noteRowData(n, !!activeTag || showAllNotes)) : [];
  // 缓存过期则后台拉取按日计数，到达后重渲染（首帧先画空格子不阻塞）
  if (!calDataCache || Date.now() - calDataAt > 60000) {
    apiFetch('/api/stats/daily').then(d => {
      const m = {};
      for (const x of (d.days || [])) m[x.day] = x.count;
      calDataCache = m;
      calDataAt = Date.now();
      if (midView === 'calendar') renderNotes();
    }).catch(() => { /* 拉不到就只显示无圆点的网格 */ });
  }
  return {rows, calendar:{year:calYear, month:calMonth+1, today:todayKey, selected:calSelected, lead, days},
    empty:calSelected && !rows.length ? calSelected+' 没有新建笔记' : ''};
}
