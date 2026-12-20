/* R7 二期：设置中心「关于与更新」Tab（设计稿 design/round21-update-ui.html）。
 * 检查走后端 /api/update/check——ed25519 验签在服务端（docs/updates-json.md §五：
 * 前端以后端下发结果为准），前端只渲染结果并给出各端下载引导。
 * 交互约定：切到本 Tab 时若距上次检查超过 24h 自动静默检查一次；其余全部由用户显式点击。 */
'use strict';

const UPD_LAST_CHECK_KEY = 'jianji.updLastCheck';   // localStorage：上次检查完成的时间戳
const UPD_AUTO_INSTALL_KEY = 'jianji.updAutoInstall'; // 自动升级开关（设备级偏好）
const UPD_AUTO_INTERVAL = 24 * 60 * 60 * 1000;      // 每天至多自动检查一次
const UPD_RELEASES_URL = 'https://github.com/kynnzhou/jianji-release/releases';

function updAutoInstallEnabled() {
  try { return localStorage.getItem(UPD_AUTO_INSTALL_KEY) === '1'; } catch (_) { return false; }
}

function updSetAutoInstall(on) {
  try { localStorage.setItem(UPD_AUTO_INSTALL_KEY, on ? '1' : '0'); } catch (_) { /* 隐私模式 */ }
}

function updFmtSize(n) {
  if (!Number.isFinite(n) || n <= 0) return '';
  if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB';
  if (n >= 1024) return (n / 1024).toFixed(0) + ' KB';
  return n + ' B';
}

function updSetBadge(kind, text) {
  const b = $('#updBadge');
  if (!b) return;
  b.hidden = !kind;
  b.className = 'upd-badge' + (kind ? ' ' + kind : '');
  b.textContent = text || '';
}

function updEsc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function updViewer() {
  return typeof currentUser !== 'undefined' && currentUser ? `${currentUser.id}:${currentUser.role}` : '';
}

