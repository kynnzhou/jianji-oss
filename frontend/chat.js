/* =========================================================================
 * 简记 · chat.js
 * AI 问答（阶段一 2026-09-11 改为服务端代理）：SSE 流式 + 多轮上下文 + 服务端 FTS 检索
 *
 * 旧实现（前端直连 DeepSeek + transformers.js 本地嵌入）已整体移除：
 *   · API Key 统一存服务端 config.yaml（ai 段，仅 admin 可配），浏览器不再保管任何 Key；
 *   · 检索改走服务端 FTS5（/api/ai/chat 内部完成），不再下载 30-40MB 嵌入模型；
 *   · 回答改为流式输出（打字机效果），并支持多轮追问（自动带最近 10 轮上下文）。
 * ⚠️ 这些文件是普通 <script>（非 ES module），共享同一个全局作用域，
 *    **加载顺序有依赖**，唯一权威顺序见 index.html 的 <script> 序列。
 * ========================================================================= */
'use strict';

const CHAT_CFG_KEY = 'jianji.chat.config';
const CHAT_HISTORY_KEY = 'jianji.chat.history';
// 可选对话模型（与 index.html #setModel 的 option 保持一致；历史配置里的旧模型名会被归一到默认值）
const CHAT_MODELS = ['deepseek-chat', 'deepseek-reasoner'];

let chatConfig = loadChatConfig();   // 现在只有 { model }；旧配置里的 apiKey 会被安全清掉
let chatMessages = loadChatHistory();
let chatBusy = false;
let chatAbortController = null;
let chatRequestEpoch = 0;
let aiServerConfigured = null; // null=未知；登录后由 loadAiServerConfig() 刷新
let currentConvId = null;      // 阶段三：当前服务端会话 id（null = 下次提问自动新建）
let convLoadSeq = 0;           // 会话加载序号：迟到响应不得覆盖后来选定的会话（仿 serverSearchSeq）

/* Round31 W2：当前笔记上下文 chip（默认开；关 = 全库检索同旧行为） */
let chatCtxOn = true;

/* ---------- 服务端配置状态（登录后调用；admin 在设置弹窗里可改） ---------- */
async function loadAiServerConfig() {
  const request = loadAiServerConfig.request = Symbol();
  try {
    const d = await apiFetch('/api/ai/config');
    if (request !== loadAiServerConfig.request) return;
    aiServerConfigured = !!d.configured;
    renderAiSettingsMeta(d);
  } catch (e) {
    if (request !== loadAiServerConfig.request) return;
    aiServerConfigured = null; // 不可达/未登录：状态行维持默认文案
    renderAiSettingsMeta(null);
  }
  applyAiEntryState(); // 速赢批 A3：AI 入口未配置联动（ai-entry.js 唯一驱动点）
  setChatStatus();
  loadAiModels(); // Round44：问答栏模型切换器数据源（失败静默隐藏，不拦配置加载）
}

