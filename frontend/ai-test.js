/* =========================================================================
 * 简记 · ai-test.js —— AI 服务「测试连接 / 拉取模型」（Round63，设计稿 round63-practical-polish.html）
 * 支持个人 AI 服务卡（#btnAiTestPersonal）与管理员全局对话服务卡（#btnAiTestGlobal）。
 * 直接读取当前表单值（未保存即可测），结果就地显示在对应卡片内（AGENTS 规则 23 同域反馈）。
 * ========================================================================= */
'use strict';

async function runAiConnectivityTest(target) {
  const isPersonal = target === 'personal';
  const btn = document.getElementById(isPersonal ? 'btnAiTestPersonal' : 'btnAiTestGlobal');
  const out = document.getElementById(isPersonal ? 'aiTestPersonalStatus' : 'aiTestGlobalStatus');
  if (!btn || !out) return;

  const baseUrl = (document.getElementById(isPersonal ? 'aiPersonalBaseUrl' : 'aiBaseUrl')?.value || '').trim();
  const apiKey = (document.getElementById(isPersonal ? 'aiPersonalKey' : 'aiApiKey')?.value || '').trim();
  const model = (document.getElementById(isPersonal ? 'aiPersonalModel' : 'aiModel')?.value || '').trim();
  const protocol = (document.getElementById(isPersonal ? 'aiPersonalProtocol' : 'aiProtocol')?.value || 'openai').trim();

  btn.disabled = true;
  out.className = 'ai-test-msg';
  out.textContent = '正在测试连接…';
  try {
    const res = await apiFetch('/api/ai/test', {
      method: 'POST',
      body: { target: isPersonal ? 'personal' : 'global', baseUrl, apiKey, model, protocol },
    });
    const models = Array.isArray(res.models) ? res.models : [];
    const latency = Number(res.latencyMs || 0);
    out.className = 'ai-test-msg ok';
    out.textContent = '✓ 连接正常（' + latency + ' ms）' +
      (models.length ? ' · 拉取到 ' + models.length + ' 个模型' : ' · 对话探测通过');
    if (models.length && typeof aiModelList !== 'undefined') {
      aiModelList = models;
      if (typeof renderModelSelects === 'function') renderModelSelects();
    }
  } catch (e) {
    out.className = 'ai-test-msg err';
    out.textContent = e.message || '连接测试失败，请检查服务地址与 API Key';
  } finally {
    if (btn.isConnected) btn.disabled = false;
  }
}

document.addEventListener('DOMContentLoaded', () => {
  const pBtn = document.getElementById('btnAiTestPersonal');
  if (pBtn) pBtn.addEventListener('click', () => runAiConnectivityTest('personal'));
  const gBtn = document.getElementById('btnAiTestGlobal');
  if (gBtn) gBtn.addEventListener('click', () => runAiConnectivityTest('global'));
});