/* 按检查结果渲染卡片主体（状态三态：可更新 / 已是最新 / 检查失败） */
function updRender(r) {
  $('#updCurVer').textContent = r.current || '—';
  const body = $('#updBody');
  if (!body) return;
  const delivery = updDelivery(r);
  const installer = delivery === 'windows_setup' || delivery === 'fnos_fpk';
  const hint = $('#updVerifyHint');
  if (hint) hint.hidden = !installer;
  body.dataset.viewer = updViewer();

  if (!r.ok) {
    updSetBadge('err', '检查失败');
    body.innerHTML =
      '<div class="modal-info" style="color:#c0392b">网络错误：' + updEsc(r.error || '未知错误') + '</div>' +
      '<div class="upd-dl-list" style="margin-top:6px">手动检查新版本：<a href="' + UPD_RELEASES_URL + '" target="_blank" rel="noopener noreferrer">' + UPD_RELEASES_URL + '</a></div>';
    return;
  }

  // 商店渠道（Round58）：更新由飞牛应用中心托管（后端 store 渠道不查公开清单），
  // 软件内不给下载/自动升级入口，只给「去应用中心」的角色分视角指引。
  if (delivery === 'store') {
    const canManage = typeof currentUser !== 'undefined' && !!currentUser && currentUser.role === 'admin';
    updSetBadge('', '');
    body.innerHTML = updStoreHint(canManage, r.current);
    return;
  }
  const files = r.files || {};
  if (r.updateAvailable) {
    updSetBadge('avail', r.latest + ' 可更新');
    const notes = String(r.notes || '').trim();
    // 2026-11 安全专项自查 #6：让服务器代下载安装包 / 拉起安装程序仅限管理员（后端已拦 403）。
    // 普通成员仍能看到新版本说明，但不给下载与自动升级入口——按钮点了也只会失败。
    const canManage = typeof currentUser !== 'undefined' && !!currentUser && currentUser.role === 'admin';
    const description = '<div style="font-size:13px;line-height:1.7;white-space:pre-line">' + updEsc(notes) + '</div>';
    const date = '<div class="upd-dl-list" style="margin-top:4px">发布于 ' + updEsc((r.publishedAt || '').replace('T', ' ').replace('Z', ''));
    if (!installer) {
      body.innerHTML = description + updDeployHint(delivery, canManage, r) + date + '</div>';
      updBindCopy(body);
      if (typeof updRenderSafetyNote === 'function') updRenderSafetyNote(body, delivery);
      if (typeof updBindApplyCard === 'function') updBindApplyCard(body, r);
      return;
    }
    const autoKey = updAutoKey(delivery, files, canManage);
    const hasWin = !!(files.windows_setup && (files.windows_setup.urls || []).length);
    const hasFpk = !!(files.fnos_fpk && (files.fnos_fpk.urls || []).length);
    const primaryKey = autoKey || (hasWin ? 'windows_setup' : 'fnos_fpk');
    // L2 半自动：服务器代下载（走验签清单源+SHA-256 校验），就绪后从本服务器取包
    const autoRows = !canManage ? '' :
      (hasWin ? '<button class="ghost-btn' + (primaryKey === 'windows_setup' ? ' primary' : '') + '" data-upd-key="windows_setup"><svg class="ic"><use href="#i-cloud"/></svg>下载 Windows 安装包</button>' : '') +
      (hasFpk ? '<button class="ghost-btn' + (primaryKey === 'fnos_fpk' ? ' primary' : '') + '" data-upd-key="fnos_fpk"><svg class="ic"><use href="#i-cloud"/></svg>下载飞牛 FPK</button>' : '');
    const autoSwitch = !autoKey ? '' :
      '<div style="display:flex;align-items:center;gap:8px;margin-top:10px">' +
      '<label style="display:flex;align-items:center;gap:6px;font-size:12px;cursor:pointer">' +
      '<input type="checkbox" id="updAutoInstallChk"' + (updAutoInstallEnabled() ? ' checked' : '') + '>自动升级（发现新版本后自动下载，完成后提示安装）</label></div>';
    // Round30：直连下载列表整体下线（用户拍板）——各端说明归位：FPK 看就绪文件核心卡、
    // Windows 看就绪态提示、安卓看应用内升级界面；失败退路改指 GitHub 发布页
    body.innerHTML = description +
      ((autoRows) ? '<div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap">' + autoRows + '</div>' : '') +
      autoSwitch +
      (canManage ? '' :
        '<div class="modal-info" style="margin-top:10px">有新版本可用。升级由管理员在「设置 → 关于与更新」里下载安装，装完后所有人都会用到新版本。</div>') +
      '<div id="updSrvDl" class="modal-info" style="margin-top:8px" hidden></div>' +
      date + ' · 全部下载均经 SHA-256 校验（清单已验签）</div>';
    if (typeof updRenderSafetyNote === 'function') updRenderSafetyNote(body, delivery);
    body.querySelectorAll('[data-upd-key]').forEach(btn => {
      // key 取自按钮 data 属性——1.0.17~1.0.20 误引了上方 .map(key=>) 的形参名，
      // 作用域里不存在该变量，点击即 ReferenceError 静默失败（两个下载按钮全死）
      btn.addEventListener('click', () => updServerDownload(btn.dataset.updKey, btn));
    });
    const autoChk = $('#updAutoInstallChk');
    if (!autoChk) return;
    const attempt = `${updViewer()}:${r.latest}:${autoKey}`;
    function startAuto() {
      if (!autoKey || !autoChk.checked || !autoChk.isConnected || body.dataset.viewer !== updViewer()) return;
      if (body.dataset.autoRan === attempt) return;
      body.dataset.autoRan = attempt;
      updServerDownload(autoKey, null);
    }
    autoChk.addEventListener('change', () => {
      updSetAutoInstall(autoChk.checked);
      if (!autoChk.checked) delete body.dataset.autoRan;
      else startAuto();
    });
    startAuto();
    return;
  }

  updSetBadge('latest', '已是最新');
  body.innerHTML = '<div class="modal-info">当前已是最新版本。</div>';
}

