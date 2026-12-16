/* =========================================================================
 * 简记 · ai-models.js —— 对话模型选择（Round44 引入，Round44-2 收口为单一数据源）
 * 模型列表来自服务端 /api/ai/models（对话上游 /v1/models 代理，Ollama / LM Studio
 * 等本地免 Key 上游同样可用）。两处入口共用同一份状态：
 *   · 问答栏 #chatModelSel（列表空即隐藏）
 *   · 设置中心 #setModel（恒显示，未配置上游时只有「默认模型」一项）
 * 选中存 localStorage（按用户隔离），空 = 跟随管理员配置的默认模型。
 * ========================================================================= */
'use strict';

let aiModelList = [];     // 上游可用模型 id（登录后异步加载；空 = 问答栏切换器隐藏）
let aiSessionModel = '';  // 当前选中（''=默认）；列表里没有的旧存值自动回落

const AI_MODEL_KEY = 'jianji.ai.model';

function _aiModelStoreKey() {
  return typeof userStorageKey === 'function' ? userStorageKey(AI_MODEL_KEY) : AI_MODEL_KEY;
}

function _fillModelSelect(sel, hideWhenEmpty) {
  if (!sel) return;
  if (hideWhenEmpty) sel.hidden = !aiModelList.length;
  sel.innerHTML = '';
  const def = document.createElement('option');
  def.value = '';
  def.textContent = '默认模型';
  sel.appendChild(def);
  for (const id of aiModelList) {
    const o = document.createElement('option');
    o.value = id;
    o.textContent = id;
    sel.appendChild(o);
  }
  if (aiSessionModel && aiModelList.includes(aiSessionModel)) {
    sel.value = aiSessionModel;
  } else {
    sel.value = '';
  }
}

/* 两处入口一个数据源：任一处改动都写回 aiSessionModel + localStorage */
function renderModelSelects() {
  _fillModelSelect(document.getElementById('chatModelSel'), true);
  _fillModelSelect(document.getElementById('setModel'), false);
  // 问答栏的切换器显隐或所选模型变了，状态行要跟着重画（它是否重复模型名取决于切换器是否可见）
  if (typeof refreshChatStatus === 'function') refreshChatStatus();
}

async function loadAiModels() {
  try {
    const d = await apiFetch('/api/ai/models');
    aiModelList = Array.isArray(d.items) ? d.items : [];
  } catch (e) {
    aiModelList = [];  // 未配置/不可达：问答栏切换器隐藏，走默认模型
  }
  renderModelSelects();
}

function initAiModelBindings() {
  try { aiSessionModel = localStorage.getItem(_aiModelStoreKey()) || ''; } catch (e) { /* 隐私态 */ }
  const sync = (v) => {
    aiSessionModel = v || '';
    try { localStorage.setItem(_aiModelStoreKey(), aiSessionModel); } catch (e) { /* 隐私态：仅本会话 */ }
    renderModelSelects(); // 两处下拉保持同值
  };
  const header = document.getElementById('chatModelSel');
  const settings = document.getElementById('setModel');
  if (header) header.addEventListener('change', () => sync(header.value));
  if (settings) settings.addEventListener('change', () => sync(settings.value));
  renderModelSelects();
}
