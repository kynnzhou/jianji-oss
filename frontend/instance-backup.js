/* =========================================================================
 * 简记 · instance-backup.js
 * Round61：管理员整实例备份与迁移网页界面（仅管理员可见）
 * 对照稿：design/round61-instance-backup.html
 * 后端接口：/api/admin/instance-backups*
 * 安全边界：仅提供创建、列表、复验、下载、轮转和隔离恢复命令生成，禁止原位覆盖恢复。
 * ========================================================================= */
'use strict';

let _ibState = { dir: '', layout: 'native', appVersion: '', schemaVersion: 0, records: [], loading: false, busy: false, detail: null, plan: null, rotate: null, feedback: '', err: '' };
let _ibEpoch = 0;
let _ibSeq = 0;

const _IB_LAYOUTS = { native: '原生', docker: 'Docker', fnos: '飞牛' };

function _ibName(archivePath) {
  return String(archivePath || '').split(/[\\/]/).pop() || '';
}

function _ibFmtTime(row) {
  if (row.createdAt) return String(row.createdAt).replace('T', ' ').replace(/\.\d+Z$/, ' UTC').replace(/Z$/, ' UTC');
  const m = _ibName(row.archive).match(/^jianji-(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)/);
  return m ? `${m[1]}-${m[2]}-${m[3]} ${m[4]}:${m[5]} UTC` : _ibName(row.archive) || '未知时间';
}

function _ibEligible(row) {
  return !!(row && row.valid && row.compatible);
}

function clearInstanceBackupsUi() {
  _ibEpoch++;
  _ibState = { dir: '', layout: 'native', appVersion: '', schemaVersion: 0, records: [], loading: false, busy: false, detail: null, plan: null, rotate: null, feedback: '', err: '' };
  const card = document.getElementById('instanceBackupCard');
  if (card) { card.hidden = true; card.innerHTML = ''; }
}

function _ibHeading(title, subtitle) {
  return `<div class="settings-page-title"><h3><button type="button" class="trail" data-ib="home">数据与存储</button><svg class="ic ic-ctl" aria-hidden="true"><use href="#i-chevron-right"/></svg>${esc(title)}<span class="settings-admin-badge">管理员</span></h3><p>${esc(subtitle)}</p></div>`;
}

function _ibRenderRow(row, idx) {
  const name = _ibName(row.archive);
  const valid = !!row.valid;
  const ok = _ibEligible(row);
  const layoutLabel = _IB_LAYOUTS[row.sourceLayout] || row.sourceLayout || '未知';
  return `<div class="ib-record" role="listitem">
    <div><strong>${esc(_ibFmtTime(row).slice(0, 10))}</strong><small>${esc(_ibFmtTime(row).slice(11))}</small></div>
    <div>${valid ? `${esc(layoutLabel)}<small>${esc(row.appVersion || '—')} · 结构 ${esc(row.schemaVersion)}</small>` : '<span class="ib-muted">无法读取</span>'}</div>
    <span class="ib-state ${valid ? '' : 'bad'}">${valid ? '校验通过' : '校验失败'}</span>
    ${valid ? `<span class="ib-state ${ok ? '' : 'warn'}">${ok ? '兼容' : '不兼容'}</span>` : '<span class="ib-muted">未判断</span>'}
    <div class="ib-row-tools">
      <button type="button" class="ib-link" data-ib="detail" data-idx="${idx}">${ok ? '详情' : '查看原因'}</button>
      ${valid ? `<button type="button" class="ib-link" data-ib="download" data-name="${esc(name)}">下载</button>` : ''}
      ${ok ? `<button type="button" class="ib-link" data-ib="plan" data-idx="${idx}">恢复命令</button>` : ''}
    </div>
  </div>`;
}