/* ---------- 设置面板（普通用户：状态+模型；admin：另可配服务端 Key） ---------- */
function renderAiSettingsMeta(d) {
  const status = $('#aiCfgStatus');
  const admin = $('#aiAdminSection');
  const mic = $('#qcMic');
  if (mic) {
    mic.dataset.voiceState = d ? (d.audioConfigured ? 'ready' : 'needs-setup') : 'unknown';
    mic.dataset.canConfigure = d && d.canEdit ? 'true' : 'false';
    mic.title = !d ? '语音速记：点击检查服务状态'
      : d.audioConfigured ? '语音速记：点击开始录音，再点结束并转文字'
      : d.canEdit ? '语音速记未配置：点击打开 AI 设置' : '语音速记未配置：请联系管理员';
  }
  if (!status) return;
  if (typeof renderAiAdminLimits === 'function') renderAiAdminLimits(d && d.canEdit ? d : null); // Round50：个人 AI 服务限制卡
  if (!d) {
    status.className = 'modal-info';
    status.textContent = 'AI 服务状态读取失败（后端不可达或未登录）';
    return;
  }
  status.className = d.configured ? 'ai-cfg-ok' : 'modal-info';
  // Round44-2：展示「实际生效」的模型——用户切换器优先；管理员没配默认模型时
  // 如实说「默认模型」，不把内置兜底字面量（deepseek-chat）当配置亮出来
  const effectiveModel = (typeof aiSessionModel === 'string' && aiSessionModel)
    ? aiSessionModel
    : (d.modelIsDefault ? '默认模型' : (d.model || '默认模型'));
  status.textContent = d.configured
    ? '✓ 服务端已接入（' + effectiveModel + '）· 流式已启用' + (d.apiKeyMasked ? ' · Key ' + d.apiKeyMasked : '')
    : '⚠ 管理员尚未配置 AI 服务，暂时无法提问';
  if (admin) {
    admin.hidden = !d.canEdit;
    if (d.canEdit) {
      const url = $('#aiBaseUrl');
      const key = $('#aiApiKey');
      const rmodel = $('#aiReasonerModel');
      const aurl = $('#aiAudioBaseUrl');
      const akey = $('#aiAudioKey');
      const amodel = $('#aiAudioModel');
      const vurl = $('#aiVisionBaseUrl');
      const vkey = $('#aiVisionKey');
      const vmodel = $('#aiVisionModel');
      if (url) url.value = d.baseUrl || '';
      if (key) {
        key.value = '';            // 安全起见不回填，留空 = 不修改
        // 占位文案随状态：已配置显掩码；未配置明说必填（不再一律「留空表示不修改」）
        key.placeholder = d.apiKeyMasked
          ? '已配置（' + d.apiKeyMasked + '）；留空 = 不修改'
          : '未配置，请填入 AI 服务的 API Key（必填）';
      }
      if (rmodel) rmodel.value = d.reasonerModel || '';
      const proto = $('#aiProtocol');
      if (proto) proto.value = (d.protocol === 'anthropic') ? 'anthropic' : 'openai';
      const dmodel = $('#aiModel');
      // Round51：回填「全员共用的默认模型」。不能用 d.model——那是本人生效模型，管理员自己配了
      // 个人服务时就是个人模型名，回填后随保存原样提交会把个人模型名写进共享配置。
      if (dmodel) dmodel.value = d.defaultModel || '';
      const limit = $('#aiDailyLimit');
      if (limit) limit.value = d.dailyLimit != null ? d.dailyLimit : 100;
      const maxTok = $('#aiMaxTokens');
      if (maxTok) maxTok.value = d.maxTokens != null ? d.maxTokens : 8192;
      if (aurl) aurl.placeholder = d.audioConfigured
        ? '已配置（' + (d.audioModel || '') + '）；留空 = 不修改'
        : aurl.placeholder;
      if (amodel) amodel.value = d.audioModel || '';
      if (akey) {
        akey.value = '';
        akey.placeholder = d.audioConfigured ? '已配置；留空 = 不修改' : '未配置，请填入 Key';
      }
      if (vurl) vurl.placeholder = d.visionConfigured ? '已配置；留空 = 不修改' : vurl.placeholder;
      if (vmodel) vmodel.value = d.visionModel || '';
      if (vkey) {
        vkey.value = '';
        vkey.placeholder = d.visionConfigured ? '已配置；留空 = 不修改' : '未配置，请填入 Key';
      }
      const eurl = $('#aiEmbBaseUrl');
      const emodel = $('#aiEmbModel');
      const ekey = $('#aiEmbKey');
      if (eurl) eurl.placeholder = d.embeddingConfigured ? '已配置（' + (d.embeddingModel || '') + '）；留空 = 不修改' : eurl.placeholder;
      if (emodel) emodel.value = d.embeddingModel || '';
      if (ekey) {
        ekey.value = '';
        ekey.placeholder = d.embeddingConfigured ? '已配置；留空 = 不修改' : '未配置，请填入 Key';
      }
      const rb = $('#btnEmbRebuild');
      if (rb) rb.hidden = !d.embeddingConfigured;
      // 效率批：AI 自动周报回显
      const wkEnable = $('#aiWeeklyEnable');
      const wkDay = $('#aiWeeklyDay');
      const wkHour = $('#aiWeeklyHour');
      if (wkEnable) wkEnable.checked = !!d.weeklyReportEnabled;
      if (wkDay) wkDay.value = String(d.weeklyReportDay != null ? d.weeklyReportDay : 0);
      if (wkHour) wkHour.value = d.weeklyReportHour != null ? d.weeklyReportHour : 8;
      loadEmbStatus();
    }
  }
}

