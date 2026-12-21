/* =========================================================================
 * 简记 · chat-history.js
 * Round65：AI 历史会话搜索与归档弹窗（对照稿 design/round65-enhancements.html）
 * 后端接口：GET /api/ai/conversations?q=&archived=0|1&limit=100、PATCH、DELETE
 * ========================================================================= */
'use strict';

let _convFilter = 'active'; // 'active' | 'archived'
let _convSearchTimer = 0;
let _convReqSeq = 0;
let _convBound = false;

function resetConvModalUi() {
  clearTimeout(_convSearchTimer);
  _convReqSeq++;
  _convFilter = 'active';
  const input = document.getElementById('convSearch');
  if (input) input.value = '';
  const list = document.getElementById('convList');
  if (list) list.innerHTML = '';
}

function _convEnsureBound() {
  if (_convBound) return;
  const input = document.getElementById('convSearch');
  const modal = document.getElementById('convModal');
  if (!input || !modal) return;
  _convBound = true;
  input.addEventListener('input', () => {
    clearTimeout(_convSearchTimer);
    _convSearchTimer = setTimeout(() => _convFetchList(), 200);
  });
  modal.addEventListener('click', (e) => {
    const tab = e.target.closest ? e.target.closest('[data-conv-filter]') : null;
    if (tab) {
      const next = tab.dataset.convFilter === 'archived' ? 'archived' : 'active';
      if (next !== _convFilter) {
        _convFilter = next;
        _convSyncTabs();
        _convFetchList();
      }
      return;
    }
    const tog = e.target.closest ? e.target.closest('[data-conv-archive]') : null;
    if (tog) {
      e.stopPropagation();
      _convToggleArchive(tog.dataset.convArchive, tog.dataset.nextArchived === '1');
      return;
    }
    const del = e.target.closest ? e.target.closest('[data-conv-del]') : null;
    if (del) {
      e.stopPropagation();
      _convDeleteOne(del.dataset.convDel, del.dataset.convTitle || '');
    }
  });
}

function _convSyncTabs() {
  document.querySelectorAll('#convModal [data-conv-filter]').forEach((b) => {
    const on = (b.dataset.convFilter === _convFilter);
    b.classList.toggle('on', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
  });
}

async function _convFetchList() {
  const list = document.getElementById('convList');
  const input = document.getElementById('convSearch');
  if (!list) return;
  const seq = ++_convReqSeq;
  const q = (input ? input.value : '').trim();
  const archived = _convFilter === 'archived' ? 1 : 0;
  const qs = new URLSearchParams({ archived: String(archived), limit: '100' });
  if (q) qs.set('q', q);
  list.innerHTML = '<div class="trash-empty">加载中…</div>';
  try {
    const d = await apiFetch('/api/ai/conversations?' + qs.toString());
    if (seq !== _convReqSeq) return;
    const items = Array.isArray(d && d.items) ? d.items : [];
    if (!items.length) {
      list.innerHTML = '<div class="trash-empty">' + (q ? '没有匹配的历史会话' : (_convFilter === 'archived' ? '暂无已归档会话' : '还没有历史会话')) + '</div>';
      return;
    }
    list.innerHTML = items.map((c) => {
      const title = c.title || '未命名会话';
      const nextArch = c.archived ? '0' : '1';
      const archLabel = c.archived ? '取消归档' : '归档';
      return `<div class="conv-item" data-conv-open="${esc(c.id)}" data-conv-title="${esc(title)}">
        <div class="conv-item-main">
          <div class="conv-item-title">${esc(title)}</div>
          <div class="conv-item-meta">${Number(c.count || 0)} 条消息 · ${esc(fmtDateTime(c.updatedAt))}</div>
        </div>
        <div class="conv-item-ops">
          <button type="button" class="ghost-btn sm" data-conv-archive="${esc(c.id)}" data-next-archived="${nextArch}">${archLabel}</button>
          <button type="button" class="ghost-btn danger sm" data-conv-del="${esc(c.id)}" data-conv-title="${esc(title)}">删</button>
        </div>
      </div>`;
    }).join('');
    list.querySelectorAll('[data-conv-open]').forEach((row) => {
      row.addEventListener('click', (e) => {
        if (e.target.closest('button')) return;
        loadConversation(row.dataset.convOpen, row.dataset.convTitle);
        const m = document.getElementById('convModal');
        if (m) m.hidden = true;
      });
    });
  } catch (e) {
    if (seq !== _convReqSeq) return;
    list.innerHTML = '<div class="trash-empty">加载失败：' + esc((e && e.message) || '') + '</div>';
  }
}

async function _convToggleArchive(id, archived) {
  if (!id) return;
  try {
    await apiFetch('/api/ai/conversations/' + encodeURIComponent(id), {
      method: 'PATCH', body: { archived: !!archived },
    });
    toast(archived ? '已归档会话，可在「已归档」中恢复' : '已恢复会话到「最近会话」');
    await _convFetchList();
  } catch (e) {
    toast((e && e.message) || '操作失败');
  }
}

async function _convDeleteOne(id, title) {
  if (!id) return;
  const ok = await uiConfirm({
    title: '删除会话「' + (title || '未命名') + '」？',
    danger: true, confirmText: '删除',
  });
  if (!ok) return;
  try {
    await apiFetch('/api/ai/conversations/' + encodeURIComponent(id), { method: 'DELETE' });
    if (currentConvId === id) {
      currentConvId = null;
      const n = document.getElementById('convName');
      if (n) n.textContent = '新会话';
    }
    await _convFetchList();
  } catch (err) {
    toast((err && err.message) || '删除失败');
  }
}

async function openConvModal() {
  const modal = document.getElementById('convModal');
  if (!modal) return;
  _convEnsureBound();
  _convSyncTabs();
  modal.hidden = false;
  const input = document.getElementById('convSearch');
  if (input) input.focus();
  await _convFetchList();
}
