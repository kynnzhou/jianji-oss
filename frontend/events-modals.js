/* =========================================================================
 * 简记 · events-modals.js —— 弹窗域：历史版本/回收站/分享/模板/年度回顾
 * （Round28 W1 自 events-panels 拆出，函数体逐字搬移不改逻辑）
 * ========================================================================= */
'use strict';

// 模板片段：列表 + 新建/编辑 + 插入到光标
let editingTplId = '';

async function openTemplateModal() {
  editingTplId = '';
  $('#tplName').value = '';
  $('#tplContent').value = '';
  $('#tplError').textContent = '';
  $('#templateModal').hidden = false;
  await loadTplList();
}

let templateSequence = 0;
async function loadTplList() {
  const box = $('#tplList');
  const seq = ++templateSequence;
  JianjiWorkspace.toolState(box);
  try {
    const d = await apiFetch('/api/templates');
    if (seq === templateSequence) JianjiWorkspace.templates(box, { items: d.items || [], onAction: templateAction });
  } catch (e) {
    if (seq === templateSequence) JianjiWorkspace.toolState(box, '加载失败：' + e.message, loadTplList);
  }
}

async function templateAction(act, t) {
  $('#tplError').textContent = '';
  if (act === 'use') {
    try {
      const d2 = await apiFetch('/api/templates/' + t.id);
      if (!JJEd.has()) { $('#tplError').textContent = '先选择或新建一篇笔记'; return; }
      insertAtCursor((d2.template.content || '') + '\n');
      afterToolbarEdit();
      $('#templateModal').hidden = true;
      toast('已插入模板「' + t.name + '」');
    } catch (err) { $('#tplError').textContent = (err.message || '读取模板失败'); }
  } else if (act === 'edit') {
    try {
      const d2 = await apiFetch('/api/templates/' + t.id);
      editingTplId = t.id;
      $('#tplName').value = d2.template.name;
      $('#tplContent').value = d2.template.content || '';
      $('#tplError').textContent = '';
      $('#tplName').focus();
    } catch (err) { $('#tplError').textContent = (err.message || '读取模板失败'); }
  } else if (act === 'del') {
    const ok = await uiConfirm({ title: '删除模板「' + t.name + '」？', danger: true, confirmText: '删除' });
    if (!ok) return;
    try {
      await apiFetch('/api/templates/' + t.id, { method: 'DELETE' });
      if (editingTplId === t.id) editingTplId = '';
      loadTplList();
    } catch (err) { $('#tplError').textContent = (err.message || '删除失败'); }
  }
}

async function saveTemplate() {
  const name = $('#tplName').value.trim();
  const content = $('#tplContent').value;
  const err = $('#tplError');
  err.textContent = '';
  if (!name) { err.textContent = '模板名不能为空'; return; }
  try {
    if (editingTplId) {
      await apiFetch('/api/templates/' + editingTplId, { method: 'PUT', body: { name: name, content: content } });
      toast('模板已更新');
    } else {
      await apiFetch('/api/templates', { method: 'POST', body: { name: name, content: content } });
      toast('模板已创建');
    }
    editingTplId = '';
    $('#tplName').value = '';
    $('#tplContent').value = '';
    loadTplList();
  } catch (e) {
    err.textContent = e.message || '保存失败';
  }
}

// 年度回顾（Wrapped）
let wrappedYear = 0, wrappedSequence = 0;

async function openWrapped(year) {
  if (!year) {
    if (!wrappedYear) wrappedYear = new Date().getFullYear();
    year = wrappedYear;
  }
  wrappedYear = year;
  $('#wrappedTitle').textContent = year + ' 年度回顾';
  const host = $('#wrappedBody'), seq = ++wrappedSequence;
  JianjiWorkspace.toolState(host);
  $('#wrappedModal').hidden = false;
  try {
    const data = await apiFetch('/api/stats/year?year=' + year);
    if (seq === wrappedSequence) JianjiWorkspace.year(host, { year, data });
  } catch (e) {
    if (seq === wrappedSequence) JianjiWorkspace.toolState(host, '加载失败：' + e.message, () => openWrapped(year));
  }
}

