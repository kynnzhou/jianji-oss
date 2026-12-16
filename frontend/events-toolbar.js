/* =========================================================================
 * 简记 · events-toolbar.js
 * Round28 W1（design/round28-web-w1.html A/C 两节）：
 *   ① 选中浮动格式工具栏——编辑/分屏态选区稳定 200ms 后浮出，按钮全量复用
 *      events.js 的 execFormat()（execCommand 写入，原生撤销栈安全）；
 *   ② 行首「+」插入菜单——鼠标进入正文左装订区，所在行行首出现 +，菜单 7 项，
 *      插入落在该行行首，同样走 editorInsert/prefixLines 撤销安全路径。
 * 两者互斥；≤768px 与预览态均不启用。普通脚本全局作用域，依赖
 * events-editfmt.js 的 execFormat/prefixLines/afterToolbarEdit 与 cm6-editor.js
 * 的 JJEd 门面（选区/光标像素/行几何全走门面，CM6 与 textarea 后备共用）。
 * ========================================================================= */
'use strict';

let _ftBar = null;       // 浮动格式条（动态建，body 直挂）
let _ftTimer = 0;
let _ftSaved = null;     // { start, end } 打开时锁定的选区
let _plusBtn = null;     // 行首 + 按钮
let _insMenu = null;     // 插入菜单
let _insLine = -1;       // 菜单/按钮当前锚定的行号

function _edOverlayDisabled() {
  if (window.matchMedia && window.matchMedia('(max-width: 768px)').matches) return true;
  const b = document.getElementById('editorBody');
  return !b || b.className.indexOf('mode-preview') >= 0;
}

function edOverlayCloseAll() {
  clearTimeout(_ftTimer);
  if (_ftBar) _ftBar.hidden = true;
  _ftSaved = null;
  if (_plusBtn) _plusBtn.hidden = true;
  if (_insMenu) _insMenu.remove();
  _insMenu = null;
  _insLine = -1;
}

// 全局 Esc 链的最顶层消费方：返回 true 表示吃掉了这次 Esc
function edOverlayEsc() {
  if (_insMenu) { edOverlayCloseAll(); return true; }
  if (_ftBar && !_ftBar.hidden) { edOverlayCloseAll(); return true; }
  return false;
}

/* ---------- ① 选中浮动格式工具栏 ---------- */
function _ftEnsure() {
  if (_ftBar) return;
  _ftBar = document.createElement('div');
  _ftBar.className = 'ft-bar';
  _ftBar.hidden = true;
  // 与 index.html 编辑工具栏同一组按钮/图标/标题（A 节规格：粗斜删码｜链接内链）
  _ftBar.innerHTML =
    '<button type="button" class="tb" data-cmd="bold" title="粗体 (Ctrl+B)"><svg class="ic" viewBox="0 0 24 24"><use href="#i-bold"/></svg></button>' +
    '<button type="button" class="tb" data-cmd="italic" title="斜体 (Ctrl+I)"><svg class="ic" viewBox="0 0 24 24"><use href="#i-italic"/></svg></button>' +
    '<button type="button" class="tb" data-cmd="strike" title="删除线 (Ctrl+Shift+X)"><svg class="ic" viewBox="0 0 24 24"><use href="#i-strike"/></svg></button>' +
    '<button type="button" class="tb" data-cmd="highlight" title="高亮（六色）"><svg class="ic" viewBox="0 0 24 24"><use href="#i-highlight"/></svg></button>' +
    '<button type="button" class="tb" data-cmd="inlinecode" title="行内代码 (Ctrl+`)"><svg class="ic" viewBox="0 0 24 24"><use href="#i-code"/></svg></button>' +
    '<span class="tb-sep"></span>' +
    '<button type="button" class="tb" data-cmd="link" title="链接 (Ctrl+K)"><svg class="ic" viewBox="0 0 24 24"><use href="#i-link"/></svg></button>' +
    '<button type="button" class="tb" data-cmd="wikilink" title="笔记内链 [[ ]]"><span class="tb-mono">[[ ]]</span></button>' +
    '<span class="tb-sep"></span>' +
    '<button type="button" class="tb ft-ai" data-cmd="airewrite" title="AI 改写所选文字"><svg class="ic" viewBox="0 0 24 24"><use href="#i-sparkles"/></svg></button>';
  // mousedown 阻止默认，避免点击按钮时 textarea 选区塌掉
  _ftBar.addEventListener('mousedown', (e) => e.preventDefault());
  _ftBar.addEventListener('click', (e) => {
    const btn = e.target.closest ? e.target.closest('[data-cmd]') : null;
    if (!btn) return;
    if (!JJEd.has() || !_ftSaved) return;
    if (btn.dataset.cmd === 'highlight') {
      JJEd.focus();
      JJEd.setSel(_ftSaved.start, _ftSaved.end);
      openHlPalette(btn); // Round42：弹六色色板（选区已复原）
      return;
    }
    if (btn.dataset.cmd === 'airewrite') {
      aiRewriteStart(_ftSaved); // Round31 W2：行内改写（ai-rewrite.js）
      return;
    }
    JJEd.focus();
    JJEd.setSel(_ftSaved.start, _ftSaved.end); // 复原选区再交给既有格式化
    execFormat(btn.dataset.cmd);
    edOverlayCloseAll();
  });
  document.body.appendChild(_ftBar);
  // 速赢批 A3：格式条建好后立即套用 AI 入口联动（未配置时隐藏 AI 改写项）
  if (typeof applyAiEntryState === 'function') applyAiEntryState();
}