// 第四批：语义向量状态行 + 重建（Round63 起实现在 ai-embeddings.js，含轮询进度、安全错误与数据去向）

function openChatSettings() {
  openAccountCenter('ai');
}

// 阶段2：保存时 AI 助手（自动摘要 + 标签模式）+ 用量展示（Round42：今日/本月 + 近 14 天迷你柱状）
async function loadAiPrefs() {
  const sw = $('#aiAutoSummary');
  const mode = $('#aiTagMode');
  const usage = $('#aiUsageLine');
  if (!sw) return;
  const request = loadAiPrefs.request = Symbol();
  try {
    const d = await apiFetch('/api/ai/prefs');
    if (request !== loadAiPrefs.request) return;
    sw.checked = !!d.autoSummary;
    if (mode) mode.value = d.autoTagMode || 'suggest';
    if (typeof renderAiInstructions === 'function') renderAiInstructions(d); // Round51：个人 AI 指令（ai-instructions.js）
    if (usage) {
      usage.textContent = d.dailyLimit > 0
        ? '今日已用 ' + d.usedToday + ' / ' + d.dailyLimit + ' 次 AI 调用'
        : '今日已用 ' + d.usedToday + ' 次 AI 调用（未设限额）';
      // Round42：近 14 天迷你柱状 + 本月合计（失败不碍主行，静默留文本态）
      apiFetch('/api/ai/usage?days=14').then((u) => {
        if (request !== loadAiPrefs.request || !u.ok || !usage.isConnected) return;
        const max = Math.max(1, ...u.days.map(x => x.count));
        const bars = u.days.map(x =>
          '<span class="ai-spark-bar' + (x.count ? ' has' : '') + '" style="height:' +
          Math.max(2, Math.round(x.count / max * 16)) + 'px" title="' + x.day + '：' + x.count + ' 次"></span>').join('');
        usage.innerHTML = usage.textContent + '<span class="ai-spark" aria-hidden="true">' + bars + '</span>' +
          '<span class="ai-spark-sum">本月 ' + u.monthTotal + ' 次</span>';
      }).catch(() => {});
    }
    const btn = $('#btnSaveSettings');
    if (btn) btn.disabled = false; // 读取成功后恢复保存钮
  } catch (e) {
    if (request !== loadAiPrefs.request) return;
    // 红线⑩：读到的是控件默认值 ≠ 服务端值，此时保存会覆盖服务端设置——必须禁钮并说明
    const btn = $('#btnSaveSettings');
    if (btn) btn.disabled = true;
    toast('偏好读取失败，保存可能覆盖服务端设置：' + (e.message || '网络异常'));
  }
}

function closeChatSettings() {
  $('#userManageModal').hidden = true;
}

