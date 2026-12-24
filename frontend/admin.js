/* =========================================================================
 * 简记 · admin.js —— 管理控制台（M3）
 * 独立页面脚本：不依赖主应用模块（api.js/store.js 等），自带同源 fetch 助手；
 * 凭据 = HttpOnly cookie（与主应用同一会话），写操作带 X-Jianji-CSRF。
 * 视图：用户（改名/重置/角色/停用/删除含归属转移/详情抽屉）· 邀请 · 审计。
 * 权限：后端 require() 是硬防线；本页仅做体验层拦截（非 admin 见门页）。
 * ========================================================================= */
'use strict';

const $ = (s, el) => (el || document).querySelector(s);
const $$ = (s, el) => [...(el || document).querySelectorAll(s)];
// esc 由 shared.js 提供（R7 审计 D3-002：三页镜像单源化，admin.html 与 index/share
// 同载 shared.js）；fmtDate/fmtWhen 仍是本页私有实现（日期语义与主应用略有差异，见下）。

async function afetch(path, opts) {
  opts = opts || {};
  const res = await fetch(path, {
    method: opts.method || 'GET',
    credentials: 'same-origin',
    headers: Object.assign({ 'Content-Type': 'application/json', 'X-Jianji-CSRF': '1' }, opts.headers),
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  });
  let data = null;
  try { data = await res.json(); } catch (e) { /* 非 JSON */ }
  if (res.status === 401) {
    ME = null;
    USERS = [];
    const gate = $('#gateNoAuth');
    if (gate) gate.hidden = false;
    const who = $('#whoami');
    if (who) who.textContent = '';
    $('#acDialogs').replaceChildren();
  }
  if (!res.ok || (data && data.ok === false)) {
    const err = new Error((data && (data.detail || data.error)) || ('HTTP ' + res.status));
    err.status = res.status;
    throw err;
  }
  return data || {};
}

function toast(msg) {
  const el = $('#acToast');
  el.textContent = msg;
  el.hidden = false;
  el.classList.add('show');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove('show'), 2400);
}

function fmtDate(ts) {
  if (!ts) return '—';
  return new Date(ts).toLocaleDateString('zh-CN', { year: 'numeric', month: 'numeric', day: 'numeric' });
}
// 审计流水行的「月/日 时:分」紧凑格式，收口到此唯一实现（此前内联 toLocaleString 散落）
function fmtAuditTime(ts) {
  if (!ts) return '';
  return new Date(ts).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}
function fmtWhen(ts) {
  if (!ts) return '—';
  const diff = Date.now() - ts;
  if (diff < 60000) return '刚刚';
  if (diff < 3600000) return Math.floor(diff / 60000) + ' 分钟前';
  if (diff < 86400000) return Math.floor(diff / 3600000) + ' 小时前';
  if (diff < 7 * 86400000) return Math.floor(diff / 86400000) + ' 天前';
  return fmtDate(ts);
}

let ME = null;
let USERS = [];
let invitesLastToken = '';

/* ---------------- 通用弹窗 ---------------- */
function dialog(html) {
  const mask = document.createElement('div');
  mask.className = 'ac-mask';
  mask.innerHTML = html;
  $('#acDialogs').appendChild(mask);
  const close = () => mask.remove();
  mask.addEventListener('click', e => { if (e.target === mask) close(); });
  return { mask, close };
}

function promptDlg({ title, info, label, value = '', confirmText = '确定', danger = false, password = false }) {
  return new Promise(resolve => {
    const { mask, close } = dialog(
      '<div class="ac-dlg"><h3>' + esc(title) + '</h3>' +
      (info ? '<p class="info">' + esc(info) + '</p>' : '') +
      (label ? '<label class="modal-label">' + esc(label) + '</label>' : '') +
      '<input class="ac-inp ac-inp2" id="dlgInp" type="' + (password ? 'password' : 'text') + '" style="margin-left:0;width:100%" value="' + esc(value) + '" autocomplete="off">' +
      '<div class="ac-dfoot"><button class="ghost-btn" id="dlgNo">取消</button>' +
      '<button class="ghost-btn' + (danger ? ' danger' : ' primary') + '" id="dlgOk">' + esc(confirmText) + '</button></div></div>');
    const inp = $('#dlgInp', mask);
    inp.focus(); inp.select();
    const done = v => { close(); resolve(v); };
    $('#dlgNo', mask).onclick = () => done(null);
    $('#dlgOk', mask).onclick = () => done(inp.value);
    inp.addEventListener('keydown', e => { if (e.key === 'Enter') done(inp.value); if (e.key === 'Escape') done(null); });
    mask.addEventListener('click', e => { if (e.target === mask) done(null); });
  });
}

