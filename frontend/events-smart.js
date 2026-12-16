/* =========================================================================
 * 简记 · events-smart.js —— 智能视图事件绑定（Round42，逻辑在 smart-views.js）
 * 左栏容器委托（点击激活/右键编辑删除）、工作区头部按钮、Esc 返回。
 * ========================================================================= */
'use strict';

function initSmartViewBindings() {
  svLoad(); // 本机视图定义
  const list = document.getElementById('svList');
  if (!list) return;
  // 点击激活；右键弹编辑（改名/改条件/删除入口同弹窗+删除钮）
  list.addEventListener('click', (e) => {
    const item = e.target.closest ? e.target.closest('.sv-item') : null;
    if (!item) return;
    svOpen(item.dataset.sv);
  });
  list.addEventListener('contextmenu', (e) => {
    const item = e.target.closest ? e.target.closest('.sv-item') : null;
    if (!item) return;
    e.preventDefault();
    svOpenEditor(item.dataset.sv);
  });
  $('#btnSvNew').addEventListener('click', () => svOpenEditor(null));

  // 工作区头部（委托到 svWorkspace，渲染重建不丢绑定）
  const ws = document.getElementById('svWorkspace');
  ws.addEventListener('click', (e) => {
    const btn = e.target.closest ? e.target.closest('button') : null;
    if (!btn) return;
    if (btn.id === 'svBack') { svClose(); return; }
    if (btn.id === 'svEdit') { svOpenEditor(svActiveId); return; }
    if (btn.id === 'svDelete') {
      const v = svById(svActiveId);
      if (!v) return;
      uiConfirm('删除智能视图「' + v.name + '」？（不影响笔记本身）').then((ok) => {
        if (!ok) return;
        smartViews = smartViews.filter(x => x.id !== v.id);
        svPersist();
        svClose();
        toast('已删除智能视图');
      });
      return;
    }
    if (btn.dataset.svMode) {
      const v = svById(svActiveId);
      if (!v || v.mode === btn.dataset.svMode) return;
      v.mode = btn.dataset.svMode;
      svPersist();
      svRenderWorkspace();
    }
  });

  // 全局 Esc：智能视图激活时返回笔记列表（两级取消的最外层）
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && svActiveId && !_insMenu && (!_ftBar || _ftBar.hidden)) {
      const mask = document.querySelector('.modal-mask:not([hidden])');
      if (!mask) svClose();
    }
  });

  // 笔记数据变化时刷新左栏计数与激活视图（保存/拖拽改标签/他机同步后保持最新）
  document.addEventListener('jianji-savestate', () => {
    if (svActiveId) svRenderWorkspace();
    svRenderSidebar();
  });
}