/* L2：服务器代下载（key 白名单在服务端强制）。轮询进度；就绪给出取包链接与各端指引。 */
async function updServerDownload(key, btn) {
  const box = $('#updSrvDl');
  if (!box) return;
  const names = { windows_setup: 'Windows 安装包', fnos_fpk: '飞牛 FPK', android_apk: '安卓 APK', android_aab: '安卓 AAB' };
  box.hidden = false;
  box.textContent = key === 'fnos_fpk'
    ? '服务器正在替你从发布源下载升级包（' + (names[key] || key) + '）…完成后你还需要把它保存到这台电脑，再上传到飞牛应用中心。'
    : '正在通知服务器下载（' + (names[key] || key) + '）…';
  if (btn) btn.disabled = true;
  try {
    await apiFetch('/api/update/download', { method: 'POST', body: { key } });
  } catch (e) {
    box.textContent = '下载触发失败：' + ((e && e.message) || '未知错误');
    if (btn) btn.disabled = false;
    return;
  }
  const started = Date.now();
  while (Date.now() - started < 10 * 60 * 1000) {
    await new Promise(res => setTimeout(res, 2000));
    let st;
    try {
      st = await apiFetch('/api/update/download/status');
    } catch (e) {
      box.textContent = '进度查询失败：' + ((e && e.message) || '未知错误');
      if (btn) btn.disabled = false;
      return;
    }
    if (st.state === 'ready') {
      const fname = updEsc(st.file ? st.file.replace(/\\/g, '/').split('/').pop() : '安装包');
      const badge = '<span class="upd-ok-tag">✓ 完整性已校验</span>';
      if (key === 'fnos_fpk') {
        // Round30：文件核心卡——真痛点是「文件在哪」（平台限制：应用中心只认本机文件上传，
        // 包必须先落到这台电脑的「下载」文件夹，再从同一台电脑上传）
        const size = st.total ? '<span class="upd-file-size">' + updFmtSize(st.total) + '</span>' : '';
        box.innerHTML =
          '<b>升级包已在服务器下载并校验</b>' + badge +
          '<a class="upd-ready-file" href="/api/update/download/file" download="' + fname + '">' +
            '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12M6 11l6 6 6-6"/><path d="M4 21h16"/></svg>' +
            '<span class="upd-file-name">' + fname + '</span>' + size + '</a>' +
          '<div class="upd-ready-hint">点上面的文件名，浏览器会把它保存到<b>这台电脑</b>的「下载」文件夹。</div>' +
          '<div class="upd-ready-step"><b>1</b><span>在这台电脑上点上面的文件名，等浏览器存完（「下载」文件夹里能看到它）。</span></div>' +
          '<div class="upd-ready-step"><b>2</b><span>还是在这台电脑上打开飞牛「应用中心」→ 左下角「手动安装」→ 选存储空间 → 点「<b>从电脑上传</b>」选刚下载的这个文件。</span></div>' +
          '<div class="upd-ready-note">升级期间简记服务中断几分钟，笔记数据保留。文件在哪台电脑下载，就用哪台电脑上传，别中途换设备。</div>' +
          // Round36 复核修正：升级后飞牛桌面图标可能短暂显示旧端口——数据已自动纠正，
          // 只是桌面页不会自己重拉；一句兜底提示把「像故障」变成「已知的显示延迟」
          '<div class="upd-ready-note">装完后若桌面图标仍指向旧端口，刷新一下网页桌面（F5）即可——端口已自动改好，只是桌面显示没更新。</div>';
      } else {
        const installBtn = key === 'windows_setup'
          ? '<button class="ghost-btn primary" id="btnUpdInstall"><svg class="ic"><use href="#i-cloud"/></svg>立即安装</button> '
          : '';
        box.innerHTML = '<b>下载完成，完整性已校验。</b>' + installBtn +
          '<a href="/api/update/download/file">' + fname + '</a>' +
          '（浏览器直接下载到本地）' +
          (key === 'windows_setup' ? '；或下载后<b>双击运行</b>覆盖安装（数据保留）。' : '');
      }
      const ib = $('#btnUpdInstall');
      if (ib) ib.addEventListener('click', () => updInstallWindows(ib));
      if (btn) btn.disabled = false;
      return;
    }
    if (st.state === 'error') {
      box.innerHTML = '服务器下载失败：' + updEsc(st.error || '未知错误') +
        '（可稍后重试，或到 <a href="' + UPD_RELEASES_URL + '" target="_blank" rel="noopener noreferrer">发布页</a> 手动下载）';
      if (btn) btn.disabled = false;
      return;
    }
    const mb = (st.received || 0) / 1024 / 1024;
    box.textContent = '服务器下载中（' + (st.source || '') + '）… 已接收 ' + mb.toFixed(1) + ' MB —— 可离开此页面，下载在服务器上继续。';
  }
  box.innerHTML = '服务器下载超时（10 分钟）。可稍后重试，或到 <a href="' + UPD_RELEASES_URL + '" target="_blank" rel="noopener noreferrer">发布页</a> 手动下载。';
  if (btn) btn.disabled = false;
}

