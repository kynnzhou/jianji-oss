/* =========================================================================
 * 简记 · history.js
 * 版本历史弹窗（Round51：每一版「来自哪里」+ 与对比对象的行内差异，
 * design/round51-history-source-diff.html 方案 A）。
 * 弹窗逻辑自 render.js 迁出（render.js 已超 300 行上限，不再往里堆）；
 * 差异计算在 history-diff.js（纯函数）。挂载点 index.html #historyModal，
 * 入口是编辑器「更多 → 历史版本」，三个按钮的绑定在 events-modals.js。
 * ========================================================================= */
'use strict';

let histRevs = [];          // 历史版本（新 → 旧），不含「当前版本」
let histCurSrc = '';        // 当前版本的来源名称（'' = 来源未记录）
let histSel = null;         // 选中的条目：{ kind: 'cur' } | { kind: 'rev', rev }
let histSelNoteId = '';     // 选中条目归属的笔记 id：回滚前校验，防止弹窗开着切笔记后跨篇回滚
let histLoadSeq = 0;        // 重入守卫：旧 openHistoryModal 的迟到回包不得渲染另一篇笔记的版本列表
let histRenderSeq = 0;      // 同上：切换选中项/视图后，旧的迟到渲染作废
let histView = 'content';   // 'content' | 'diff'：默认看内容，沿用上一次的选择（本次登录期内）
let histBase = 'cur';       // 对比对象：'cur' 当前版本 | 'newer' 较新一版 | 'older' 较旧一版
let histExpanded = {};      // 已点开的折叠段，按所选条目记
let histTexts = {};         // 已取回的全文：{ cur: 文本, r<版本id>: 文本 }

function histTextOf(note, title, content) {
  return (title || '无标题') + '\n\n' + (content || '');
}

// 列表（新 → 旧）：第一项是「当前版本」，其余是历史版本
function histEntries() {
  const note = currentNote();
  const head = note ? [{ kind: 'cur', id: 'cur', time: note.updatedAt,
                         len: (note.content || '').length, src: histCurSrc }] : [];
  return head.concat(histRevs.map(rv => ({ kind: 'rev', id: 'r' + rv.id, rev: rv,
                                           time: rv.createdAt, len: rv.charLen, src: rv.sourceText || '' })));
}

// 条目的显示名：「当前版本」或「版本 N」（最旧的一版是 1，与迁移前 render.js 的编号一致）
function histName(en) {
  if (!en) return '';
  if (en.kind === 'cur') return '当前版本';
  const entries = histEntries();
  return '版本 ' + (entries.length - entries.findIndex(x => x.id === en.id));
}

// 实际生效的对比对象。histBase 是记住的偏好；对所选版本不适用时退回「当前版本」：
//   · 最新一版的「较新一版」就是当前版本（与「对比：当前版本」重复）；
//   · 最旧一版没有「较旧一版」；切换选中项后偏好可能落空。
function histBaseOf(sel) {
  const entries = histEntries();
  const i = entries.findIndex(en => en.id === sel.id);
  if (histBase === 'newer' && i > 1) return { value: 'newer', entry: entries[i - 1] };
  if (histBase === 'older' && i >= 0 && i + 1 < entries.length) return { value: 'older', entry: entries[i + 1] };
  return { value: 'cur', entry: entries[0] || null };
}

// 条目在列表（新 → 旧）里的位置。条目对象每次 histEntries() 都是新造的，不能按引用比（indexOf 恒为 -1）
function histIndex(en) {
  return histEntries().findIndex(x => x.id === en.id);
}

// 取条目的全文（当前版本取本地状态；历史版本现取，取过就缓存）
function histText(en) {
  const key = en.kind === 'cur' ? 'cur' : en.id;
  if (histTexts[key] != null) return Promise.resolve(histTexts[key]);
  const noteId = histSelNoteId;
  return apiFetch('/api/notes/' + noteId + '/revisions/' + en.rev.id).then((d) => {
    const text = histTextOf(null, d.revision.title, d.revision.content);
    histTexts[key] = text;
    return text;
  });
}

