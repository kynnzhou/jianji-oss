/* =========================================================================
 * 简记 · ai-personal.js —— 个人 AI 服务（Round45：用户自带 Key）
 * 设置中心 AI 页的「个人 AI 服务」卡：跟随管理员 / 使用个人配置。
 * 服务端把问答/动手/改写/摘要/周报/转写整理的生效上游收口在 _chat_cfg_for——
 * 本卡只负责读写 /api/ai/personal 与界面态；语音/OCR/语义检索不受本卡影响。
 * Key 永不回传明文（只回掩码），保存语义与全局卡一致：留空 = 不修改。
 * 挂钩：acSwitchTab → loadAiSettingsTab()；saveChatSettings → collectAiPersonal()。
 * ========================================================================= */
'use strict';

let _aiPersonalLoaded = null; // 打开设置时的快照：只提交真正改过的字段（审计少留痕）

// 设置抽屉的所有入口共用一次表单回填；切换分类不覆盖未保存的输入。
let aiVisit = null;
function beginSettingsVisit() {
  aiVisit = null;
  _aiPersonalLoaded = null;
  loadAiPrefs.request = null;
  for (const el of document.querySelectorAll('#acAi input[type=password], #aiPersonalBaseUrl, #aiPersonalModel')) el.value = '';
  $('#aiPersonalMode').value = 'global';
  _syncAiPersonalFields();
}
async function loadAiSettingsTab() {
  if (aiVisit) return;
  const visit = aiVisit = Symbol();
  const panel = $('#acAi');
  panel.setAttribute('aria-busy', 'true');
  panel.inert = true;
  $('#aiPersonalMeta').textContent = '个人 AI 服务状态读取中…';
  try {
    await Promise.all([loadAiServerConfig(), loadAiPrefs(), renderAiPersonal(visit)]);
  } finally {
    if (visit === aiVisit) {
      panel.inert = false;
      panel.removeAttribute('aria-busy');
    }
  }
}

function _aiPersonalMetaEl() { return document.getElementById('aiPersonalMeta'); }

function _syncAiPersonalFields() {
  const mode = document.getElementById('aiPersonalMode');
  const fields = document.getElementById('aiPersonalFields');
  const custom = !!(mode && mode.value === 'custom');
  if (fields) fields.hidden = !custom;
  const testRow = document.getElementById('aiPersonalTestRow');
  if (testRow) testRow.hidden = !custom;
}

async function renderAiPersonal(visit) {
  const mode = document.getElementById('aiPersonalMode');
  const meta = _aiPersonalMetaEl();
  if (!mode || !meta) return;
  try {
    const d = await apiFetch('/api/ai/personal');
    if (visit !== aiVisit) return;
    _aiPersonalLoaded = d;
    mode.value = d.mode === 'custom' ? 'custom' : 'global';
    const base = document.getElementById('aiPersonalBaseUrl');
    const model = document.getElementById('aiPersonalModel');
    const proto = document.getElementById('aiPersonalProtocol');
    const key = document.getElementById('aiPersonalKey');
    if (base) base.value = d.baseUrl || '';
    if (model) model.value = d.model || '';
    if (proto) proto.value = (d.protocol === 'anthropic') ? 'anthropic' : 'openai';
    if (key) {
      key.value = ''; // 安全起见不回填，留空 = 不修改
      key.placeholder = d.keySet
        ? '已配置（' + (d.keyMasked || '已设置') + '）；留空 = 不修改'
        : '未配置，请填入 API Key（局域网内的 Ollama 可留空）';
    }
    _syncAiPersonalFields();
    if (d.mode === 'custom') {
      meta.className = d.ready ? 'ai-cfg-ok' : 'modal-info';
      meta.textContent = d.ready
        ? '✓ 个人服务已生效（' + (d.model || '') + '）' + (d.keyMasked ? ' · Key ' + d.keyMasked : '')
        : '⚠ 个人服务配置不完整：请填写接口地址与模型，否则仍跟随管理员';
    } else {
      meta.className = 'modal-info';
      meta.textContent = '当前跟随管理员共享服务' + (d.keySet ? '（个人配置已保留，可随时切回）' : '');
    }
  } catch (e) {
    if (visit !== aiVisit) return;
    _aiPersonalLoaded = null;
    mode.value = 'global';
    _syncAiPersonalFields();
    meta.className = 'modal-info';
    meta.textContent = '个人 AI 服务状态读取失败：' + (e.message || '网络异常');
  }
}

/* 保存挂钩：返回要提交的 body（无改动返回 null，不产生无意义审计）。
 * 切到 custom 但缺必填项时抛错（saveChatSettings 的 catch 会 toast）。 */
function collectAiPersonal() {
  const mode = document.getElementById('aiPersonalMode');
  if (!mode || !_aiPersonalLoaded) return null;
  const newMode = mode.value === 'custom' ? 'custom' : 'global';
  const body = {};
  if (newMode !== _aiPersonalLoaded.mode) body.mode = newMode;
  if (newMode === 'custom') {
    const base = (document.getElementById('aiPersonalBaseUrl') || {}).value || '';
    const model = (document.getElementById('aiPersonalModel') || {}).value || '';
    const proto = (document.getElementById('aiPersonalProtocol') || {}).value || 'openai';
    const key = (document.getElementById('aiPersonalKey') || {}).value || '';
    const b = base.trim();
    const m = model.trim();
    if (!b || !m) throw new Error('个人 AI 服务需填写接口地址与模型（或切回「跟随管理员」）');
    if (b !== (_aiPersonalLoaded.baseUrl || '')) body.baseUrl = b;
    if (m !== (_aiPersonalLoaded.model || '')) body.model = m;
    if (proto !== (_aiPersonalLoaded.protocol || 'openai')) body.protocol = proto;
    if (key.trim()) body.apiKey = key.trim();
    if (body.mode === 'custom') {
      // 上游要换了：旧会话里临时选的模型对个人上游无意义，回落「默认模型」（=个人模型）
      try { localStorage.removeItem(typeof userStorageKey === 'function' ? userStorageKey('jianji.ai.model') : 'jianji.ai.model'); } catch (e) { /* 隐私态 */ }
      if (typeof aiSessionModel !== 'undefined') { aiSessionModel = ''; if (typeof renderModelSelects === 'function') renderModelSelects(); }
    }
  }
  return Object.keys(body).length ? body : null;
}

/* 服务来源切换：展开/收起字段 */
document.addEventListener('DOMContentLoaded', () => {
  const mode = document.getElementById('aiPersonalMode');
  if (mode) mode.addEventListener('change', _syncAiPersonalFields);
});