function _ftShow() {
  if (_edOverlayDisabled()) return;
  if (!JJEd.has() || !JJEd.isFocused()) return;
  const s = JJEd.getSel();
  if (s.start === s.end) { if (_ftBar) _ftBar.hidden = true; return; }
  _ftSaved = { start: s.start, end: s.end };
  _plusHide();
  _ftEnsure();
  const p1 = JJEd.caretRect(s.start), p2 = JJEd.caretRect(s.end);
  if (!p1 || !p2) return;
  _ftBar.classList.remove('below');
  _ftBar.hidden = false; // 先显示才有尺寸可量
  const w = _ftBar.offsetWidth || 220, h = _ftBar.offsetHeight || 38;
  const r = JJEd.hostRect();
  const topLine = Math.min(p1.top, p2.top), botLine = Math.max(p1.bottom, p2.bottom);
  let top = topLine - h - 8;
  if (top < r.top + 4) { top = botLine + 8; _ftBar.classList.add('below'); } // 贴顶翻到选区下方
  const midX = (p1.left + p2.left) / 2;
  let left = midX - w / 2;
  left = Math.max(r.left + 4, Math.min(left, r.right - w - 4));
  _ftBar.style.top = top + 'px';
  _ftBar.style.left = left + 'px';
}

function _ftSchedule() {
  clearTimeout(_ftTimer);
  _ftTimer = setTimeout(_ftShow, 200);
}

/* ---------- ② 行首「+」插入菜单 ---------- */
function _plusHide() {
  if (_plusBtn) _plusBtn.hidden = true;
}

function _plusEnsure() {
  if (_plusBtn) return;
  _plusBtn = document.createElement('button');
  _plusBtn.type = 'button';
  _plusBtn.className = 'plus-gutter';
  _plusBtn.title = '在此行插入';
  _plusBtn.setAttribute('aria-label', '在此行插入');
  _plusBtn.hidden = true;
  _plusBtn.innerHTML = '<svg class="ic" style="width:13px;height:13px"><use href="#i-plus"/></svg>';
  _plusBtn.addEventListener('mousedown', (e) => e.preventDefault());
  _plusBtn.addEventListener('click', () => {
    if (!JJEd.has() || _insLine < 0) return;
    _insMenuOpen();
  });
  document.body.appendChild(_plusBtn);
}

function _edLineBounds(lineIdx) {
  return JJEd.lineBounds(lineIdx);
}

function _gutterMove(e) {
  if (_edOverlayDisabled() || (_insMenu && _insMenu.contains(e.target))) return;
  const inside = e.target && e.target.closest && e.target.closest('#noteEditor');
  if (!inside) { _plusHide(); return; }
  const m = JJEd.metrics();
  if (!m) return;
  if (e.clientX - m.rect.left > m.padL - 6) { _plusHide(); return; } // 只认左装订区
  const lines = JJEd.lineCount();
  let idx = Math.floor((e.clientY - m.rect.top + m.scrollTop - m.padT) / m.lh);
  idx = Math.max(0, Math.min(idx, lines - 1));
  if (_insMenu) { _plusPlace(m, idx); return; } // 菜单开着时 + 跟随但不重建菜单
  _plusEnsure();
  _plusPlace(m, idx);
}

function _plusPlace(m, idx) {
  _insLine = idx;
  _plusBtn.hidden = false;
  _plusBtn.style.left = (m.rect.left + 6) + 'px';
  _plusBtn.style.top = (m.rect.top + m.padT + idx * m.lh - m.scrollTop + (m.lh - 22) / 2) + 'px';
}

