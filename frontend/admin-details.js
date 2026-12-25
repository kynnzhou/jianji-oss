/* 管理台：确认表单、成员详情、邀请和审计。由 admin.js 绑定事件。 */
'use strict';

/* ---------------- 通用弹窗 ---------------- */
function dialog(html) {
  const mask = document.createElement('div');
  mask.className = 'ac-mask';
  mask.innerHTML = html;
  $('#acDialogs').appendChild(mask);
  const trigger = document.activeElement;
  const panel = mask.firstElementChild;
  panel.setAttribute('role', 'dialog');
  panel.setAttribute('aria-modal', 'true');
  panel.setAttribute('aria-label', $('h3, .nm', panel).textContent);
  const close = () => {
    if (!mask.isConnected) return;
    mask.remove();
    if (trigger?.isConnected) trigger.focus({ preventScroll: true });
  };
  // 取消按钮同时负责结束输入/确认 Promise；只关闭最上层，不穿透到成员详情。
  const cancel = $('#dlgNo, #dClose', panel);
  mask.addEventListener('click', e => { if (e.target === mask) cancel.click(); });
  mask.addEventListener('keydown', e => {
    if (e.isComposing || mask.nextElementSibling) return;
    if (e.key === 'Escape') {
      e.preventDefault(); e.stopPropagation(); cancel.click();
    } else if (e.key === 'Tab') {
      const items = $$('input, textarea, select, button, [tabindex="0"]', panel)
        .filter(x => !x.disabled && x.getClientRects().length);
      const first = items[0], last = items.at(-1);
      if (e.target === (e.shiftKey ? first : last)) {
        e.preventDefault(); (e.shiftKey ? last : first).focus();
      }
    }
  });
  cancel.focus({ preventScroll: true });
  return { mask, close };
}

function promptDlg({ title, info, label, value = '', confirmText = '确定', danger = false, password = false }) {
  return new Promise(resolve => {
    const { mask, close } = dialog(
      '<div class="ac-dlg"><h3>' + esc(title) + '</h3>' +
      (info ? '<p class="info">' + esc(info) + '</p>' : '') +
      (label ? '<label class="modal-label" for="dlgInp">' + esc(label) + '</label>' : '') +
      '<input class="ac-inp ac-inp2" id="dlgInp" type="' + (password ? 'password' : 'text') + '" style="margin-left:0;width:100%" value="' + esc(value) + '" autocomplete="off">' +
      '<div class="ac-dfoot"><button class="ghost-btn" id="dlgNo">取消</button>' +
      '<button class="ghost-btn' + (danger ? ' danger' : ' primary') + '" id="dlgOk">' + esc(confirmText) + '</button></div></div>');
    const inp = $('#dlgInp', mask);
    inp.focus(); inp.select();
    const done = v => { close(); resolve(v); };
    $('#dlgNo', mask).onclick = () => done(null);
    $('#dlgOk', mask).onclick = () => done(inp.value);
    inp.addEventListener('keydown', e => { if (!e.isComposing && e.key === 'Enter') done(inp.value); });
  });
}

function confirmDlg({ title, message, confirmText = '确定', danger = true }) {
  return new Promise(resolve => {
    const { mask, close } = dialog(
      '<div class="ac-dlg"><h3>' + esc(title) + '</h3><p class="info">' + esc(message) + '</p>' +
      '<div class="ac-dfoot"><button class="ghost-btn" id="dlgNo">取消</button>' +
      '<button class="ghost-btn' + (danger ? ' danger' : ' primary') + '" id="dlgOk">' + esc(confirmText) + '</button></div></div>');
    const done = v => { close(); resolve(v); };
    $('#dlgNo', mask).onclick = () => done(false);
    $('#dlgOk', mask).onclick = () => done(true);
    $('#dlgNo', mask).focus();
  });
}

