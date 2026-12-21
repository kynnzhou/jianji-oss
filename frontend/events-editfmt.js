/* =========================================================================
 * 简记 · events-editfmt.js —— 编辑工具栏格式命令（Round28 W1 自 events.js 拆出）
 * Round35 B1：写入全部改走 JJEd 门面——CM6 路径为官方 history 事务
 * （一次命令=一个撤销步，Ctrl+Z 全程可用），textarea 后备走 execCommand。
 * 旧 editorInsert（execCommand 原语）收编进 cm6-ta.js 后端，此处不再直写 DOM。
 * ========================================================================= */
'use strict';

// 包裹选区；无选区时插入 before+after 并把光标放中间
function wrapSelection(before, after) {
  if (!JJEd.has()) return;
  JJEd.wrapSel(before, after);
  afterToolbarEdit();
}
// 在每行行首加前缀（列表/任务）
function prefixLines(prefix) {
  if (!JJEd.has()) return;
  JJEd.prefixLines(prefix);
  afterToolbarEdit();
}
// 与 handleEditorDocChange 同一收尾单源：更新预览/计数/脏标记/防抖保存
function afterToolbarEdit() {
  if (!JJEd.has()) return;
  handleEditorDocChange(JJEd.getText());
}
function execFormat(cmd) {
  if (!JJEd.has()) { toast('先选择或新建一篇笔记'); return; }
  switch (cmd) {
    case 'bold': wrapSelection('**', '**'); break;
    case 'italic': wrapSelection('*', '*'); break;
    case 'strike': wrapSelection('~~', '~~'); break;
    case 'inlinecode': wrapSelection('`', '`'); break;
    case 'highlight': wrapSelection('==', '=='); break;
    case 'link': {
      const s = JJEd.getSel();
      const selText = JJEd.getText().slice(s.start, s.end);
      const md = '[' + (selText || '链接文字') + '](https://)';
      const urlStart = s.start + (selText ? selText.length + 3 : 5);
      JJEd.replaceRange(s.start, s.end, md, urlStart, urlStart + 8); // 选中 url 便于直接粘贴地址
      afterToolbarEdit();
      break;
    }
    case 'wikilink': wrapSelection('[[', ']]'); break;
    case 'table': {
      const start = JJEd.getSel().start;
      const tpl = '\n| 事项 | 说明 |\n| --- | --- |\n|  |  |\n|  |  |\n';
      JJEd.replaceRange(start, start, tpl, start + 3); // 光标落在第一个单元格
      afterToolbarEdit();
      break;
    }
    case 'list': prefixLines('- '); break;
    case 'task': prefixLines('- [ ] '); break;
    case 'image': {
      const file = $('#toolbarFile');
      if (file) { file.value = ''; file.click(); }
      break;
    }
  }
}

/* ------------------------- Round42 六色高亮色板 -------------------------
 * 高亮按钮点击弹色板：默认(==琥珀==) + 六色(<mark class="hl-cN">,渲染/CM6 双端识别)。
 * 色板为 body 直挂浮层：点击外部/Esc 关闭（与插入菜单同套交互约定）。
 * --------------------------------------------------------------------- */
let _hlMenu = null;

function hlClosePalette() {
  if (_hlMenu) { _hlMenu.remove(); _hlMenu = null; }
  document.removeEventListener('click', _hlOutside, true);
  document.removeEventListener('keydown', _hlEsc, true);
}

function _hlOutside(e) {
  if (_hlMenu && !_hlMenu.contains(e.target)) hlClosePalette();
}

function _hlEsc(e) {
  if (e.key === 'Escape') { hlClosePalette(); }
}

