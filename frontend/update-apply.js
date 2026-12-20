/* =========================================================================
 * 简记 · update-apply.js —— Docker 部署「一键更新」前端（Round66，设计稿 round66-docker-oneclick-update.html）
 * 独立模块：update.js 已贴近 300 行上限。仅在服务端上报 applySupported（部署文件带
 * updater 服务）且管理员可见；点一下即触发，updater 侧车拉新镜像原地重建容器，失败自动回滚。
 * 重建期间本页请求会短暂失败，属预期——轮询 /api/health 等 appVersion 变化即成功；
 * 事实来源是共享状态文件（/api/update/apply/status），刷新页面回来也能恢复对应视图。
 * ========================================================================= */
'use strict';

const UPD_APPLY_POLL_MS = 2000;          // 轮询间隔（测试可用 UPD_APPLY_POLL_MS_OVERRIDE 覆盖）
const UPD_APPLY_MAX_MS = 12 * 60 * 1000; // 总超时：超时后如实提示「仍在后台更新」，不假装失败
let updApplyEpoch = 0;                   // 重渲染/重复点击时作废旧轮询

/* 一键更新卡（设计稿①）：安全卡槽位交给 update-safety.js 的 updRenderSafetyNote 填充，
 * details 折叠手动命令作退路（updBindCopy 按 data-upd-copy + [role=status] 复用绑定）。 */
function updApplyCardHtml(r) {
  const target = updEsc(r.latest);
  return '<div class="upd-deploy">' +
    '<div class="upd-deploy-head"><b>一键升级</b><span class="upd-deploy-kind">Docker 部署</span></div>' +
    '<div class="upd-deploy-lead">点下面的按钮，服务器会自动拉取已验签清单对应的 <code>' + target +
    '</code> 新镜像并原地重建容器；新容器未就绪会<b>自动回滚到当前版本</b>，数据与配置都在卷里不受影响。</div>' +
    '<div style="margin-top:10px"><button type="button" class="ghost-btn primary" data-upd-apply>⟳ 立即更新到 ' + target + '</button></div>' +
    '<div class="upd-apply-note">点一下就开始，无需二次确认；期间本页会显示进度，切换完成后页面自动恢复。</div>' +
    '<div id="updSafetySlot"></div>' +
    '<details class="manu"><summary>不用一键更新？展开手动升级命令</summary>' +
    '<div class="upd-cmd-row"><pre class="upd-cmd">' + updEsc(UPD_COMPOSE_COMMAND) + '</pre>' +
    '<button type="button" class="ghost-btn" data-upd-copy title="复制这两条升级命令"><svg class="ic"><use href="#i-copy"/></svg>复制升级命令</button></div>' +
    '<div class="modal-info" role="status"></div></details>' +
    '</div>';
}

/* 绑定按钮 + 恢复态：刷新页面回来时按共享状态文件呈现 对应视图（正在更新/已完成/失败）。 */
function updBindApplyCard(body, r) {
  const btn = body.querySelector('[data-upd-apply]');
  if (!btn) return;
  updApplyResume(body, r);
  btn.addEventListener('click', () => updApplyStart(body, r));
}

function _updApplyCard(body) {
  return body.querySelector('.upd-deploy');
}

/* 在 .upd-deploy 卡内就地切换视图（描述与安全说明保持在外面不动）。 */
function updApplyRender(body, html) {
  const card = _updApplyCard(body);
  if (!card) return null;
  card.innerHTML = html;
  return card;
}

function updApplyRenderRunning(body, target, detail) {
  updApplyRender(body,
    '<div class="upd-deploy-head"><b>一键升级</b><span class="upd-deploy-kind">Docker 部署</span></div>' +
    '<div class="upd-deploy-lead"><b>' + updEsc(detail || '正在拉取新镜像…') + '</b> 可离开此页面，更新在服务器上继续。</div>' +
    '<div class="upd-progress indet"><i></i></div>' +
    '<div class="upd-apply-note">接下来会自动重建容器（服务短暂中断），页面将自动恢复并显示新版本；失败会自动回滚当前版本并如实提示。</div>');
  const btn = body.querySelector('[data-upd-apply]');
  if (btn) btn.disabled = true;
}

function updApplyRenderDone(body, target) {
  updApplyRender(body,
    '<div class="upd-deploy-lead"><b>已更新到 ' + updEsc(target) + '</b><span class="upd-ok-tag">✓ 新容器已就绪</span></div>' +
    '<div class="upd-apply-note ok">刷新页面（或按 F5）即可使用新版本；每日备份容器也已同步更新。</div>');
}