function deleteFlow(u) {
  const dests = USERS.filter(x => x.id !== u.id && (x.status || 'active') === 'active');
  const { mask, close } = dialog(
    '<div class="ac-dlg"><h3>删除用户「' + esc(u.name) + '」</h3>' +
    '<p class="info">该账号名下有 <b class="num">' + (u.noteCount || 0) + ' 篇笔记</b>。删除前必须决定内容去向——令牌与个人配置一律清除，不可转移。</p>' +
    '<label class="ac-opt on" id="optT"><span class="rd"></span><span><b>转移给其他用户</b><span>笔记、笔记本、历史、分享、附件随归属改挂接收人</span></span></label>' +
    '<select class="ac-inp" id="dlgDest">' + dests.map(d => '<option value="' + esc(d.id) + '">' + esc(d.name) + '（' + (d.noteCount || 0) + ' 篇）</option>').join('') + '</select>' +
    '<label class="ac-opt" id="optP"><span class="rd"></span><span><b class="warn-red">彻底清除全部内容</b><span>笔记与附件即刻删除，不可恢复；需键入用户名确认</span></span></label>' +
    '<input class="ac-inp ac-inp2" id="dlgConfirm" style="display:none;margin-left:0;width:100%" placeholder="键入「' + esc(u.name) + '」以确认">' +
    '<div class="ac-dfoot"><button class="ghost-btn" id="dlgNo">取消</button>' +
    '<button class="ghost-btn danger" id="dlgOk">确认删除</button></div></div>');
  let mode = 'transfer';
  const optT = $('#optT', mask), optP = $('#optP', mask), confirmInp = $('#dlgConfirm', mask);
  optT.onclick = () => { mode = 'transfer'; optT.classList.add('on'); optP.classList.remove('on'); confirmInp.style.display = 'none'; };
  optP.onclick = () => { mode = 'purge'; optP.classList.add('on'); optT.classList.remove('on'); confirmInp.style.display = ''; confirmInp.value = ''; confirmInp.focus(); };
  $('#dlgNo', mask).onclick = close;
  $('#dlgOk', mask).onclick = async () => {
    if (mode === 'transfer' && !$('#dlgDest', mask).value) { toast('请选择接收用户'); return; }
    if (mode === 'purge' && confirmInp.value.trim() !== u.name) { toast('请准确键入用户名以确认'); return; }
    const q = mode === 'transfer' ? '?mode=transfer&transfer_to=' + encodeURIComponent($('#dlgDest', mask).value) : '?mode=purge';
    try {
      await afetch('/api/users/' + encodeURIComponent(u.id) + q, { method: 'DELETE' });
      toast('已删除用户 ' + u.name); close(); await loadUsers();
    } catch (e) { toast(e.message || '删除失败'); }
  };
}

