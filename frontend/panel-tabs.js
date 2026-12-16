/* =========================================================================
 * 简记 · panel-tabs.js
 * Round31 W2（design/round31-web-w2.html A 节）：第四栏通用上下文面板。
 * 五 tab（AI/大纲/反链/相关/图谱）——AI 容器里是既有 chat 四段（零改动），
 * 反链/相关容器是 render.js 原面板 DOM 的静态新家（数据管线不变），
 * 大纲为本批新增（正文 # 标题 → 点击跳编辑器对应行），图谱 tab=统计卡+全屏入口。
 * 普通脚本全局作用域；加载顺序见 index.html。
 * ========================================================================= */
'use strict';

let _ctxTab = 'ai';

function ctxSwitchTab(name) {
  const tabs = document.querySelectorAll('#ctxTabs .ctx-tab');
  if (!tabs.length) return;
  if (![...tabs].some(b => b.dataset.ctx === name)) name = 'ai';
  _ctxTab = name;
  tabs.forEach(b => {
    const on = b.dataset.ctx === name;
    b.classList.toggle('on', on);
    b.setAttribute('aria-selected', String(on));
    b.tabIndex = on ? 0 : -1;
    b.id = 'ctx-tab-' + b.dataset.ctx;
    b.setAttribute('aria-controls', 'ctx-page-' + b.dataset.ctx);
  });
  document.querySelectorAll('#paneChat .ctx-page').forEach(p => {
    p.hidden = p.dataset.page !== name;
    p.id = 'ctx-page-' + p.dataset.page;
    p.setAttribute('role', 'tabpanel');
    p.setAttribute('aria-labelledby', 'ctx-tab-' + p.dataset.page);
  });
  try { localStorage.setItem(userStorageKey('jianji.ctxTab'), name); } catch (e) { /* 忽略隐私模式 */ }
  if (typeof syncWorkspaceLayout === 'function') syncWorkspaceLayout();
  refreshContextPage();
}

function refreshContextPage() {
  if (typeof workspaceContextOpen === 'function' && !workspaceContextOpen()) return;
  const name = _ctxTab;
  if (name === 'outline') renderOutline();
  if (name === 'related') {
    const panel = $('#relatedPanel');
    if (panel && !panel.dataset.loaded && currentNote()) {
      panel.dataset.loaded = '1';
      loadRelatedNotes(panel);
    }
  }
}

// 供其他模块切 tab（后续深链/入口用）
function ctxOpenTab(name) { ctxSwitchTab(name); }

// Round31 W2：tab 徽标（render.js/events-list.js 在数据回来时调用；0 隐藏）
function setCtxBadge(name, count) {
  const el = $('#bdg' + name.charAt(0).toUpperCase() + name.slice(1));
  if (!el) return;
  const n = Number(count) || 0;
  el.hidden = n <= 0;
  el.textContent = String(n);
}

