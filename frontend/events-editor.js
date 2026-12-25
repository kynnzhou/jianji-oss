/* =========================================================================
 * 简记 · events-editor.js —— 编辑器域：输入/防抖/键盘/绑定
 * （Round28 W1 自 events.js 按域拆分，函数体逐字搬移不改逻辑；
 *   撤销安全写入原语在 events-editfmt.js；普通脚本全局作用域，
 *   加载顺序见 index.html <script> 序列）
 * ========================================================================= */
'use strict';

/* ------------------------- 事件 ------------------------- */
function syncEditorTitle(title) {
  const input = $('#titleInput');
  if (!input) return;
  input.title = title;
  const preview = $('#previewTitle');
  if (preview) preview.textContent = title;
}

// 编辑面内容变化唯一收尾（Round35 B1）：CM6 updateListener 与 textarea 后备
// 的 input 都汇到这里；标题推导/预览节流/计数/防抖保存/列表刷新单源。
function handleEditorDocChange(text) {
  const note = currentNote();
  if (!note) return;
  note.content = text;
  // 空新笔记守卫（对齐安卓 editor_draft）：输入后仍无任何内容（正文空+标题是
  // 推导占位+无标签）且从未入过脏集——不入脏集不落库，防「无标题笔记」垃圾行。
  // 已有内容或曾入脏集（在库里）则正常走 markNote。
  if (
    !text.trim() && !(note.tags || []).length && !note.titleEdited &&
    !dirty.notes.has(note.id)
  ) {
    schedulePreviewRender();
    return;
  }
  // 标题未手动编辑时，从正文自动推导
  if (!note.titleEdited) {
    const t = deriveTitle(text);
    if (t !== note.title) {
      note.title = t;
      const ti = $('#titleInput');
      if (ti) ti.value = t;
      syncEditorTitle(t);
    }
  }
  note.updatedAt = Date.now();
  // 实时预览（150ms 节流：长笔记连续输入时全量重解析是编辑路径最大的开销）
  schedulePreviewRender();
  const len = $('#metaLen');
  const time = $('#metaTime');
  if (len) len.textContent = charCount(text) + ' 字';
  if (time) time.textContent = '更新于 ' + relativeTime(note.updatedAt);
  markNote(note.id);
  scheduleSave();
  scheduleListRefresh();
  if (typeof tagAcOpenEditor === 'function') tagAcOpenEditor(); // 标签补全（efficiency.js）
}

function handleEditorInput(e) {
  const note = currentNote();
  if (!note || !e.target) return;

  if (e.target.id === 'titleInput') {
    note.title = e.target.value.trim() || '无标题笔记';
    syncEditorTitle(note.title);
    note.titleEdited = true;
    note.updatedAt = Date.now();
    // 空新笔记守卫：标题清空回占位且正文/标签皆空且从未入脏集——不落库
    if (
      note.title === '无标题笔记' && !note.content.trim() && !(note.tags || []).length &&
      !dirty.notes.has(note.id)
    ) {
      scheduleListRefresh();
      return;
    }
    markNote(note.id);
    scheduleSave();
    scheduleListRefresh();
  }
}

// 标签输入框快捷键：回车/逗号确认，退格删除最后一个，Esc 清空
function handleTagKeydown(e) {
  if (!e.target || e.target.id !== 'tagInput') return;
  const note = currentNote();
  if (!note) return;
  if (e.key === 'Enter' || e.key === ',' || e.key === '，') {
    e.preventDefault();
    commitTagInput();
  } else if (e.key === 'Escape') {
    e.target.value = '';
    e.target.blur();
  } else if (e.key === 'Backspace' && !e.target.value && (note.tags || []).length) {
    removeTagFromNote(note.tags[note.tags.length - 1]);
  }
}

// 点击标签 chip：× 移除标签，其余按该标签筛选
function handleTagClick(e) {
  const x = e.target.closest('.chip-x');
  const chip = x ? x.closest('.chip') : e.target.closest('.chip');
  if (!chip) return;
  const tag = chip.dataset.tag;
  if (!tag) return;
  if (x) removeTagFromNote(tag);
  else setActiveTag(tag);
}

function scheduleSave() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(save, 300);
}