/* Windows 一键安装：拉起已就绪的 Setup（用户上下文弹一次 UAC；服务上下文返回路径指引）。 */
async function updInstallWindows(btn) {
  const box = $('#updSrvDl');
  if (!box) return;
  if (btn) btn.disabled = true;
  box.textContent = '正在启动安装程序…';
  try {
    const r = await apiFetch('/api/update/install', { method: 'POST', body: {} });
    box.innerHTML = updEsc(r.msg || '完成') +
      (r.file ? '：<code>' + updEsc(r.file) + '</code>（双击运行即可）' : '');
  } catch (e) {
    box.textContent = '安装触发失败：' + ((e && e.message) || '未知错误') + '（可手动下载后双击安装）';
  }
  if (btn) btn.disabled = false;
}

let updRequest = 0;
async function updCheck(force) {
  const request = ++updRequest;
  const viewer = updViewer();
  const btn = $('#btnUpdCheck');
  const body = $('#updBody');
  if (btn) { btn.disabled = true; btn.textContent = '检查中…'; }
  if (body && body.dataset.viewer !== viewer) {
    updSetBadge('', '');
    body.innerHTML = '<div class="modal-info">检查中…</div>';
  }
  try {
    const r = await apiFetch('/api/update/check' + (force ? '?force=true' : ''));
    if (request !== updRequest || viewer !== updViewer()) return;
    updRender(r);
    // 后端 checkedAt 是秒（time.time()），localStorage 统一存毫秒（1.0.20 实测按 ms 渲染出 1970）
    try { localStorage.setItem(UPD_LAST_CHECK_KEY, String(r.checkedAt ? r.checkedAt * 1000 : Date.now())); } catch (_) { /* 隐私模式等 */ }
    updRenderLastCheck();
  } catch (e) {
    if (request === updRequest && viewer === updViewer()) {
      updRender({ ok: false, error: (e && e.message) || '请求失败', current: $('#updCurVer').textContent });
    }
  } finally {
    if (btn && request === updRequest) { btn.disabled = false; btn.innerHTML = '<svg class="ic"><use href="#i-sync"/></svg>检查更新'; }
  }
}

function updRenderLastCheck() {
  const el = $('#updLastCheck');
  if (!el) return;
  let ts = 0;
  try { ts = Number(localStorage.getItem(UPD_LAST_CHECK_KEY)) || 0; } catch (_) { /* 隐私模式 */ }
  el.textContent = ts ? '上次检查：' + new Date(ts).toLocaleString() : '上次检查：—';
}

/* 切到「关于与更新」Tab 时调用：>24h 未检查则静默自动检查一次 */
function updOnTabShown() {
  updRenderLastCheck();
  let last = 0;
  try { last = Number(localStorage.getItem(UPD_LAST_CHECK_KEY)) || 0; } catch (_) { /* 隐私模式 */ }
  // 静默检查只记了时间。首次打开和换账号时也要取回结果，服务端会复用缓存。
  if ($('#updBody')?.dataset.viewer !== updViewer() || !last || Date.now() - last > UPD_AUTO_INTERVAL) return updCheck(false);
}

/* 启动静默检查：页面就绪 30 秒后跑一次（每天至多一次），不弹任何界面，
 * 结果仅写入 localStorage 供 Tab 首次展示「上次检查」。 */
const updBtn = document.getElementById('btnUpdCheck');
if (updBtn) updBtn.addEventListener('click', () => updCheck(true));

setTimeout(() => {
  let last = 0;
  try { last = Number(localStorage.getItem(UPD_LAST_CHECK_KEY)) || 0; } catch (_) { /* 隐私模式 */ }
  if (!last || Date.now() - last > UPD_AUTO_INTERVAL) {
    apiFetch('/api/update/check').then(r => {
      // 同 updCheck：后端秒 → 存毫秒
      try { localStorage.setItem(UPD_LAST_CHECK_KEY, String(r.checkedAt ? r.checkedAt * 1000 : Date.now())); } catch (_) { /* 隐私模式 */ }
    }).catch(() => { /* 静默：启动检查失败不打扰用户，Tab 内手动检查仍可用 */ });
  }
}, 30000);