function updApplyRenderFailed(body, target, detail, canRetry) {
  updApplyRender(body,
    '<div class="upd-deploy-lead"><b>更新失败，已自动回滚</b>——服务已恢复，数据未受影响。</div>' +
    '<div class="upd-apply-note warn">' + updEsc(detail || '原因未知') + '</div>' +
    (canRetry ? '<div style="margin-top:10px"><button type="button" class="ghost-btn primary" data-upd-apply>⟳ 重试更新到 ' + updEsc(target) + '</button></div>' : '') +
    // 失败时手动命令就是恢复路径：默认展开（初始卡的 details 仍默认折叠）
    '<details class="manu" open><summary>手动升级命令</summary>' +
    '<div class="upd-cmd-row"><pre class="upd-cmd">' + updEsc(UPD_COMPOSE_COMMAND) + '</pre>' +
    '<button type="button" class="ghost-btn" data-upd-copy title="复制这两条升级命令"><svg class="ic"><use href="#i-copy"/></svg>复制升级命令</button></div>' +
    '<div class="modal-info" role="status"></div></details>');
  const btn = body.querySelector('[data-upd-apply]');
  if (btn) btn.addEventListener('click', () => updApplyStart(body, { latest: target }));
  updBindCopy(body);
}

async function updApplyStart(body, r) {
  const target = r.latest;
  const epoch = ++updApplyEpoch;
  updApplyRenderRunning(body, target, '正在通知服务器…');
  try {
    await apiFetch('/api/update/apply', { method: 'POST', body: {} });
  } catch (e) {
    if (epoch === updApplyEpoch) updApplyRenderFailed(body, target, (e && e.message) || '通知失败', true);
    return;
  }
  updApplyRenderRunning(body, target, '正在拉取新镜像…');
  updApplyPoll(body, target, epoch);
}

/* 轮询：状态文件给文案，/api/health 的 appVersion 追上目标即成功（期间请求失败静默重试）。 */
async function updApplyPoll(body, target, epoch) {
  const started = Date.now();
  while (Date.now() - started < UPD_APPLY_MAX_MS) {
    await new Promise(res => setTimeout(res,
      (typeof window !== 'undefined' && window.UPD_APPLY_POLL_MS_OVERRIDE) || UPD_APPLY_POLL_MS));
    if (epoch !== updApplyEpoch) return;
    let st = null;
    try {
      st = await apiFetch('/api/update/apply/status');
    } catch (_) { /* 容器重建窗口：状态查询暂时失败属预期 */ }
    if (st && st.state === 'failed') {
      updApplyRenderFailed(body, target, st.detail || '原因未知', true);
      return;
    }
    let ver = '';
    try {
      ver = ((await apiFetch('/api/health')) || {}).appVersion || '';
    } catch (_) { /* 主容器切换窗口 */ }
    if (ver && ver === target) {
      updApplyRenderDone(body, target);
      const badge = document.querySelector('#updBadge');
      if (badge) { badge.hidden = false; badge.className = 'upd-badge latest'; badge.textContent = '已是最新'; }
      return;
    }
    const stage = st && st.stage === 'swap' ? '正在重建容器（服务短暂中断）…'
      : st && st.stage === 'swap-backup' ? '主容器已就绪，正在重建每日备份容器…' : '';
    if (stage) updApplyRenderRunning(body, target, stage);
  }
  updApplyRender(body,
    '<div class="upd-deploy-lead"><b>仍在后台更新——请稍后刷新本页确认结果。</b></div>' +
    '<div class="upd-apply-note">超过 12 分钟未见完成。若页面刷新后版本已变化即更新成功；未变化可重试或展开手动命令。</div>');
}

/* 恢复态：面板重渲染（含刷新页面后重开）时查一次状态，避免「更新在后台跑完了却没人知道」。 */
async function updApplyResume(body, r) {
  let st = null;
  try {
    st = await apiFetch('/api/update/apply/status');
  } catch (_) { return; }
  const fresh = st && (Date.now() / 1000 - (st.updatedAt || 0) < 24 * 3600);
  if (!fresh) return;
  if (st.state === 'running') {
    updApplyRenderRunning(body, r.latest, st.detail);
    updApplyPoll(body, r.latest, ++updApplyEpoch);
  } else if (st.state === 'done' && st.target && st.target !== r.current) {
    updApplyRenderDone(body, st.target);
  } else if (st.state === 'failed') {
    updApplyRenderFailed(body, r.latest, st.detail, true);
  }
}