async function detailDrawer(u) {
  const { mask, close } = dialog(
    '<div class="ac-drawer"><div class="dhead"><div class="nm">' + esc(displayNameOf(u)) +
    ' <span class="badge ' + (u.role === 'admin' ? 'adm">管理员' : 'mem">成员') + '</span>' +
    ' <span class="badge ' + ((u.status || 'active') === 'disabled' ? 'dis">已停用' : 'act">正常') + '</span></div>' +
    '<div class="dmeta">@' + esc(u.name) + ' · id ' + esc((u.id || '').slice(0, 8)) + '… · 笔记 ' + (u.noteCount || 0) + ' 篇 · 加入于 ' + esc(fmtDate(u.createdAt)) + '</div></div>' +
    '<div class="ac-dsec"><h4>AI 每日上限 <span class="dim" style="font-weight:400">全局默认见 设置中心 · AI 服务；此处可按用户覆盖</span></h4>' +
    '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">' +
    '<input id="dAiLimit" type="number" min="0" max="100000" class="modal-input" style="width:120px" placeholder="跟随全局">' +
    '<label style="display:flex;gap:4px;align-items:center;font-size:12px;color:var(--text-2)"><input type="checkbox" id="dAiFollow"> 跟随全局</label>' +
    '<button class="ghost-btn sm" id="dAiLimitSave">保存</button>' +
    '<span class="dim" id="dAiLimitHint" style="font-size:var(--fs-meta)"></span></div></div>' +
    '<div class="ac-dsec"><h4>活跃会话 <button class="ghost-btn sm" id="dOff">全部下线</button></h4><div id="dSess">读取中…</div></div>' +
    '<div class="ac-dsec"><h4>操作历史（审计摘录）</h4><div id="dAudit">读取中…</div></div>' +
    '<div class="ac-dfoot" style="padding:0 18px 16px"><button class="ghost-btn" id="dClose">关闭</button></div></div>');
  $('#dClose', mask).onclick = close;
  // Round44：按用户 AI 每日上限（null=跟随全局；0=不限；N=N 次）
  const aiLimitInput = $('#dAiLimit', mask);
  const aiFollow = $('#dAiFollow', mask);
  const aiHint = $('#dAiLimitHint', mask);
  const syncAiLimitUi = () => {
    const follow = aiFollow.checked;
    aiLimitInput.disabled = follow;
    if (follow) aiLimitInput.value = '';
    aiHint.textContent = follow ? '按全局默认执行'
      : (aiLimitInput.value === '0' ? '该用户不限次数' : '该用户单独限额');
  };
  aiFollow.checked = u.aiDailyLimit == null;
  if (!aiFollow.checked) aiLimitInput.value = u.aiDailyLimit;
  syncAiLimitUi();
  aiFollow.addEventListener('change', syncAiLimitUi);
  $('#dAiLimitSave', mask).onclick = async () => {
    if (!aiFollow.checked && aiLimitInput.value === '') { toast('先填次数，或勾选「跟随全局」'); return; }
    const limit = aiFollow.checked ? null : Math.max(0, Math.min(100000, Number(aiLimitInput.value) || 0));
    try {
      await afetch('/api/users/' + encodeURIComponent(u.id), { method: 'PUT', body: { aiDailyLimit: limit } });
      u.aiDailyLimit = limit;
      toast(limit == null ? '已恢复跟随全局' : (limit === 0 ? '已设为不限' : '已设为每日 ' + limit + ' 次'));
      syncAiLimitUi();
      loadUsers();
    } catch (e) { toast(e.message || '保存失败'); }
  };
  $('#dOff', mask).onclick = async () => {
    try {
      const d = await afetch('/api/users/' + encodeURIComponent(u.id) + '/sessions');
      const sids = (d.items || []).filter(x => x.sid);
      if (!sids.length) { toast('该账号当前没有在线会话'); return; }
      // 2026-09-30 审计 F4（红线⑩）：原来逐条 `.catch(()=>{})` 吞掉失败后无条件报
      // 「已下线其全部会话」，全批失败也说成成功。现在按失败数如实回话。
      let failed = 0;
      for (const s of sids) {
        await afetch('/api/sessions/' + encodeURIComponent(s.sid), { method: 'DELETE' }).catch(() => { failed++; });
      }
      toast(failed ? ('下线未完成：' + sids.length + ' 个会话中 ' + failed + ' 个失败，请重试')
                   : ('已下线其 ' + sids.length + ' 个会话'));
      loadSessions();
    } catch (e) { toast(e.message || '失败'); }
  };
  async function loadSessions() {
    try {
      const d = await afetch('/api/users/' + encodeURIComponent(u.id) + '/sessions');
      $('#dSess', mask).innerHTML = (d.items || []).map(s =>
        '<div class="ac-srow"><span class="m"><span class="l1">' + esc(s.ua || '未知设备') + '</span>' +
        '<span class="l2">' + esc(s.ip || '') + ' · 最后活跃 ' + esc(fmtWhen(s.lastUsedAt)) + '</span></span>' +
        '<button class="ghost-btn sm" data-sid="' + esc(s.sid) + '">踢出</button></div>').join('') || '<div class="dim">无活动会话</div>';
    } catch (e) { $('#dSess', mask).textContent = '读取失败：' + e.message; }
  }
  $('#dSess', mask).addEventListener('click', async e => {
    const b = e.target.closest ? e.target.closest('button[data-sid]') : null;
    if (!b) return;
    try { await afetch('/api/sessions/' + encodeURIComponent(b.dataset.sid), { method: 'DELETE' }); toast('已踢出'); loadSessions(); }
    catch (err) { toast(err.message || '踢出失败'); }
  });
  try {
    const d = await afetch('/api/audit?target=' + encodeURIComponent(u.id) + '&limit=20');
    $('#dAudit', mask).innerHTML = (d.items || []).map(a =>
      '<div class="logrow"><span class="t num">' + esc(fmtWhen(a.ts)) + '</span><span class="a">' + esc(a.action) + '</span><span class="d">' + esc((a.actor || '') + '：' + (a.detail || '')) + '</span></div>').join('') ||
      '<div class="dim">暂无记录</div>';
  } catch (e) { $('#dAudit', mask).textContent = '读取失败'; }
  loadSessions();
}