// 预览渲染节流（2026-09-20 阶段1 性能项）：渲染时取 currentNote() 最新内容，
// 停顿 150ms 才渲染一次；切换笔记/视图的完整渲染不受影响
function schedulePreviewRender() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(() => {
    const note = currentNote();
    const p = document.querySelector('#editorBody .preview-inner');
    const pv = document.querySelector('#editorBody .preview');
    if (note && p) {
      const keep = pv ? pv.scrollTop : 0; // 甲：重建 innerHTML 可能甩掉滚动位置，重渲后原样放回
      p.innerHTML = renderMarkdown(note.content);
      markMissingWikiLinks(note);
      katexEnhance(p); // Round28 W1：公式渲染（shared.js 单源，KaTeX 未加载时跳过）
      mermaidEnhance(p); // Round46：mermaid 图表渲染（懒加载 vendor，无块零开销）
      if (pv) { pv.scrollTop = keep; pv._syncEcho = pv.scrollTop; } // 放回也算回声，不反拽编辑区
      if (typeof enrichLinkCards === 'function') enrichLinkCards();
      if (typeof applySearchHighlights === 'function') applySearchHighlights(); // 第十轮 A2：重渲后重标命中
    }
  }, 150);
}

// 第四轮的回车续列表 / Tab 缩进 / 任务空格补全已由 Round35 B1 接管：
// CM6 路径=官方命令+cm6-editor 键位；textarea 后备=cm6-ta.js（逻辑单源 cm6-pure.js）。

/* ------------------------- I4：wikilink 悬停预览卡 ------------------------- */
let wlTimer = 0, wlCard = null;