function _insMenuOpen() {
  if (_insMenu) { _insMenu.remove(); _insMenu = null; }
  if (_ftBar) _ftBar.hidden = true; // A/C 互斥
  const menu = document.createElement('div');
  menu.className = 'ins-menu';
  const line = _edLineBounds(_insLine);
  const items = [
    { ic: 'i-table', label: '表格', run: () => { JJEd.focus(); JJEd.setSel(line.start, line.start); execFormat('table'); } },
    { ic: 'i-image', label: '图片', hint: '也可粘贴', run: () => { const f = document.getElementById('toolbarFile'); if (f) { f.value = ''; f.click(); } } },
    {
      ic: 'i-code', label: '代码块', run: () => {
        const tpl = '\n```bash\n\n```\n';
        JJEd.replaceRange(line.start, line.start, tpl, line.start + '\n```bash\n'.length);
        afterToolbarEdit();
      }
    },
    { ic: 'i-list', label: '列表', run: () => { JJEd.focus(); JJEd.setSel(line.start, line.end); prefixLines('- '); } },
    { ic: 'i-task', label: '任务清单', run: () => { JJEd.focus(); JJEd.setSel(line.start, line.end); prefixLines('- [ ] '); } },
    {
      label: '分割线', txt: '—', run: () => {
        const tpl = '\n---\n\n';
        JJEd.replaceRange(line.start, line.start, tpl, line.start + tpl.length);
        afterToolbarEdit();
      }
    },
    { ic: 'i-template', label: '模板片段…', run: () => { if (typeof openTemplateModal === 'function') openTemplateModal(); } },
  ];
  items.forEach(it => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'ins-it';
    b.innerHTML =
      (it.txt ? '<span class="ins-txt">' + it.txt + '</span>' : '<svg class="ic"><use href="#' + it.ic + '"/></svg>') +
      '<span>' + it.label + '</span>' +
      (it.hint ? '<kbd>' + it.hint + '</kbd>' : '');
    b.addEventListener('mousedown', (e) => e.preventDefault());
    b.addEventListener('click', () => { edOverlayCloseAll(); it.run(); });
    menu.appendChild(b);
  });
  document.body.appendChild(menu);
  _insMenu = menu;
  // 菜单出现在 + 右侧；越界翻到左侧；纵向夹在视口内
  const m = JJEd.metrics();
  const mx = parseFloat(_plusBtn.style.left) || (m ? m.rect.left : 0);
  const my = m ? (m.rect.top + m.padT + _insLine * m.lh - m.scrollTop) : 0;
  menu.hidden = false;
  const mw = menu.offsetWidth || 208, mh = menu.offsetHeight || 240;
  let left = mx + 30;
  if (left + mw > window.innerWidth - 8) left = mx - mw - 8;
  menu.style.left = left + 'px';
  menu.style.top = Math.max(8, Math.min(my - 6, window.innerHeight - mh - 8)) + 'px';
}

/* ---------- 装配（DOMContentLoaded 自绑，不动 events.js 的 init） ---------- */
document.addEventListener('DOMContentLoaded', () => {
  const body = document.getElementById('editorBody');
  if (!body) return;

  // 选区监听：contenteditable/textarea 的 selectionchange 冒泡到 document（现代浏览器），
  // 配合 keyup/mouseup 兜底旧内核
  document.addEventListener('selectionchange', () => {
    const ae = document.activeElement;
    if (ae && ae.closest && ae.closest('#noteEditor')) _ftSchedule();
    else if (_ftBar && !_ftBar.hidden) edOverlayCloseAll();
  });
  ['mouseup', 'keyup'].forEach(ev => body.addEventListener(ev, (e) => {
    if (e.target && e.target.closest && e.target.closest('#noteEditor')) _ftSchedule();
  }));
  body.addEventListener('input', () => { if (_ftBar && !_ftBar.hidden) edOverlayCloseAll(); });

  // 行左装订区 hover
  body.addEventListener('mousemove', _gutterMove);
  body.addEventListener('mouseleave', () => { if (!_insMenu) _plusHide(); });

  // 滚动/换模式/点外部一律收起（scroll 用捕获段：textarea 自滚也拦得住）
  body.addEventListener('scroll', edOverlayCloseAll, true);
  window.addEventListener('resize', edOverlayCloseAll);
  document.addEventListener('mousedown', (e) => {
    if (_insMenu && !_insMenu.contains(e.target) && !_plusBtn.contains(e.target)) {
      _insMenu.remove(); _insMenu = null;
    }
    if (_ftBar && !_ftBar.hidden && !_ftBar.contains(e.target)) {
      _ftBar.hidden = true; _ftSaved = null;
    }
  });
});
