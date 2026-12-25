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

const AUDIT_ACTIONS = ['user.create', 'user.rename', 'user.reset_pass', 'user.delete', 'user.status', 'user.role', 'user.ai_toggle', 'session.revoke', 'session.revoke_others', 'invitation.create', 'invitation.revoke', 'pat.create', 'pat.delete', 'webhook.save',
  // Round68：注册方式与审核
  'registration.policy', 'registration.apply', 'registration.approve', 'registration.reject'];

let ME = null;
let USERS = [];
let invitesLastToken = '';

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
  acts.push('<button class="ri" data-a="detail" title="详情"><svg class="ic" aria-hidden="true"><use href="#i-eye"/></svg></button>');
  acts.push('<button class="ri" data-a="rename" title="改登录名"><svg class="ic" aria-hidden="true"><use href="#i-edit"/></svg></button>');
  acts.push('<button class="ri" data-a="display" title="改显示名"><svg class="ic" aria-hidden="true"><use href="#i-tag"/></svg></button>');
  if (!isSelf) {
    acts.push('<button class="ri" data-a="reset" title="重置密码"><svg class="ic" aria-hidden="true"><use href="#i-key"/></svg></button>');
    // Round36：按用户 AI 授权（管理员恒开通，行内不显示开关）
    acts.push((u.aiEnabled === false)
      ? '<button class="ri" data-a="ai-on" title="开通 AI"><svg class="ic" aria-hidden="true"><use href="#i-sparkles"/></svg></button>'
      : '<button class="ri" data-a="ai-off" title="停用 AI"><svg class="ic" aria-hidden="true"><use href="#i-sparkles-off"/></svg></button>');
    if (u.role !== 'admin') {
      acts.push('<button class="ri" data-a="promote" title="升为管理员"><svg class="ic" aria-hidden="true"><use href="#i-up"/></svg></button>');
      acts.push(disabled
        ? '<button class="ri" data-a="enable" title="' + USER_STATUS_TITLE.enable + '"><svg class="ic" aria-hidden="true"><use href="#i-play"/></svg></button>'
        : '<button class="ri" data-a="disable" title="' + USER_STATUS_TITLE.disable + '"><svg class="ic" aria-hidden="true"><use href="#i-pause"/></svg></button>');
      acts.push('<button class="ri dgr" data-a="del" title="删除"><svg class="ic" aria-hidden="true"><use href="#i-trash"/></svg></button>');
    } else if (adminCount() > 1) {
      acts.push('<button class="ri" data-a="demote" title="降为成员"><svg class="ic" aria-hidden="true"><use href="#i-down"/></svg></button>');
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

/* ---------------- 视图切换与启动 ---------------- */
function switchView(v) {
  $$('.ac-nav-it').forEach(b => b.classList.toggle('on', b.dataset.view === v));
  $('#viewUsers').hidden = v !== 'users';
  $('#viewInvites').hidden = v !== 'invites';
  $('#viewAudit').hidden = v !== 'audit';
  if (v === 'invites') loadInvites();
  if (v === 'audit') loadAudit(true);
  // Round68：「注册」栏（admin-registration.js）。由独立模块接管注册策略与待审核列表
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