function confirmDlg({ title, message, confirmText = '确定', danger = true }) {
  return new Promise(resolve => {
    const { mask, close } = dialog(
      '<div class="ac-dlg"><h3>' + esc(title) + '</h3><p class="info">' + esc(message) + '</p>' +
      '<div class="ac-dfoot"><button class="ghost-btn" id="dlgNo">取消</button>' +
      '<button class="ghost-btn' + (danger ? ' danger' : ' primary') + '" id="dlgOk">' + esc(confirmText) + '</button></div></div>');
    // 点遮罩/Esc 必须 resolve(null)（仿 promptDlg）：否则 Promise 永不 settle，调用方 await 挂死（审计）
    const onKey = e => { if (e.key === 'Escape') done(null); };
    const done = v => { document.removeEventListener('keydown', onKey); close(); resolve(v); };
    document.addEventListener('keydown', onKey);
    $('#dlgNo', mask).onclick = () => done(false);
    $('#dlgOk', mask).onclick = () => done(true);
    mask.addEventListener('click', e => { if (e.target === mask) done(null); });
    $('#dlgNo', mask).focus();
  });
}

/* ---------------- 用户视图 ---------------- */
const adminCount = () => USERS.filter(u => u.role === 'admin' && (u.status || 'active') === 'active').length;

// 停用 / 启用成员：行内按钮的悬停说明与操作后的提示——写明公开分享会跟着暂停 / 恢复
// （设计稿 design/round54-mcp-write-safety.html 逐字一致，守卫 tests/frontend/mcp-safety.test.cjs 比对）
const USER_STATUS_TITLE = {
  disable: '停用：下线其全部会话，公开分享暂停访问',
  enable: '启用：可重新登录，公开分享恢复访问',
};
const USER_STATUS_TOAST = {
  disable: '已停用（其全部会话已下线，公开分享已暂停访问）',
  enable: '已启用（公开分享恢复访问）',
};

function userRow(u) {
  const isSelf = ME && u.id === ME.id;
  const disabled = (u.status || 'active') === 'disabled';
  const acts = [];
  acts.push('<button class="ri" data-a="detail" title="详情">👁</button>');
  acts.push('<button class="ri" data-a="rename" title="改登录名">✎</button>');
  acts.push('<button class="ri" data-a="display" title="改显示名">🏷</button>');
  if (!isSelf) {
    acts.push('<button class="ri" data-a="reset" title="重置密码">🔑</button>');
    // Round36：按用户 AI 授权（管理员恒开通，行内不显示开关）
    acts.push((u.aiEnabled === false)
      ? '<button class="ri" data-a="ai-on" title="开通 AI">🚫✨</button>'
      : '<button class="ri" data-a="ai-off" title="停用 AI">✨</button>');
    if (u.role !== 'admin') {
      acts.push('<button class="ri" data-a="promote" title="升为管理员">⇧</button>');
      acts.push(disabled
        ? '<button class="ri" data-a="enable" title="' + USER_STATUS_TITLE.enable + '">▶</button>'
        : '<button class="ri" data-a="disable" title="' + USER_STATUS_TITLE.disable + '">⏸</button>');
      acts.push('<button class="ri dgr" data-a="del" title="删除">🗑</button>');
    } else if (adminCount() > 1) {
      acts.push('<button class="ri" data-a="demote" title="降为成员">⇩</button>');
    }
  }
  return '<tr data-id="' + esc(u.id) + '"' + (disabled ? ' class="dim"' : '') + '>' +
    '<td><b>' + esc(displayNameOf(u)) + '</b>' +
    ((u.displayName || '').trim() ? ' <span class="dim">@' + esc(u.name) + '</span>' : '') +
    (isSelf ? ' <span class="badge cur">当前</span>' : '') + '</td>' +
    '<td><span class="badge ' + (u.role === 'admin' ? 'adm">管理员' : 'mem">成员') + '</span></td>' +
    '<td><span class="badge ' + (disabled ? 'dis">已停用' : 'act">正常') + '</span></td>' +
    '<td class="num">' + (u.noteCount != null ? u.noteCount : '—') + '</td>' +
    '<td class="num dim">' + esc(fmtWhen(u.lastLoginAt)) + '</td>' +
    '<td class="num dim">' + esc(fmtDate(u.createdAt)) + '</td>' +
    '<td><div class="rowacts">' + acts.join('') + '</div></td></tr>';
}

