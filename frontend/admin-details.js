/* 管理台：确认表单、成员详情与邀请操作。列表由 web/admin 接管。 */
'use strict';

/* ---------------- 通用弹窗 ---------------- */
function promptDlg({ title, info, label, value = '', confirmText = '确定', danger = false, password = false, multiline = false }) {
  return JianjiAdmin.dialog({ title, message: info,
    inputs: [{ label, value, type: multiline ? 'textarea' : password ? 'password' : 'text' }],
    actions: [{text: '取消', cancel: true}, {text: confirmText, danger, primary: !danger}],
  }, true).then(values => values === null ? null : values[0]);
}
function confirmDlg({ title, message, confirmText = '确定', danger = true }) {
  return JianjiAdmin.dialog({ title, message,
    actions: [{text: '取消', cancel: true}, {text: confirmText, danger, primary: !danger}],
  }, true).then(v => v === true);
}
function deleteFlow(u) {
  const dests = adminUI.users().filter(x => x.id !== u.id && (x.status || 'active') === 'active');
  JianjiAdmin.deleteUser(u, dests, async dest => {
    const q = dest === null ? '?mode=purge' : '?mode=transfer&transfer_to=' + encodeURIComponent(dest);
    await afetch('/api/users/' + encodeURIComponent(u.id) + q, { method: 'DELETE' });
    toast('已删除用户 ' + u.name); loadUsers();
  });
}
function detailDrawer(u) {
  const id = encodeURIComponent(u.id);
  const path = '/api/users/' + id;
  const sessions = async () => (await afetch(path + '/sessions')).items || [];
  JianjiAdmin.drawer(u, displayNameOf(u), fmtDate(u.createdAt), {
    when: fmtWhen, sessions,
    audit: async () => (await afetch('/api/audit?target=' + id + '&limit=20')).items || [],
    async save(limit) {
      await afetch(path, {method:'PUT', body:{aiDailyLimit:limit}});
      u.aiDailyLimit = limit;
      loadUsers();
      return limit == null ? '已恢复跟随全局' : (limit === 0 ? '已设为不限' : '已设为每日 ' + limit + ' 次');
    },
    async revoke(device) {
      const targets = device ? [device] : (await sessions()).filter(s => s.sid);
      if (!targets.length) return '该账号当前没有在线会话';
      let failed = 0;
      for (const s of targets) {
        if (!adminUI) throw new Error('请重新登录');
        try { await afetch('/api/sessions/' + encodeURIComponent(s.sid), {method:'DELETE'}); }
        catch (e) { if (device || !adminUI) throw e; failed++; }
      }
      if (device) return '已踢出';
      return failed ? `下线未完成：${targets.length} 个会话中 ${failed} 个失败，请重试` : `已下线其 ${targets.length} 个会话`;
    },
  });
}

/* ---------------- 邀请视图 ---------------- */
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
  await adminUI?.loadInvites();
}

async function copyInvite(token) {
  const ok = await copyText(location.origin + '/index.html?invite=' + token);
  toast(ok ? '已复制邀请链接' : '复制失败，请手动复制');
}

async function revokeInvite(id) {
  if (!await confirmDlg({ title: '撤销该邀请链接？', message: '链接立即失效，未注册的受邀人需重新邀请。', confirmText: '撤销' })) return;
  try {
    await afetch('/api/invitations/' + encodeURIComponent(id), { method: 'DELETE' });
    toast('已撤销');
    await adminUI?.loadInvites();
  } catch (e) { toast(e.message || '撤销失败'); }
}