function renderInstanceBackupsUi() {
  const card = document.getElementById('instanceBackupCard');
  if (!card) return;
  const admin = !!(currentUser && typeof isAdminUser === 'function' && isAdminUser(currentUser, usersCache));
  card.hidden = !admin;
  if (!admin) { card.innerHTML = ''; card.onclick = null; return; }
  card.onclick = _ibHandleClick;
  const s = _ibState;
  const fb = (s.err ? `<div class="import-error" role="alert">${esc(s.err)}</div>` : '')
    + (s.feedback ? `<div class="import-result" role="status">${esc(s.feedback)}</div>` : '');

  if (s.detail) {
    const row = s.detail, ok = _ibEligible(row);
    const body = !row.valid
      ? `<div class="import-error" role="alert">${esc(row.error || '校验失败')}。无法判断版本兼容性，已阻止恢复。</div>`
      : `<div class="import-result"><b>校验通过</b>　整包及文件摘要、大小、清单、SQLite 完整性、结构版本和附件表均已核对。</div>
        <dl class="ib-facts">
          <dt>来源</dt><dd>${esc(_IB_LAYOUTS[row.sourceLayout] || row.sourceLayout)} · ${esc(row.appVersion)} · 数据库结构 ${esc(row.schemaVersion)}</dd>
          <dt>目标</dt><dd>目标程序 ${esc(s.appVersion)} · 数据库结构 ${esc(s.schemaVersion)}</dd>
          <dt>版本兼容性</dt><dd>${row.compatible ? '兼容（已通过版本与结构检查）' : '<b class="ib-warn">不兼容，源应用或库结构版本更高，禁止降级恢复。</b>'}</dd>
          <dt>整包 SHA-256</dt><dd><code>${esc(row.sha256 || '')}</code></dd>
        </dl>
        ${(row.warnings && row.warnings.length) ? `<div class="import-warnings"><b>注意</b>　${esc(row.warnings.join('。'))}</div>` : ''}
        <div class="import-stats ib-stats">
          <div><span>笔记（含回收站）</span><b>${esc(row.noteCount)}</b></div>
          <div><span>登记附件</span><b>${esc(row.attachmentCount)}</b></div>
          <div><span>附件大小</span><b>${(Number(row.attachmentBytes || 0) / 1048576).toFixed(2)} MiB</b></div>
          <div><span>配置文件</span><b>${row.hasConfig ? '已包含' : '无'}</b></div>
        </div>`;
    card.innerHTML = _ibHeading('校验详情', `${_ibFmtTime(row)} · 校验只使用临时目录，不改动当前实例。`)
      + `<section class="settings-card"><div class="ib-bar"><h4>归档详情</h4><button type="button" class="ghost-btn" data-ib="verify-one" data-name="${esc(_ibName(row.archive))}"${s.busy ? ' disabled' : ''}>重新校验</button></div>
        <code>${esc(_ibName(row.archive))}</code>${fb}${body}
        <p class="settings-note">只处理可信来源。SHA-256 能发现损坏，不能认证来源。</p></section>
        <div class="modal-actions"><button type="button" class="ghost-btn" data-ib="home">返回归档记录</button>${ok ? `<button type="button" class="ghost-btn primary" data-ib="plan-name" data-name="${esc(_ibName(row.archive))}">查看隔离恢复命令</button>` : ''}</div>`;
    return;
  }
  if (s.plan) {
    const p = s.plan, cmds = p.commands || {};
    const rows = [['原生', 'native'], ['Docker', 'docker'], ['飞牛', 'fnos']].map(([label, key]) =>
      `<div class="ib-plan"><span>${esc(label)}</span><code>${esc(cmds[key] || '')}</code><button type="button" class="ghost-btn sm" data-ib="copy-cmd" data-cmd="${esc(cmds[key] || '')}">复制</button></div>`
    ).join('');
    card.innerHTML = _ibHeading('隔离恢复指引', `${_ibName(p.record && p.record.archive)} · 仅生成独立空目录恢复命令`)
      + `<section class="settings-card"><div class="ib-section-label">安全说明</div>
        <p class="ib-muted">${esc(p.note || '为保护运行中的实例，恢复只允许写入全新空目录，不会覆盖或合并现有数据；请先停止目标服务后再切换目录。')}</p>
        <div class="ib-plans">${rows}</div>${fb}
        <div class="modal-actions"><button type="button" class="ghost-btn" data-ib="home">返回归档记录</button></div></section>`;
    return;
  }
  const rotateHtml = s.rotate ? `<div class="ib-rotate-box">
    <div><b>轮转预览</b>：保留最新 ${esc(s.rotate.keep)} 份兼容归档，将清理 <b>${(s.rotate.candidates || []).length}</b> 份旧归档（跳过不兼容/损坏 ${esc(s.rotate.skipped || 0)} 份）。</div>
    ${(s.rotate.candidates || []).length
      ? `<ul class="ib-rotate-list">${s.rotate.candidates.map(c => `<li><code>${esc(_ibName(c))}</code></li>`).join('')}</ul>
         <div class="ib-bar-tools"><button type="button" class="ghost-btn" data-ib="rotate-cancel"${s.busy ? ' disabled' : ''}>取消</button><button type="button" class="ghost-btn danger" data-ib="rotate-apply" data-keep="${esc(s.rotate.keep)}"${s.busy ? ' disabled' : ''}>确认清理这 ${s.rotate.candidates.length} 份</button></div>`
      : '<div class="ib-muted">当前没有可清理的旧归档。</div>'}
  </div>` : '';
  const listHtml = s.loading
    ? '<div class="ib-empty"><p class="ib-muted">正在读取归档记录…</p></div>'
    : (s.records.length
      ? `<div class="ib-records"><div class="ib-record ib-heading"><span>归档时间</span><span>来源与版本</span><span>完整性</span><span>目标兼容性</span><span></span></div>
         <div role="list" aria-label="按归档时间倒序排列">${s.records.map(_ibRenderRow).join('')}</div></div>
         <div class="ib-foot">${s.records.length} 份归档中，${s.records.filter(_ibEligible).length} 份校验通过且版本兼容。目标程序 ${esc(s.appVersion)} · 数据库结构 ${esc(s.schemaVersion)}</div>`
      : '<div class="ib-empty"><b>暂无归档</b><p class="ib-muted">点击「立即创建备份」生成整实例快照（含数据库、登记附件与可用配置）。</p></div>');
  const notice = '<div class="modal-info settings-note-warn ib-notice"><svg class="ic" aria-hidden="true"><use href="#i-shield"/></svg><div><b>完整备份未加密</b>可能包含所有用户的笔记、会话和服务凭据。请将归档保存在受限目录并另存离机副本，勿上传到个人「导入与迁移」入口。</div></div>';
  card.innerHTML = notice + `<section class="settings-card">
    <div class="ib-bar">
      <div><h4>实例备份</h4><div class="ib-loc"><svg class="ic" aria-hidden="true"><use href="#i-folder"/></svg><code>${esc(s.dir || '读取中…')}</code></div></div>
      <div class="ib-bar-tools">
        <button type="button" class="ghost-btn" data-ib="rotate-preview"${s.busy || s.loading ? ' disabled' : ''}>轮转预览</button>
        <button type="button" class="ghost-btn" data-ib="verify-all"${s.busy || s.loading || !s.records.length ? ' disabled' : ''}>全部复验</button>
        <button type="button" class="ghost-btn primary" data-ib="create"${s.busy ? ' disabled' : ''}>${s.busy ? '处理中…' : '立即创建备份'}</button>
      </div>
    </div>
    <div aria-live="polite">${fb}${rotateHtml}</div>${listHtml}
  </section>`;
}