/* ---------------- 邀请视图 ---------------- */
function renderInvites(items) {
  $('#iRows').innerHTML = (items || []).map(i => {
    const badge = i.state === 'used' ? '<span class="badge act">已使用</span>'
      : i.state === 'expired' ? '<span class="badge dis">已过期</span>'
      : '<span class="badge mem">待用</span>';
    const acts = '<div class="rowacts">' +
      (i.state === 'active' ? '<button class="ri" data-a="copy" data-t="' + esc(i.token || '') + '" title="复制链接"><svg class="ic" aria-hidden="true"><use href="#i-copy"/></svg></button>' +
        '<button class="ri dgr" data-a="rev" data-id="' + esc(i.id) + '" title="撤销"><svg class="ic" aria-hidden="true"><use href="#i-x"/></svg></button>' : '') + '</div>';
    return '<tr><td>' + esc(i.name) + '</td>' +
      '<td class="dim mono" style="font-size:var(--fs-meta)">/index.html?invite=' + esc((i.token || '').slice(0, 8)) + '…</td>' +
      '<td class="num dim">' + esc(fmtDate(i.expiresAt)) + ' 到期</td><td>' + badge + '</td>' +
      '<td class="dim">' + esc(i.usedBy ? '已注册' : '—') + '</td><td>' + acts + '</td></tr>';
  }).join('') || '<tr><td colspan="6" class="dim" style="text-align:center;padding:24px">还没有邀请链接</td></tr>';
}

async function loadInvites() {
  try { const d = await afetch('/api/invitations'); renderInvites(d.items); }
  catch (e) { toast(e.message || '邀请加载失败'); }
}

// 剪贴板写入：Clipboard API 仅 secure context（https/localhost）可用，本项目现实部署是
// 局域网 http——navigator.clipboard 为 undefined，writeText 抛**同步** TypeError，
// .catch 根本接不住（R6 审计 P1：表现为零反馈死按钮）。与 insights.js copyText 同款：
// 先做存在性判断，再 textarea+execCommand 降级。
async function copyText(text) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* 走降级 */ }
  }
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    return ok;
  } catch (e2) { return false; }
}

async function newInvite() {
  const name = await promptDlg({ title: '生成邀请链接', label: '受邀人备注名（如：仓库小王）', confirmText: '生成' });
  if (name === null) return;
  let d;
  try {
    d = await afetch('/api/invitations', { method: 'POST', body: { name: name.trim() || '受邀用户', days: 7 } });
  } catch (e) { toast(e.message || '生成失败'); return; }
  // R6 审计 P1：剪贴板失败不得伪装成「生成失败」——邀请其实已创建成功，
  // 旧写法把它 catch 成失败话术，诱导管理员重复建号。复制单独回话。
  const url = location.origin + d.url;
  const ok = await copyText(url);
  toast(ok ? '邀请链接已复制到剪贴板' : '链接：' + url);
  await loadInvites();
}

/* ---------------- 审计视图 ---------------- */
let auditBefore = 0, auditItems = [];

function fillAuditTargets() {
  const sel = $('#aTarget');
  const prev = sel.value;
  sel.innerHTML = '<option value="">目标：全部</option>' + USERS.map(u => '<option value="' + esc(u.id) + '">' + esc(u.name) + '</option>').join('');
  if ([...sel.options].some(o => o.value === prev)) sel.value = prev;
}

async function loadAudit(reset) {
  if (reset) { auditBefore = 0; auditItems = []; }
  try {
    const q = new URLSearchParams({ limit: '50' });
    if (auditBefore) q.set('before', auditBefore);
    const act = $('#aAction').value, tgt = $('#aTarget').value;
    if (act) q.set('action', act);   // 后端 target 过滤已支持；action 过滤本地做（数据量小）
    if (tgt) q.set('target', tgt);
    const d = await afetch('/api/audit?' + q.toString());
    let items = d.items || [];
    if (act) items = items.filter(x => x.action === act);
    auditItems = reset ? items : auditItems.concat(items);
    auditBefore = d.nextBefore || 0;
    $('#aRows').innerHTML = auditItems.map(a =>
      '<div class="logrow"><span class="t num">' + esc(fmtAuditTime(a.ts)) + '</span>' +
      '<span class="a">' + esc(a.action) + '</span><span class="d">' + esc((a.actor || '') + '：' + (a.detail || '')) + (a.ip ? ' <span class="dim">@ ' + esc(a.ip) + '</span>' : '') + '</span></div>').join('') ||
      '<div class="dim" style="padding:18px;text-align:center">暂无记录</div>';
    $('#btnAuditMore').hidden = !d.nextBefore;
  } catch (e) { toast(e.message || '审计加载失败'); }
}