async function saveChatSettings() {
  // Round44-2：模型选择已收口到 ai-models.js（#setModel change 即时持久化），此处不再写 chatConfig.model

  // admin 字段：只在填写了内容时才提交（apiKey 留空 = 不修改现有 Key）
  const body = {};
  const url = $('#aiBaseUrl');
  const key = $('#aiApiKey');
  const rmodel = $('#aiReasonerModel');
  const adminSection = $('#aiAdminSection');
  const adminVisible = url && adminSection && !adminSection.hidden;
  if (adminVisible && url.value.trim()) body.baseUrl = url.value.trim();
  if (adminVisible && key.value.trim()) body.apiKey = key.value.trim();
  if (adminVisible && rmodel.value.trim()) body.reasonerModel = rmodel.value.trim();
  // 默认模型：填了才提交（留空 = 不修改现有配置）
  const dmodel = $('#aiModel');
  if (adminVisible && dmodel && dmodel.value.trim()) body.model = dmodel.value.trim();
  // 协议有确定值就随保存提交（Round48：openai/anthropic）
  const proto = $('#aiProtocol');
  if (adminVisible && proto && proto.value) body.protocol = proto.value;
  // 最大输出：有确定值就随保存提交；后端同样钳制 256-8192
  const maxTok = $('#aiMaxTokens');
  if (adminVisible && maxTok && maxTok.value.trim() !== '') {
    body.maxTokens = Math.max(256, Math.min(8192, Number(maxTok.value) || 8192));
  }
  // 每日上限有确定值就随保存提交（清空输入框 = 不修改）；后端同样钳制 0-100000
  const limit = $('#aiDailyLimit');
  if (adminVisible && limit && limit.value.trim() !== '') {
    body.dailyLimit = Math.max(0, Math.min(100000, Number(limit.value) || 0));
  }
  const aurl = $('#aiAudioBaseUrl');
  const akey = $('#aiAudioKey');
  const amodel = $('#aiAudioModel');
  if (adminVisible && aurl && aurl.value.trim()) body.audioBaseUrl = aurl.value.trim();
  if (adminVisible && akey && akey.value.trim()) body.audioApiKey = akey.value.trim();
  if (adminVisible && amodel && amodel.value.trim()) body.audioModel = amodel.value.trim();
  const vurl = $('#aiVisionBaseUrl');
  const vkey = $('#aiVisionKey');
  const vmodel = $('#aiVisionModel');
  if (adminVisible && vurl && vurl.value.trim()) body.visionBaseUrl = vurl.value.trim();
  if (adminVisible && vkey && vkey.value.trim()) body.visionApiKey = vkey.value.trim();
  if (adminVisible && vmodel && vmodel.value.trim()) body.visionModel = vmodel.value.trim();
  const eurl = $('#aiEmbBaseUrl');
  const ekey = $('#aiEmbKey');
  const emodel = $('#aiEmbModel');
  if (adminVisible && eurl && eurl.value.trim()) body.embeddingBaseUrl = eurl.value.trim();
  if (adminVisible && ekey && ekey.value.trim()) body.embeddingApiKey = ekey.value.trim();
  if (adminVisible && emodel && emodel.value.trim()) body.embeddingModel = emodel.value.trim();
  // 效率批：AI 自动周报（复选框有确定状态，始终随 admin 保存提交）
  const wkEnable = $('#aiWeeklyEnable');
  const wkDay = $('#aiWeeklyDay');
  const wkHour = $('#aiWeeklyHour');
  if (adminVisible && wkEnable) {
    body.weeklyReportEnabled = wkEnable.checked;
    if (wkDay) body.weeklyReportDay = Number(wkDay.value) || 0;
    if (wkHour && wkHour.value !== '') body.weeklyReportHour = Math.max(0, Math.min(23, Number(wkHour.value)));
  }
  // Round50：个人 AI 服务限制（管理员卡；没改动 / 没读到服务端值 → null，不产生无意义的写与审计）
  if (adminVisible && typeof collectAiAdminLimits === 'function') {
    const limits = collectAiAdminLimits();
    if (limits) Object.assign(body, limits);
  }

  const finish = async () => {
    await loadAiServerConfig();
    closeChatSettings();
    setChatStatus();
    toast('设置已保存');
  };
  // 阶段2：保存时 AI 助手偏好（所有用户可改自己的）
  const prefsBody = { autoSummary: $('#aiAutoSummary') ? $('#aiAutoSummary').checked : false,
                      autoTagMode: $('#aiTagMode') ? $('#aiTagMode').value : 'suggest' };
  try {
    if (typeof collectAiInstructions === 'function') { // Round51：个人 AI 指令（没改动返回 null；超限抛错走下方 toast）
      const ins = collectAiInstructions();
      if (ins) Object.assign(prefsBody, ins);
    }
    const writes = [apiFetch('/api/ai/prefs', { method: 'PUT', body: prefsBody })];
    // Round50：个人服务等管理员配置保存成功后再提交——「允许填服务器本机地址」开关要先生效，
    // 同一次保存里填的本机地址才过得了我方校验（并行提交时地址校验可能先于开关执行）
    const configSaved = Object.keys(body).length
      ? apiFetch('/api/ai/config', { method: 'PUT', body }) : null;
    if (configSaved) writes.push(configSaved);
    if (typeof collectAiPersonal === 'function') {
      const personalBody = collectAiPersonal(); // Round45：无改动返回 null；缺必填项抛错走下方 toast
      if (personalBody) {
        const savePersonal = () => apiFetch('/api/ai/personal', { method: 'PUT', body: personalBody });
        writes.push(configSaved ? configSaved.then(savePersonal) : savePersonal());
      }
    }
    await Promise.all(writes);
    await finish();
  } catch (e) {
    toast(e.message || 'AI 服务配置保存失败');
  }
}