async function loadInstanceBackups() {
  const card = document.getElementById('instanceBackupCard');
  if (!card) return;
  const admin = !!(currentUser && typeof isAdminUser === 'function' && isAdminUser(currentUser, usersCache));
  if (!admin) { card.hidden = true; card.innerHTML = ''; return; }
  const epoch = _ibEpoch;
  const seq = ++_ibSeq;
  _ibState.loading = true;
  _ibState.err = '';
  renderInstanceBackupsUi();
  try {
    const data = await apiFetch('/api/admin/instance-backups');
    if (epoch !== _ibEpoch || seq !== _ibSeq) return;
    _ibState.dir = data.dir || '';
    _ibState.layout = data.layout || 'native';
    _ibState.appVersion = data.appVersion || '';
    _ibState.schemaVersion = data.schemaVersion || 0;
    _ibState.records = Array.isArray(data.records) ? data.records : [];
  } catch (e) {
    if (epoch !== _ibEpoch || seq !== _ibSeq) return;
    _ibState.err = (e && e.message) || '读取实例备份列表失败';
  } finally {
    if (epoch === _ibEpoch && seq === _ibSeq) { _ibState.loading = false; renderInstanceBackupsUi(); }
  }
}

async function _ibDownload(name) {
  if (!name || _ibState.busy) return;
  const epoch = _ibEpoch;
  _ibState.busy = true; _ibState.err = ''; _ibState.feedback = '正在准备归档下载…';
  renderInstanceBackupsUi();
  try {
    const res = await fetch(API_BASE + '/api/admin/instance-backups/' + encodeURIComponent(name) + '/download', {
      credentials: 'same-origin', headers: { 'X-Jianji-CSRF': '1' },
    });
    if (!res.ok) {
      let msg = '下载失败（HTTP ' + res.status + '）';
      try { const j = await res.json(); if (j && j.detail) msg = j.detail; } catch (_) {}
      throw new Error(msg);
    }
    const blob = await res.blob();
    if (epoch !== _ibEpoch) return;
    downloadBlob(blob, name);
    _ibState.feedback = '已开始下载 ' + name;
  } catch (e) {
    if (epoch !== _ibEpoch) return;
    _ibState.err = (e && e.message) || '下载失败';
  } finally {
    if (epoch === _ibEpoch) { _ibState.busy = false; renderInstanceBackupsUi(); }
  }
}