function renderHistList() {
  const list = $('#revList');
  const entries = histEntries();
  if (entries.length <= 1) {
    list.innerHTML = '<div class="trash-empty">还没有历史版本<br>编辑保存后会自动留版本</div>';
    return;
  }
  list.innerHTML = '';
  entries.forEach((en) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'rev-item' + (histSel && histSel.id === en.id ? ' active' : '');
    b.innerHTML = '<span class="v">' + (en.kind === 'cur' ? '当前版本<span class="cur">正在使用</span>' : histName(en)) + '</span>' +
      '<div class="t">' + relativeTime(en.time) + ' · ' + en.len + ' 字</div>' +
      '<div class="src' + (en.src ? '' : ' unknown') + '">' + (en.src ? '来自 ' + esc(en.src) : '来源未记录') + '</div>';
    b.addEventListener('click', () => selectHistory(en));
    list.appendChild(b);
  });
}

function renderHistToolbar(sel, base) {
  const seg = $('#revViewSeg');
  const baseSel = $('#revBase');
  const canDiff = !!sel && sel.kind === 'rev';
  seg.hidden = !canDiff;                 // 「当前版本」就是最新，没有可比的对象
  baseSel.disabled = !canDiff;
  if (!canDiff) { $('#revSum').textContent = ''; return; }
  const entries = histEntries();
  const i = entries.findIndex(en => en.id === sel.id);
  // 「较新一版」对最新一版就是当前版本（重复项），「较旧一版」对最旧一版不存在
  for (const opt of Array.from(baseSel.options)) {
    opt.disabled = opt.value === 'newer' ? i <= 1 : (opt.value === 'older' && i + 1 >= entries.length);
  }
  baseSel.value = histBaseOf(sel).value;
  seg.querySelectorAll('button').forEach((b) => {
    b.classList.toggle('on', b.dataset.view === histView);
    b.disabled = b.dataset.view === 'diff' && !base;
  });
  const sum = $('#revSum');
  if (histView !== 'diff') { sum.textContent = ''; return; }
  if (!base) { sum.textContent = '没有可比的版本'; return; }
  // 一律按时间顺序读：「相比（较早的）A，（较晚的）B 新增 x 行、删掉 y 行」
  const selIsOlder = histIndex(base) < i;
  const older = selIsOlder ? sel : base, newer = selIsOlder ? base : sel;
  const c = JJDiff.counts(JJDiff.diffLines(histTexts[older.kind === 'cur' ? 'cur' : older.id],
                                            histTexts[newer.kind === 'cur' ? 'cur' : newer.id]));
  sum.innerHTML = '相比' + esc(histName(older)) + '，' + esc(histName(newer)) +
    ' <b class="add">+' + c.add + '</b> <b class="del">−' + c.del + '</b> 行';
}

async function renderHistory() {
  const pv = $('#revPreview');
  const seq = ++histRenderSeq;
  const sel = histSel;
  renderHistList();
  if (!sel) { JJEd.mountReadonly(pv, '选择左侧版本预览'); $('#btnHistRestore').disabled = true; return; }
  const note = currentNote();
  if (!note || note.id !== histSelNoteId) return;
  $('#btnHistRestore').disabled = true;
  const base = histBaseOf(sel).entry;
  const wantDiff = histView === 'diff' && sel.kind === 'rev' && !!base;
  try {
    await Promise.all((wantDiff ? [sel, base] : [sel]).map(en => histText(en)));
    // 迟到响应守卫（审计）：预览与回滚目标必须一致——切了笔记或改了选中项就丢弃
    if (seq !== histRenderSeq || histSel !== sel) return;
    renderHistToolbar(sel, base);
    if (wantDiff) {
      const key = en => (en.kind === 'cur' ? 'cur' : en.id);
      const selIsOlder = histIndex(base) < histIndex(sel); // a（旧）→ b（新）：新增的行来自较晚的那一版
      const ops = JJDiff.diffLines(histTexts[key(selIsOlder ? sel : base)], histTexts[key(selIsOlder ? base : sel)]);
      pv.innerHTML = JJDiff.renderDiffHtml(ops, !!histExpanded[sel.id]);
      pv.querySelectorAll('.dl-skip').forEach((btn) => btn.addEventListener('click', () => {
        histExpanded[sel.id] = true;
        renderHistory();
      }));
    } else {
      JJEd.mountReadonly(pv, histTexts[sel.kind === 'cur' ? 'cur' : sel.id]); // Round35 B1：只读高亮视图
    }
    $('#btnHistRestore').disabled = sel.kind === 'cur';
  } catch (e) {
    if (seq !== histRenderSeq || histSel !== sel) return;
    JJEd.mountReadonly(pv, '加载失败：' + (e.message || ''));
  }
}