/* ------------------------- 绑定（由 events.js init() 调用） ------------------------- */
function initModalBindings() {
  $('#btnHistory').addEventListener('click', openHistoryModal);
  $('#btnHistClose').addEventListener('click', () => { $('#historyModal').hidden = true; });
  $('#btnHistRestore').addEventListener('click', restoreRevision);
  $('#historyModal').addEventListener('click', (e) => {
    if (e.target.id === 'historyModal') $('#historyModal').hidden = true;
  });
  // 回收站
  $('#btnTrash').addEventListener('click', openTrashModal);
  $('#btnTrashClose').addEventListener('click', () => { $('#trashModal').hidden = true; });
  $('#btnTrashEmpty').addEventListener('click', async () => {
    const ok = await uiConfirm({
      title: '清空回收站？',
      message: '其中所有笔记将被彻底删除，不可恢复。',
      danger: true, confirmText: '清空',
    });
    if (!ok) return;
    try {
      const d = await apiFetch('/api/trash/empty', { method: 'POST' });
      toast('已彻底删除 ' + (d.purged || 0) + ' 篇');
    } catch (e) { toast(e.message || '清空失败'); }
    await refreshTrashList();
  });
  $('#trashModal').addEventListener('click', (e) => {
    if (e.target.id === 'trashModal') $('#trashModal').hidden = true;
  });
  // 回收站行内操作（事件委托：恢复 / 彻底删除）
  $('#trashList').addEventListener('click', async (e) => {
    const btn = e.target.closest('button[data-act]');
    if (!btn?.dataset.id) return; // 批量按钮由工具条处理
    const id = btn.dataset.id;
    // 批1 交互热修：单条「彻底删除」是全站唯一不可逆+零确认路径（批量侧早有确认），补齐
    if (btn.dataset.act !== 'restore') {
      const sure = await uiConfirm({
        title: '彻底删除这篇笔记？',
        message: '该笔记将立即永久删除，无法恢复（回收站的 30 天自动清理不受此影响）。',
        danger: true, confirmText: '彻底删除',
      });
      if (!sure) return;
    }
    btn.disabled = true;
    try {
      if (btn.dataset.act === 'restore') {
        const d = await apiFetch('/api/trash/' + id + '/restore', { method: 'POST' });
        toast('已恢复「' + (d.note && d.note.title ? d.note.title : '笔记') + '」');
        // 恢复可能移动了笔记本/新建默认笔记本：以服务端为权威重拉
        await reloadAllFromServer();
      } else {
        await apiFetch('/api/trash/' + id, { method: 'DELETE' });
        toast('已彻底删除');
      }
    } catch (err) {
      toast(err.message || '操作失败');
    }
    await refreshTrashList();
  });
  $('#btnExport').addEventListener('click', exportNote);
  bindBusyClick('#btnTplSave', saveTemplate);
  $('#btnTplClose').addEventListener('click', () => { $('#templateModal').hidden = true; });
  $('#templateModal').addEventListener('click', (e) => {
    if (e.target.id === 'templateModal') $('#templateModal').hidden = true;
  });
  $('#btnWrapped').addEventListener('click', () => { $('#reviewModal').hidden = true; openWrapped(0); });
  $('#btnWrappedClose').addEventListener('click', () => { $('#wrappedModal').hidden = true; });
  $('#btnWrappedPrev').addEventListener('click', () => openWrapped(wrappedYear - 1));
  $('#btnWrappedNext').addEventListener('click', () => openWrapped(wrappedYear + 1));
  $('#wrappedModal').addEventListener('click', (e) => {
    if (e.target.id === 'wrappedModal') $('#wrappedModal').hidden = true;
  });
  $('#btnReviewClose').addEventListener('click', () => { $('#reviewModal').hidden = true; });
  $('#reviewModal').addEventListener('click', (e) => {
    if (e.target.id === 'reviewModal') $('#reviewModal').hidden = true;
  });
  $('#btnShare').addEventListener('click', openShareModal);
  $('#btnShareClose').addEventListener('click', () => { $('#shareModal').hidden = true; });
  bindBusyClick('#btnShareCreate', shareCreate);
  $('#btnShareCopy').addEventListener('click', shareCopy);
  bindBusyClick('#btnShareRevoke', shareRevoke);
  $('#shareModal').addEventListener('click', (e) => {
    if (e.target.id === 'shareModal') $('#shareModal').hidden = true;
  });
}