async function _ibHandleClick(ev) {
  const btn = ev.target && ev.target.closest ? ev.target.closest('[data-ib]') : null;
  if (!btn) return;
  const act = btn.dataset.ib;
  const epoch = _ibEpoch;
  if (act === 'home') {
    _ibState.detail = null; _ibState.plan = null; _ibState.err = ''; _ibState.feedback = '';
    renderInstanceBackupsUi();
    return;
  }
  if (act === 'rotate-cancel') {
    _ibState.rotate = null; renderInstanceBackupsUi(); return;
  }
  if (act === 'copy-cmd') {
    const cmd = btn.dataset.cmd || '';
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) await navigator.clipboard.writeText(cmd);
      else if (typeof fallbackCopy === 'function') fallbackCopy(cmd);
      if (epoch === _ibEpoch) { _ibState.feedback = '已复制恢复命令'; _ibState.err = ''; renderInstanceBackupsUi(); }
    } catch (_) {
      if (epoch === _ibEpoch) { _ibState.err = '复制失败，请手动选中命令复制'; renderInstanceBackupsUi(); }
    }
    return;
  }
  if (act === 'download') { await _ibDownload(btn.dataset.name || ''); return; }
  if (_ibState.busy) return;
  _ibState.busy = true; _ibState.err = ''; _ibState.feedback = '';
  try {
    if (act === 'create') {
      _ibState.feedback = '正在打包数据库与附件并校验…'; renderInstanceBackupsUi();
      const res = await apiFetch('/api/admin/instance-backups/create', { method: 'POST' });
      if (epoch !== _ibEpoch) return;
      _ibState.feedback = '已创建并校验归档：' + _ibName(res.record && res.record.archive);
      _ibState.detail = null; _ibState.plan = null; _ibState.rotate = null;
      _ibState.busy = false;
      await loadInstanceBackups();
      return;
    }
    if (act === 'detail') {
      const row = _ibState.records[Number(btn.dataset.idx)];
      if (!row) return;
      _ibState.detail = row; _ibState.plan = null; _ibState.rotate = null;
      renderInstanceBackupsUi();
      return;
    }
    if (act === 'verify-one') {
      const name = btn.dataset.name || '';
      _ibState.feedback = '正在独立复验归档…'; renderInstanceBackupsUi();
      const res = await apiFetch('/api/admin/instance-backups/' + encodeURIComponent(name) + '/verify', { method: 'POST' });
      if (epoch !== _ibEpoch) return;
      _ibState.detail = Object.assign({}, res.record, { valid: true });
      _ibState.feedback = '复验通过：' + name;
    } else if (act === 'verify-all') {
      let ok = 0, bad = 0;
      const updated = [];
      for (let i = 0; i < _ibState.records.length; i++) {
        const row = _ibState.records[i];
        const name = _ibName(row.archive);
        _ibState.feedback = `正在复验 (${i + 1}/${_ibState.records.length})：${name}`;
        renderInstanceBackupsUi();
        try {
          const res = await apiFetch('/api/admin/instance-backups/' + encodeURIComponent(name) + '/verify', { method: 'POST' });
          if (epoch !== _ibEpoch) return;
          updated.push(Object.assign({}, res.record, { valid: true }));
          ok++;
        } catch (e) {
          updated.push(Object.assign({}, row, { valid: false, error: (e && e.message) || '校验失败' }));
          bad++;
        }
      }
      if (epoch !== _ibEpoch) return;
      _ibState.records = updated;
      _ibState.feedback = `全部复验完成：通过 ${ok} 份` + (bad ? `，失败 ${bad} 份` : '');
    } else if (act === 'plan' || act === 'plan-name') {
      const name = act === 'plan-name' ? (btn.dataset.name || '') : _ibName((_ibState.records[Number(btn.dataset.idx)] || {}).archive);
      if (!name) return;
      const res = await apiFetch('/api/admin/instance-backups/' + encodeURIComponent(name) + '/restore-plan', { method: 'POST' });
      if (epoch !== _ibEpoch) return;
      _ibState.plan = res; _ibState.detail = null;
    } else if (act === 'rotate-preview') {
      _ibState.detail = null; _ibState.plan = null;
      const res = await apiFetch('/api/admin/instance-backups/rotate', { method: 'POST', body: { keep: 3, apply: false } });
      if (epoch !== _ibEpoch) return;
      _ibState.rotate = res;
    } else if (act === 'rotate-apply') {
      const keep = Math.max(1, parseInt(btn.dataset.keep || '3', 10) || 3);
      const res = await apiFetch('/api/admin/instance-backups/rotate', { method: 'POST', body: { keep: keep, apply: true } });
      if (epoch !== _ibEpoch) return;
      const removed = (res.candidates || []).length;
      _ibState.rotate = null;
      _ibState.feedback = removed ? `已清理 ${removed} 份旧归档` : '没有可清理的旧归档';
      _ibState.busy = false;
      await loadInstanceBackups();
      return;
    }
  } catch (e) {
    if (epoch !== _ibEpoch) return;
    _ibState.err = (e && e.message) || '操作失败，请稍后重试';
  } finally {
    if (epoch === _ibEpoch) { _ibState.busy = false; renderInstanceBackupsUi(); }
  }
}