/* ------------------------- 大纲 ------------------------- */
function _outlineHeadings(content, depth = 3) {
  const out = [];
  const lines = String(content || '').split('\n');
  let inFence = false;
  lines.forEach((line, i) => {
    if (inFence ? /^```/.test(line.trim()) : markdownFenceOpen(line)) { inFence = !inFence; return; }
    if (inFence) return;
    const m = line.match(/^(#{1,6})\s+(.+?)\s*$/);
    if (m && m[1].length <= depth) out.push({ level: m[1].length, text: m[2].replace(/\s+#+$/, ''), line: i });
  });
  return out;
}

function renderOutline() {
  const box = $('#outlineList');
  const note = currentNote();
  if (!box) return;
  if (!note) {
    box.innerHTML = '<div class="ctx-empty">打开一篇笔记后这里显示大纲</div>';
    return;
  }
  const hs = _outlineHeadings(note.content);
  if (!hs.length) {
    box.innerHTML = '<div class="ctx-empty">正文还没有 # 标题<br>在正文里用 ## 书写标题即可生成大纲</div>';
    return;
  }
  box.innerHTML = '';
  hs.forEach(h => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'o-item' + (h.level === 2 ? ' l2' : h.level === 3 ? ' l3' : '');
    b.textContent = h.text;
    b.dataset.line = h.line;
    b.title = '跳到「' + h.text + '」';
    b.addEventListener('click', () => _outlineJump(h.line));
    box.appendChild(b);
  });
}

function _outlineJump(line) {
  const body = $('#editorBody');
  const note = currentNote();
  if (!note || !body) return;
  // 移动端先揭开正文，预览保持阅读模式，分屏两侧分别按真实几何定位。
  showMobilePane('editor');
  const preview = body.querySelector('.preview');
  const reading = body.classList.contains('mode-preview');
  const heading = !body.classList.contains('mode-edit') && preview?.querySelector('[data-heading-line="' + line + '"]');
  clearTimeout(preview?._modeSyncTimer);
  syncPause(350);
  if (!reading && JJEd.has()) {
    JJEd.focus();
    revealEditorHeading(line);
  }
  if (heading) {
    wikiAlignHeading(preview, heading);
    preview._wikiPosition = reading ? { line, top: preview.scrollTop, content: note.content } : null;
  } else if (reading) {
    toast('正文已变化，请重新选择章节');
    return;
  }
  for (const item of document.querySelectorAll('#outlineList .o-item')) {
    if (item.dataset.line === String(line)) item.setAttribute('aria-current', 'location');
    else item.removeAttribute('aria-current');
  }
}

function revealEditorHeading(line) {
  const { start, end } = JJEd.lineBounds(line);
  const sc = JJEd.scroller();
  if (!sc) { JJEd.setSel(start, end); return; }
  const EditorView = window.JJCM6Lib?.EditorView;
  const view = EditorView?.findFromDOM(sc);
  if (view) {
    view.dispatch({ selection: { anchor: start, head: end }, effects: EditorView.scrollIntoView(start, { y: 'center' }) });
  } else {
    JJEd.setSel(start, end);
    const rect = JJEd.caretRect(start);
    if (rect) sc.scrollTop += rect.top - sc.getBoundingClientRect().top - sc.clientHeight / 3;
  }
}

/* ------------------------- 装配 ------------------------- */
document.addEventListener('DOMContentLoaded', () => {
  const tabs = $('#ctxTabs');
  if (!tabs) return;
  tabs.addEventListener('click', (e) => {
    const b = e.target.closest ? e.target.closest('.ctx-tab') : null;
    if (b) ctxSwitchTab(b.dataset.ctx);
  });
  tabs.addEventListener('keydown', e => {
    const buttons = [...tabs.querySelectorAll('.ctx-tab:not([hidden])')];
    const i = buttons.indexOf(e.target);
    if (i < 0) return;
    const n = buttons.length;
    const next = { ArrowRight: (i + 1) % n, ArrowLeft: (i + n - 1) % n, Home: 0, End: n - 1 }[e.key];
    if (next == null) return;
    e.preventDefault();
    buttons[next].click();
    buttons[next].focus();
  });
  $('#paneChat').addEventListener('click', e => {
    const row = e.target.closest('.backlink-item[data-id]');
    if (row) openNote(row.dataset.id);
  });
  const gbtn = $('#btnOpenGraphTab');
  if (gbtn) gbtn.addEventListener('click', () => openGraph());

  // 恢复上次所在 tab
  let saved = 'ai';
  try { saved = localStorage.getItem(userStorageKey('jianji.ctxTab')) || 'ai'; } catch (e) { /* 忽略 */ }
  ctxSwitchTab(saved);

  // 笔记切换/正文变化 → 大纲与相关徽标联动
  // 相关面板随笔记切换重置（原折叠条是展开时才检索的懒加载语义，保持一致）
  const _origRenderEditor = renderEditor;
  renderEditor = function () {
    _origRenderEditor();
    const rp = $('#relatedPanel');
    if (rp) {
      rp.dataset.loaded = '';
      rp.textContent = currentNote() ? '' : '选择一篇笔记后查看相关笔记';
    }
    if (!currentNote()) $('#backlinkPanel').textContent = '选择一篇笔记后查看反链';
    setCtxBadge('related', 0);
    $('#gsRelated').textContent = '0';
    if (!currentNote()) {
      setCtxBadge('backlinks', 0);
      $('#gsBacklinks').textContent = $('#gsOutgoing').textContent = '0';
    }
    refreshContextPage();
  };
  const body = $('#editorBody');
  if (body) {
    let t = 0;
    body.addEventListener('input', () => {
      clearTimeout(t);
      t = setTimeout(() => { if (_ctxTab === 'outline') refreshContextPage(); }, 600);
    });
  }
});