function hlApply(cls) {
  if (!JJEd.has()) { toast('先选择或新建一篇笔记'); return; }
  const s = JJEd.getSel();
  const selText = JJEd.getText().slice(s.start, s.end);
  if (cls) {
    const wrapped = '<mark class="' + cls + '">' + (selText || '高亮文字') + '</mark>';
    const inLen = (selText || '高亮文字').length;
    // 光标落在闭合标签后，紧邻可继续输入
    JJEd.replaceRange(s.start, s.end, wrapped, s.start + wrapped.length, s.start + wrapped.length);
  } else {
    JJEd.focus();
    JJEd.setSel(s.start, s.end);
    wrapSelection('==', '==');
  }
  afterToolbarEdit();
  hlClosePalette();
}

function openHlPalette(anchorBtn) {
  if (!JJEd.has()) { toast('先选择或新建一篇笔记'); return; }
  if (_hlMenu) { hlClosePalette(); return; } // 再点一次=关（两段取消）
  _hlMenu = document.createElement('div');
  _hlMenu.className = 'hl-palette';
  _hlMenu.innerHTML =
    '<button type="button" class="hlp-default" title="默认（琥珀 == ==）" data-hl=""></button>' +
    '<button type="button" class="hlp-c1" title="黄" data-hl="hl-c1"></button>' +
    '<button type="button" class="hlp-c2" title="绿" data-hl="hl-c2"></button>' +
    '<button type="button" class="hlp-c3" title="蓝" data-hl="hl-c3"></button>' +
    '<button type="button" class="hlp-c4" title="橙" data-hl="hl-c4"></button>' +
    '<button type="button" class="hlp-c5" title="红" data-hl="hl-c5"></button>' +
    '<button type="button" class="hlp-c6" title="紫" data-hl="hl-c6"></button>';
  document.body.appendChild(_hlMenu);
  // mousedown 阻止默认：点色格不让 CM6/textarea 选区塌掉（与浮动条同约定）
  _hlMenu.addEventListener('mousedown', (e) => e.preventDefault());
  const r = anchorBtn.getBoundingClientRect();
  _hlMenu.style.left = Math.max(8, Math.min(r.left, window.innerWidth - _hlMenu.offsetWidth - 8)) + 'px';
  _hlMenu.style.top = (r.bottom + 6) + 'px';
  _hlMenu.addEventListener('click', (e) => {
    const btn = e.target.closest ? e.target.closest('[data-hl]') : null;
    if (!btn) return;
    hlApply(btn.dataset.hl || '');
  });
  setTimeout(() => {
    document.addEventListener('click', _hlOutside, true);
    document.addEventListener('keydown', _hlEsc, true);
  }, 0);
}

/* ------------------------- Round65：中英标点智能转换 -------------------------
 * 对照稿：design/round65-enhancements.html；纯逻辑单源在 frontend/punctuation.js。
 * 有选区只转选区，无选区转整篇；走 JJEd.replaceRange 保证 CM6 单步 Ctrl+Z 撤销。
 * --------------------------------------------------------------------------- */
function convertEditorPunctuation(mode) {
  if (mode !== 'to-en' && mode !== 'to-zh') return;
  if (!JJEd.has()) { toast('先选择或新建一篇笔记'); return; }
  if (typeof convertPunctuation !== 'function') { toast('标点转换模块未加载'); return; }
  const full = JJEd.getText();
  const sel = JJEd.getSel();
  const hasSel = sel && sel.end > sel.start;
  const start = hasSel ? sel.start : 0;
  const end = hasSel ? sel.end : full.length;
  const src = full.slice(start, end);
  const next = convertPunctuation(src, mode);
  const label = mode === 'to-en' ? '中文标点 → 英文标点' : '英文标点 → 中文标点';
  if (next === src) {
    toast('未发现可转换的' + (mode === 'to-en' ? '中文' : '英文') + '标点');
    return;
  }
  JJEd.replaceRange(start, end, next, start + next.length, start + next.length);
  afterToolbarEdit();
  toast('已完成' + label + (hasSel ? '（所选范围，Ctrl+Z 可撤销）' : '（整篇，Ctrl+Z 可撤销）'));
}