function wikiStrip(content) {
  return String(content || '').replace(/[#>*`~\[\]!|]/g, '').replace(/\s+/g, ' ').trim().slice(0, 90);
}

function bindWikilinkPreview() {
  document.addEventListener('mouseover', (e) => {
    const wl = e.target.closest ? e.target.closest('.preview-inner .wikilink') : null;
    if (!wl) return;
    clearTimeout(wlTimer);
    wlTimer = setTimeout(() => {
      if (!wl.isConnected) return;
      const note = wikiTarget(wl.dataset.wtitle);
      if (!note) return;
      if (!wlCard) {
        wlCard = document.createElement('div');
        wlCard.className = 'wl-card';
        document.body.appendChild(wlCard);
        wlCard.addEventListener('click', () => { wlCard.hidden = true; });
      }
      const tags = (note.tags || []).map(t => '#' + esc(t)).join(' ');
      wlCard.innerHTML =
        '<div class="t">' + esc(note.title) + '</div>' +
        '<div class="s">' + esc(wikiStrip(note.content) || '（空笔记）') + '</div>' +
        '<div class="m">' + (tags ? tags + ' · ' : '') + '更新于 ' + relativeTime(note.updatedAt) + '</div>';
      const r = wl.getBoundingClientRect();
      wlCard.style.left = Math.max(8, Math.min(r.left, window.innerWidth - 280)) + 'px';
      wlCard.style.top = Math.min(r.bottom + 6, window.innerHeight - 170) + 'px';
      wlCard.hidden = false;
    }, 300);
  });
  document.addEventListener('mouseout', (e) => {
    const wl = e.target.closest ? e.target.closest('.preview-inner .wikilink') : null;
    if (wl) { clearTimeout(wlTimer); if (wlCard) wlCard.hidden = true; }
  });
  document.addEventListener('click', () => { clearTimeout(wlTimer); if (wlCard) wlCard.hidden = true; });
}

/* ------------------------- 绑定（由 events.js init() 调用） ------------------------- */
function initEditorBindings() {
  // 小屏只临时替换分屏，不重建编辑器，也不改桌面选择。
  let restoreSplit = false;
  function syncModeButtons() {
    document.querySelectorAll('#modeSwitch button').forEach(b => {
      const active = b.dataset.mode === viewMode;
      b.hidden = b.dataset.mode === 'split' && isMobileLayout();
      b.classList.toggle('active', active);
      b.setAttribute('aria-pressed', String(active));
    });
    $('#editorToolbar').hidden = viewMode === 'preview';
  }
  function adaptMode() {
    if (isMobileLayout() && viewMode === 'split') {
      restoreSplit = true;
      switchMode('edit');
    } else if (!isMobileLayout() && restoreSplit) {
      restoreSplit = false;
      switchMode('split');
    } else syncModeButtons();
  }
  mobileLayoutQuery?.addEventListener('change', adaptMode);
  adaptMode();
  // 编辑工具栏（阶段1）：格式化命令 + 图片文件选择（第二批：模板键走弹窗）
  $('#editorToolbar').addEventListener('click', (e) => {
    const btn = e.target.closest ? e.target.closest('[data-cmd]') : null;
    if (!btn) return;
    if (btn.dataset.cmd === 'template') openTemplateModal();
    else if (btn.dataset.cmd === 'highlight') openHlPalette(btn); // Round42：弹六色色板而非直接套用
    else execFormat(btn.dataset.cmd);
  });
  $('#toolbarFile').addEventListener('change', (e) => {
    const files = (e.target.files && e.target.files.length) ? Array.from(e.target.files) : [];
    if (!files.length) return;
    // 复用粘贴/拖拽的上传链路（占位符 → 上传 → 替换直链）
    handleDroppedFiles(files);
  });
  // 编辑 / 分屏 / 预览 切换（阶段1：预览态隐藏格式工具栏）
  $('#modeSwitch').addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-mode]');
    if (btn && !btn.hidden) switchMode(btn.dataset.mode);
  });
  function switchMode(mode) {
    const pv = document.querySelector('#editorBody .preview');
    const position = pv?._wikiPosition;
    const restore = viewMode === 'preview' && mode === 'split' && position &&
      position.content === currentNote()?.content && Math.abs(pv.scrollTop - position.top) < 2;
    clearTimeout(pv?._modeSyncTimer);
    if (pv && mode !== 'preview') pv._wikiPosition = null;
    viewMode = mode;
    syncModeButtons();
    $('#editorBody').className = 'editor-body mode-' + viewMode;
    edOverlayCloseAll(); // Round28 W1：切模式收掉浮动格式条/行首菜单（预览态本就不启用）
    // 第四轮优化：纯编辑态跳过了预览构建，切回分屏/预览时补一次
    if (viewMode !== 'edit') {
      schedulePreviewRender();
      // 甲：预览对齐到编辑器当前位置；乙：180ms 列宽动画期间暂停双向联动
      // （动画中重排会连发 scroll 事件，不暂停就会把编辑区拽得上下漂——2026-09-24 用户反馈）
      syncPause(360);
      const sc = JJEd.scroller();
      if (restore) {
        pv._modeSyncTimer = setTimeout(() => restoreWikiSplit(pv, position), 220);
      } else if (sc && pv) {
        const p = _spct(sc);
        _syncTo(pv, p);
        pv._modeSyncTimer = setTimeout(() => { if (pv.isConnected) _syncTo(pv, p); }, 200);
      }
    } else {
      syncPause(360);
    }
  }
  // 编辑器输入（标题/标签走 DOM 委托；正文内容变化由 JJEd 门面回调进 handleEditorDocChange）
  $('#editorBody').addEventListener('input', handleEditorInput);
  // 标签输入快捷键 + chip 点击
  $('#editorBody').addEventListener('keydown', handleTagKeydown);
  $('#editorBody').addEventListener('click', handleTagClick);
  // 阶段一：粘贴图片/文件直接上传；粘贴表格自动转 Markdown（纯文本粘贴不受影响）
  $('#editorBody').addEventListener('paste', (e) => {
    if (!e.target.closest || !e.target.closest('#noteEditor')) return;
    const files = (e.clipboardData && e.clipboardData.files) || [];
    if (files.length) {
      e.preventDefault();
      handleDroppedFiles(files);
      return;
    }
    if (typeof handleEditorTablePaste === 'function') handleEditorTablePaste(e);
  });
  // 批3-③：拖拽上传热区从编辑区扩到整个编辑栏——笔记打开时拖到工具栏/预览/空白处都能落
  const editorPane = document.querySelector('.pane-editor');
  if (editorPane) {
    editorPane.addEventListener('dragover', (e) => {
      if (JJEd.has() && e.dataTransfer && e.dataTransfer.files.length) e.preventDefault();
    });
    editorPane.addEventListener('drop', (e) => {
      if (!JJEd.has()) return;
      const files = (e.dataTransfer && e.dataTransfer.files) || [];
      if (!files.length) return;
      e.preventDefault();
      handleDroppedFiles(files);
    });
  }
}