function selectHistory(en) {
  histSel = en;
  histSelNoteId = currentNote() ? currentNote().id : '';
  histExpanded = {};
  renderHistory();
}

async function openHistoryModal() {
  const note = currentNote();
  if (!note) { toast('先选择一篇笔记'); return; }
  const seq = ++histLoadSeq;
  histRenderSeq++; // 作废在途的渲染
  $('#histNoteTitle').textContent = note.title;
  histSel = null;
  histSelNoteId = note.id;
  histRevs = [];
  histCurSrc = '';
  histTexts = {};
  histExpanded = {};
  $('#historyModal').hidden = false;
  $('#btnHistRestore').disabled = true;
  $('#revList').innerHTML = '<div class="trash-empty">加载中…</div>';
  JJEd.mountReadonly($('#revPreview'), '加载中…');
  renderHistToolbar(null, null);
  try {
    const d = await apiFetch('/api/notes/' + note.id + '/revisions');
    if (seq !== histLoadSeq) return; // 期间被新的打开/切换作废
    histRevs = d.items || [];
    histCurSrc = (d.current && d.current.sourceText) || '';
    histTexts = { cur: histTextOf(note, note.title, note.content) };
    // 默认选中最新的一个历史版本：打开就能看到「相比当前版本改了什么」；没有历史版本就看当前版本
    selectHistory(histEntries()[Math.min(1, histEntries().length - 1)]);
  } catch (e) {
    if (seq !== histLoadSeq) return; // 迟到的失败同样不能盖掉新一次打开的列表
    $('#revList').innerHTML = '<div class="trash-empty">加载失败：' + esc(e.message || '') + '</div>';
  }
}

async function restoreRevision() {
  const note = currentNote();
  if (!note || !histSel || histSel.kind !== 'rev') return;
  const rv = histSel.rev;
  if (histSelNoteId !== note.id) { toast('选中版本不属于当前笔记，请重新选择'); return; }
  const ok = await uiConfirm({
    title: '回滚历史版本？',
    message: '将回滚到 ' + relativeTime(rv.createdAt) + ' 的版本。当前内容会先自动保存为一个历史版本（可再撤销）。',
    confirmText: '回滚',
  });
  if (!ok) return;
  try {
    const d = await apiFetch('/api/notes/' + note.id + '/revisions/' + rv.id + '/restore', { method: 'POST' });
    const idx = state.notes.findIndex(n => n.id === note.id);
    if (idx >= 0) state.notes[idx] = d.note; // updatedAt 已变，覆盖本地
    markNote(d.note.id);
    save();
    renderAll();
    $('#historyModal').hidden = true;
    toast('已回滚；回滚前的内容已存为历史版本');
  } catch (e) {
    toast(e.message || '回滚失败');
  }
}

document.addEventListener('DOMContentLoaded', () => {
  $('#revViewSeg').addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b || b.disabled) return;
    histView = b.dataset.view;
    renderHistory();
  });
  $('#revBase').addEventListener('change', (e) => {
    histBase = e.target.value;
    histView = 'diff'; // 换对比对象 = 想看差异
    renderHistory();
  });
});