function renderUsers() {
  const q = ($('#uSearch').value || '').trim().toLowerCase();
  const role = $('#uRole').value, st = $('#uStatus').value;
  const rows = USERS.filter(u =>
    (!q || u.name.toLowerCase().includes(q) || (u.displayName || '').toLowerCase().includes(q)) &&
    (!role || u.role === role) &&
    (!st || (u.status || 'active') === st));
  $('#uRows').innerHTML = rows.map(userRow).join('') ||
    '<tr><td colspan="7" class="dim" style="text-align:center;padding:24px">没有匹配的用户</td></tr>';
  $('#uPager').textContent = '共 ' + USERS.length + ' 人';
}

async function loadUsers() {
  try {
    const d = await afetch('/api/users');
    USERS = d.users || [];
    renderUsers();
    fillAuditTargets();
  } catch (e) { toast(e.message || '用户加载失败'); }
}

async function userAction(u, act) {
  try {
    if (act === 'rename') {
      const name = await promptDlg({ title: '改登录名', info: '登录名用于登录，改动后旧名立即失效。', label: '新登录名', value: u.name, confirmText: '改名' });
      if (name && name.trim()) { await afetch('/api/users/' + encodeURIComponent(u.id), { method: 'PUT', body: { name: name.trim() } }); toast('已改登录名'); await loadUsers(); }
    } else if (act === 'display') {
      const dn = await promptDlg({ title: '改「' + displayNameOf(u) + '」的显示名', info: '显示名是列表里大家看到的名字；留空提交则回退登录名「' + u.name + '」。', label: '显示名（≤40 字，可重复）', value: (u.displayName || '').trim(), confirmText: '保存' });
      if (dn !== null && dn.trim().length <= 40) {
        await afetch('/api/users/' + encodeURIComponent(u.id), { method: 'PUT', body: { displayName: dn.trim() } });
        toast(dn.trim() ? ('显示名已改为 ' + dn.trim()) : '显示名已清除'); await loadUsers();
      } else if (dn !== null && dn.trim().length > 40) { toast('显示名过长（≤40 字）'); }
    } else if (act === 'reset') {
      const p1 = await promptDlg({ title: '重置「' + u.name + '」的密码', info: '其当前会话立即失效；下次登录用新密码。', label: '新密码（≥8 位）', confirmText: '重置', password: true });
      if (p1) { await afetch('/api/users/' + encodeURIComponent(u.id), { method: 'PUT', body: { pass: p1 } }); toast('已重置'); }
    } else if (act === 'promote') {
      if (await confirmDlg({ title: '升为管理员？', message: '「' + u.name + '」将获得全部管理权限（含审计与删除用户）。', danger: false, confirmText: '升为管理员' })) {
        await afetch('/api/users/' + encodeURIComponent(u.id) + '/role', { method: 'PUT', body: { role: 'admin' } }); toast('已升权'); await loadUsers();
      }
    } else if (act === 'demote') {
      if (await confirmDlg({ title: '降为成员？', message: '「' + u.name + '」将失去管理权限。', confirmText: '降级' })) {
        await afetch('/api/users/' + encodeURIComponent(u.id) + '/role', { method: 'PUT', body: { role: 'user' } }); toast('已降级'); await loadUsers();
      }
    } else if (act === 'disable' || act === 'enable') {
      await afetch('/api/users/' + encodeURIComponent(u.id) + '/status', { method: 'PUT', body: { status: act === 'disable' ? 'disabled' : 'active' } });
      toast(USER_STATUS_TOAST[act]); await loadUsers();
    } else if (act === 'ai-off' || act === 'ai-on') {
      // Round36：按用户 AI 授权——开关管「允许谁用」，日限额管「能用多少」
      const to = act === 'ai-on';
      if (await confirmDlg({ title: to ? '开通 AI？' : '停用 AI？',
          message: to ? '「' + esc(u.name) + '」将可以使用 AI 对话、摘要与标签建议。'
                      : '「' + esc(u.name) + '」将无法使用 AI 对话、摘要与标签建议；已产生的笔记内容不受影响。',
          danger: !to, confirmText: to ? '开通' : '停用' })) {
        await afetch('/api/users/' + encodeURIComponent(u.id), { method: 'PUT', body: { aiEnabled: to } });
        toast(to ? '已开通 AI' : '已停用 AI'); await loadUsers();
      }
    } else if (act === 'del') {
      deleteFlow(u);
    } else if (act === 'detail') {
      detailDrawer(u);
    }
  } catch (e) { toast(e.message || '操作失败'); }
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
    '<span class="dim" id="dAiLimitHint" style="font-size:11px"></span></div></div>' +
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
  mask.addEventListener('click', e => { if (e.target === mask) close(); });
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
      (i.state === 'active' ? '<button class="ri" data-a="copy" data-t="' + esc(i.token || '') + '" title="复制链接">⧉</button>' +
        '<button class="ri dgr" data-a="rev" data-id="' + esc(i.id) + '" title="撤销">✕</button>' : '') + '</div>';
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
const AUDIT_ACTIONS = ['user.create', 'user.rename', 'user.reset_pass', 'user.delete', 'user.status', 'user.role', 'user.ai_toggle', 'session.revoke', 'session.revoke_others', 'invitation.create', 'invitation.revoke', 'pat.create', 'pat.delete', 'webhook.save',
  // Round68：注册方式与审核
  'registration.policy', 'registration.apply', 'registration.approve', 'registration.reject'];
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

/* ---------------- 视图切换与启动 ---------------- */
function switchView(v) {
  $$('.ac-nav-it').forEach(b => b.classList.toggle('on', b.dataset.view === v));
  $('#viewUsers').hidden = v !== 'users';
  $('#viewInvites').hidden = v !== 'invites';
  $('#viewAudit').hidden = v !== 'audit';
  if (v === 'invites') loadInvites();
  if (v === 'audit') loadAudit(true);
  // Round68：「注册」栏（admin-registration.js）。本文件早已超过单文件 300 行上限，这里只留一句转交
  $('#viewRegister').hidden = v !== 'register';
  if (typeof regViewEnter === 'function') regViewEnter(v);
}

async function boot() {
  $$('.ac-nav-it').forEach(b => b.onclick = () => switchView(b.dataset.view));
  $('#uSearch').addEventListener('input', renderUsers);
  $('#uRole').addEventListener('change', renderUsers);
  $('#uStatus').addEventListener('change', renderUsers);
  $('#aAction').innerHTML = '<option value="">动作：全部</option>' + AUDIT_ACTIONS.map(a => '<option>' + a + '</option>').join('');
  $('#aAction').addEventListener('change', () => loadAudit(true));
  $('#aTarget').addEventListener('change', () => loadAudit(true));
  $('#btnAuditMore').addEventListener('click', () => loadAudit(false));
  $('#btnNewInvite').addEventListener('click', newInvite);
  $('#btnNewInvite2').addEventListener('click', newInvite);
  $('#btnNewUser').addEventListener('click', async () => {
    const name = await promptDlg({ title: '新建用户', label: '用户名', confirmText: '下一步' });
    if (!name || !name.trim()) return;
    const pass = await promptDlg({ title: '设置密码', info: '「' + name.trim() + '」的初始密码（≥8 位，请线下转告）。', label: '初始密码', confirmText: '创建', password: true });
    if (!pass) return;
    try { await afetch('/api/auth/register', { method: 'POST', body: { name: name.trim(), pass: pass } }); toast('已创建'); await loadUsers(); }
    catch (e) { toast(e.message || '创建失败'); }
  });
  $('#uRows').addEventListener('click', e => {
    const btn = e.target.closest ? e.target.closest('button[data-a]') : null;
    if (!btn) return;
    const tr = btn.closest('tr');
    const u = USERS.find(x => x.id === tr.dataset.id);
    if (u) userAction(u, btn.dataset.a);
  });
  $('#iRows').addEventListener('click', async e => {
    const btn = e.target.closest ? e.target.closest('button[data-a]') : null;
    if (!btn) return;
    if (btn.dataset.a === 'copy') {
      const ok = await copyText(location.origin + '/index.html?invite=' + btn.dataset.t);
      toast(ok ? '已复制邀请链接' : '复制失败，请手动复制');
    } else if (btn.dataset.a === 'rev') {
      if (await confirmDlg({ title: '撤销该邀请链接？', message: '链接立即失效，未注册的受邀人需重新邀请。', confirmText: '撤销' })) {
        try { await afetch('/api/invitations/' + encodeURIComponent(btn.dataset.id), { method: 'DELETE' }); toast('已撤销'); await loadInvites(); }
        catch (err) { toast(err.message || '撤销失败'); }
      }
    }
  });

  try {
    const me = await afetch('/api/me');
    ME = me.user;
    if (!ME || ME.role !== 'admin') { $('#gateNoAuth').hidden = false; return; }
    $('#whoami').textContent = displayNameOf(ME) + '（管理员）';
    await loadUsers();
    if (typeof regBoot === 'function') regBoot();   // Round68：「注册」栏的绑定与首次读取
  } catch (e) {
    $('#gateNoAuth').hidden = false;
  }
}
boot();
