/* =========================================================================
 * 简记 · mcp-tools-admin.js
 * Round65：管理员逐个开关 MCP 工具面板（对照稿 design/round65-enhancements.html）
 * 后端接口：GET / PUT /api/admin/mcp/tools（即时生效，无需重启服务）
 * ========================================================================= */
'use strict';

let _mcpToolsState = { items: [], disabled: [], busy: false, err: '', fb: '' };
let _mcpToolsEpoch = 0;
let _mcpToolsSeq = 0;

function clearMcpAdminToolsUi() {
  _mcpToolsEpoch++;
  _mcpToolsState = { items: [], disabled: [], busy: false, err: '', fb: '' };
  const box = document.getElementById('mcpAdminTools');
  if (box) { box.hidden = true; box.innerHTML = ''; box.onclick = null; }
}

function _mcpRenderGrid(items, isWrite) {
  const disabled = new Set(_mcpToolsState.disabled || []);
  return items.filter((x) => !!x.isWrite === isWrite).map((t) => {
    const on = !disabled.has(t.name);
    return `<div class="mcp-tool-row${on ? '' : ' off'}">
      <div class="mcp-tool-info">
        <code>${esc(t.name)}</code>
        <div class="mcp-tool-desc">${esc(t.description || '')}</div>
      </div>
      <button type="button" class="ghost-btn sm" data-mcp-toggle="${esc(t.name)}"${_mcpToolsState.busy ? ' disabled' : ''}>${on ? '已启用' : '已停用'}</button>
    </div>`;
  }).join('');
}

function renderMcpAdminToolsUi() {
  const box = document.getElementById('mcpAdminTools');
  if (!box) return;
  const admin = !!(currentUser && typeof isAdminUser === 'function' && isAdminUser(currentUser, usersCache));
  box.hidden = !admin;
  if (!admin) { box.innerHTML = ''; box.onclick = null; return; }
  box.onclick = _mcpToolsHandleClick;
  const s = _mcpToolsState;
  const readCnt = s.items.filter((x) => !x.isWrite).length;
  const writeCnt = s.items.filter((x) => !!x.isWrite).length;
  const enabledCnt = s.items.length - (s.disabled || []).length;
  const fb = (s.err ? `<div class="mcp-tools-err" role="alert">${esc(s.err)}</div>` : '')
    + (s.fb ? `<div class="mcp-tools-fb" role="status">${esc(s.fb)}</div>` : '');
  if (!s.items.length && !s.err) {
    box.innerHTML = '<div class="modal-info">正在读取 MCP 工具清单…</div>';
    return;
  }
  box.innerHTML = `<div class="mcp-tools-head">
      <div><b>MCP 工具逐个开关</b> <span class="mcp-tools-badge">已启用 ${enabledCnt} / ${s.items.length}</span></div>
      <button type="button" class="ghost-btn sm" data-mcp-reset="1"${s.busy || !s.disabled.length ? ' disabled' : ''}>全部恢复启用</button>
    </div>
    <div class="mcp-tools-sub">停用后，所有 MCP 客户端的工具列表立即隐藏该工具，强行调用也会被拦截，无需重启服务。</div>
    ${fb}
    <div class="mcp-tools-group">只读工具（${readCnt} 个 · 查询 / 精读 / 附件，不改动数据）</div>
    <div class="mcp-tool-grid">${_mcpRenderGrid(s.items, false)}</div>
    <div class="mcp-tools-group">写入工具（${writeCnt} 个 · 新建 / 修改 / 删除 / 撤销）</div>
    <div class="mcp-tool-grid">${_mcpRenderGrid(s.items, true)}</div>`;
}

async function loadMcpAdminTools() {
  const box = document.getElementById('mcpAdminTools');
  if (!box) return;
  const admin = !!(currentUser && typeof isAdminUser === 'function' && isAdminUser(currentUser, usersCache));
  if (!admin) { box.hidden = true; box.innerHTML = ''; return; }
  const epoch = _mcpToolsEpoch;
  const seq = ++_mcpToolsSeq;
  _mcpToolsState.err = '';
  box.hidden = false;
  if (!_mcpToolsState.items.length) renderMcpAdminToolsUi();
  try {
    const d = await apiFetch('/api/admin/mcp/tools');
    if (epoch !== _mcpToolsEpoch || seq !== _mcpToolsSeq) return;
    _mcpToolsState.items = Array.isArray(d && d.items) ? d.items : [];
    _mcpToolsState.disabled = Array.isArray(d && d.disabled) ? d.disabled : [];
  } catch (e) {
    if (epoch !== _mcpToolsEpoch || seq !== _mcpToolsSeq) return;
    _mcpToolsState.err = (e && e.message) || '读取 MCP 工具开关失败';
  }
  if (epoch === _mcpToolsEpoch && seq === _mcpToolsSeq) renderMcpAdminToolsUi();
}

async function _mcpToolsSave(nextDisabled, okMsg) {
  const epoch = _mcpToolsEpoch;
  _mcpToolsState.busy = true;
  _mcpToolsState.err = '';
  _mcpToolsState.fb = '';
  renderMcpAdminToolsUi();
  try {
    const d = await apiFetch('/api/admin/mcp/tools', { method: 'PUT', body: { disabled: nextDisabled } });
    if (epoch !== _mcpToolsEpoch) return;
    _mcpToolsState.disabled = Array.isArray(d && d.disabled) ? d.disabled : nextDisabled;
    _mcpToolsState.fb = okMsg;
  } catch (e) {
    if (epoch !== _mcpToolsEpoch) return;
    _mcpToolsState.err = (e && e.message) || '保存 MCP 工具开关失败';
  } finally {
    if (epoch === _mcpToolsEpoch) {
      _mcpToolsState.busy = false;
      renderMcpAdminToolsUi();
    }
  }
}

async function _mcpToolsHandleClick(ev) {
  const btn = ev.target && ev.target.closest ? ev.target.closest('[data-mcp-toggle],[data-mcp-reset]') : null;
  if (!btn || _mcpToolsState.busy) return;
  if (btn.dataset.mcpReset) {
    await _mcpToolsSave([], '已恢复全部 MCP 工具启用');
    return;
  }
  const name = btn.dataset.mcpToggle;
  const cur = new Set(_mcpToolsState.disabled || []);
  const disabling = !cur.has(name);
  if (disabling) cur.add(name); else cur.delete(name);
  await _mcpToolsSave(
    Array.from(cur).sort(),
    disabling ? `已停用 ${name}：工具列表立即隐藏，调用立即拦截` : `已重新启用 ${name}`
  );
}
