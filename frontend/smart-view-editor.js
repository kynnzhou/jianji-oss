/* =========================================================================
 * 简记 · smart-view-editor.js —— 智能视图新建/编辑弹窗（Round63 自 smart-views.js 拆出）
 * 遵循 AGENTS 规则 6（单组件 ≤ 300 行），并承接设计稿 design/round59-smart-view-ordering.html
 * 新增的「排序依据 / 排序方向」选项（看板与表格共用 svSortNotes 排序结果）。
 * ========================================================================= */
'use strict';

function svOpenEditor(viewId) {
  const existing = viewId ? svById(viewId) : null;
  const v = existing || {
    id: 'sv' + Date.now().toString(36),
    name: '',
    match: 'any',
    include: [],
    exclude: [],
    days: 0,
    mode: 'board',
    sortBy: 'default',
    sortDir: 'desc',
  };
  if (!viewId) smartViews.push(v);
  const allTagNames = allTags().map(([t]) => t).sort((a, b) => a.localeCompare(b, 'zh'));
  const mask = document.createElement('div');
  mask.className = 'modal-mask';
  mask.innerHTML =
    '<div class="modal" style="width:540px" role="dialog" aria-modal="true">' +
      '<h3>' + (viewId ? '编辑智能视图' : '新建智能视图') + '</h3>' +
      '<div class="sv-form-row"><span>名称</span><input class="modal-input" id="svfName" value=""></div>' +
      '<div class="sv-form-row"><span>含标签</span><div class="sv-chips" id="svfInc"></div></div>' +
      '<div class="sv-form-row"><span>匹配</span><div class="sv-chips" id="svfMatch">' +
        '<span class="sv-chip" data-m="any">任一标签即可</span><span class="sv-chip" data-m="all">须包含全部</span></div></div>' +
      '<div class="sv-form-row"><span>排除标签</span><div class="sv-chips" id="svfEx"></div></div>' +
      '<div class="sv-form-row"><span>更新时间</span><div class="sv-chips" id="svfDays">' +
        '<span class="sv-chip" data-d="0">全部</span><span class="sv-chip" data-d="30">近 30 天</span>' +
        '<span class="sv-chip" data-d="7">近 7 天</span><span class="sv-chip" data-d="1">今天</span></div></div>' +
      '<div class="sv-form-row"><span>排序依据</span><div class="sv-chips" id="svfSortBy">' +
        '<span class="sv-chip" data-s="default">默认（置顶优先）</span>' +
        '<span class="sv-chip" data-s="updatedAt">更新时间</span>' +
        '<span class="sv-chip" data-s="createdAt">创建时间</span>' +
        '<span class="sv-chip" data-s="title">标题名称</span></div></div>' +
      '<div class="sv-form-row" id="svfSortDirRow"><span>排序方向</span><div class="sv-chips" id="svfSortDir">' +
        '<span class="sv-chip" data-dir="desc">降序</span>' +
        '<span class="sv-chip" data-dir="asc">升序</span></div></div>' +
      '<div class="sv-form-row"><span>默认形态</span><div class="sv-chips" id="svfMode">' +
        '<span class="sv-chip" data-m="board">看板（按标签分组）</span><span class="sv-chip" data-m="table">表格</span></div></div>' +
      '<div class="modal-info">看板中拖动卡片到其他列 = 改笔记标签（可撤销）。排序同时作用于看板与表格，视图定义保存在本机。</div>' +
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

  const syncDirLabels = () => {
    const dirBox = $('#svfSortDir');
    const isTitle = v.sortBy === 'title';
    dirBox.querySelector('[data-dir="desc"]').textContent = isTitle ? 'Z → A' : '最新在前';
    dirBox.querySelector('[data-dir="asc"]').textContent = isTitle ? 'A → Z' : '最早在前';
    $('#svfSortDirRow').style.opacity = v.sortBy === 'default' ? '0.55' : '';
  };
  const markActive = () => {
    $('#svfMatch').querySelectorAll('.sv-chip').forEach(x => x.classList.toggle('on', x.dataset.m === v.match));
    $('#svfDays').querySelectorAll('.sv-chip').forEach(x => x.classList.toggle('on', Number(x.dataset.d) === Number(v.days || 0)));
    $('#svfMode').querySelectorAll('.sv-chip').forEach(x => x.classList.toggle('on', x.dataset.m === v.mode));
    $('#svfSortBy').querySelectorAll('.sv-chip').forEach(x => x.classList.toggle('on', x.dataset.s === (v.sortBy || 'default')));
    $('#svfSortDir').querySelectorAll('.sv-chip').forEach(x => x.classList.toggle('on', x.dataset.dir === (v.sortDir || 'desc')));
    syncDirLabels();
  };
  markActive();

  const syncChips = (box, key) => box.addEventListener('click', (e) => {
    const c = e.target.closest('.sv-chip');
    if (!c) return;
    c.classList.toggle('on');
    if (key === 'inc') v.include = Array.from(box.querySelectorAll('.on')).map(x => x.dataset.tag);
    if (key === 'ex') v.exclude = Array.from(box.querySelectorAll('.on')).map(x => x.dataset.tag);
  });
  syncChips(incBox, 'inc');
  syncChips(exBox, 'ex');

  const seg = (boxSel, attr, key, num) => $(boxSel).addEventListener('click', (e) => {
    const c = e.target.closest('.sv-chip');
    if (!c) return;
    v[key] = num ? Number(c.dataset[attr]) : c.dataset[attr];
    markActive();
  });
  seg('#svfMatch', 'm', 'match', false);
  seg('#svfDays', 'd', 'days', true);
  seg('#svfMode', 'm', 'mode', false);
  seg('#svfSortBy', 's', 'sortBy', false);
  seg('#svfSortDir', 'dir', 'sortDir', false);

  $('#svfCancel').addEventListener('click', () => {
    if (!viewId) smartViews = smartViews.filter(x => x.id !== v.id);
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
