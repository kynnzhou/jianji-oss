'use strict';

// 左栏回收站角标（fire-and-forget）：失败保持不打扰，但留可见痕迹 '!' + console.warn（红线⑩）
function refreshTrashCount() {
  if (!currentUser) return;
  apiFetch('/api/trash').then(d => {
    const el = $('#trashCount');
    if (el) el.textContent = (d.items || []).length;
  }).catch((e) => {
    console.warn('回收站计数加载失败', e);
    const el = $('#trashCount');
    if (el) el.textContent = '!';
  });
}

/* ================= 阶段一：回收站 / 版本历史 / 附件上传（2026-09-11） ================= */

const TRASH_TTL_DAYS = 30; // 与服务端 TRASH_TTL_MS 一致，仅用于「剩余天数」展示

// ---- 回收站 ----
let trashSequence = 0;
async function refreshTrashList() {
  const box = $('#trashList');
  if (!box) return;
  const seq = ++trashSequence;
  const empty = $('#btnTrashEmpty');
  empty.disabled = true;
  JianjiWorkspace.toolState(box);
  try {
    const d = await apiFetch('/api/trash');
    if (seq !== trashSequence) return;
    const items = (d.items || []).map(it => ({
      id: it.id, title: it.title || '无标题笔记', deleted: relativeTime(it.deletedAt),
      left: Math.max(0, Math.ceil((it.deletedAt + TRASH_TTL_DAYS * 86400e3 - Date.now()) / 86400e3)),
    }));
    $('#trashCount').textContent = items.length;
    empty.disabled = !items.length;
    JianjiWorkspace.trash(box, { items, onBatch: applyTrashBatch });
  } catch (e) {
    if (seq === trashSequence) JianjiWorkspace.toolState(box, '加载失败：' + e.message, refreshTrashList);
  }
}

async function applyTrashBatch(restore, ids) {
  if (!ids.length) return;
  if (!restore && !await uiConfirm({ title: '彻底删除 ' + ids.length + ' 篇？', message: '不可恢复。',
    danger: true, confirmText: '彻底删除' })) return;
  const seq = ++trashSequence;
  $('#btnTrashEmpty').disabled = true;
  JianjiWorkspace.toolState($('#trashList'));
  let failed = 0;
  for (const id of ids) {
    try {
      await apiFetch('/api/trash/' + id + (restore ? '/restore' : ''), { method: restore ? 'POST' : 'DELETE' });
    } catch { failed++; }
  }
  try {
    await reloadAllFromServer();
    toast((restore ? '已恢复 ' : '已彻底删除 ') + (ids.length - failed) + ' 篇' + (failed ? '，' + failed + ' 篇失败请重试' : ''));
  } catch (err) { toast('操作已完成，但刷新失败：' + (err.message || '') + '，请手动刷新'); }
  if (seq === trashSequence) refreshTrashList();
}

function openTrashModal() {
  $('#trashModal').hidden = false;
  refreshTrashList();
}
