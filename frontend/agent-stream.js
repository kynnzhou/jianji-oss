'use strict';

/* ---------- 动手模式提问主流程（chat.js sendChatMessage 在开关开启时转入） ---------- */
async function aiAgentSend(q) {
  const input = $('#chatInput');
  if (agentBusy) return;
  input.value = '';
  agentBusy = true;
  chatBusy = true;   // 复用问答栏发送态（发送键/停止键联动）
  updateSendState();

  chatMessages.push({ type: 'user', content: q });
  saveChatHistory();
  renderChat();
  const wrap = $('#chatMessages');
  const el = document.createElement('div');
  el.className = 'chat-msg assistant';
  el.innerHTML = '<div class="msg-bubble"><span class="msg-cursor"></span></div>';
  wrap.appendChild(el);
  scrollChat();

  try {
    // Round44-2：工具循环（服务端多轮 search/read），SSE 推进度；提案卡随 final 事件渲染
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 120000);
    let res;
    try {
      res = await fetch('/api/ai/agent', {
        method: 'POST',
        signal: controller.signal,
        headers: { 'Content-Type': 'application/json', 'X-Jianji-CSRF': '1' },
        body: JSON.stringify({
          question: q,
          noteId: (typeof currentNoteId === 'string' && currentNoteId) ? currentNoteId : '',
          history: chatMessages.slice(-8).map(m => ({ role: m.type === 'user' ? 'user' : 'assistant', content: m.content })),
        }),
      });
    } finally {
      clearTimeout(timer);
    }
    if (!res.ok) {
      let detail = 'HTTP ' + res.status;
      try { const j = await res.json(); if (j && j.detail) detail = j.detail; } catch (e) { /* 非 JSON */ }
      throw new Error(detail);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buf = '';
    let finalData = null;
    for (;;) {
      const chunk = await reader.read();
      if (chunk.done) break;
      buf += decoder.decode(chunk.value, { stream: true });
      let idx;
      while ((idx = buf.indexOf('\n\n')) >= 0) {
        const raw = buf.slice(0, idx).trim();
        buf = buf.slice(idx + 2);
        if (!raw.startsWith('data:')) continue;
        let evt;
        try { evt = JSON.parse(raw.slice(5).trim()); } catch (e) { continue; }
        if (evt.type === 'progress') {
          el.innerHTML = '<div class="msg-bubble"><span class="agent-progress"></span><span class="msg-cursor"></span></div>';
          el.querySelector('.agent-progress').textContent =
            '（' + evt.step + '/5）' + (evt.note || '检索中…') + (evt.hits ? ' · 命中 ' + evt.hits + ' 条' : '');
          scrollChat();
        } else if (evt.type === 'final') {
          finalData = evt;
        } else if (evt.type === 'error') {
          throw new Error(evt.message || 'AI 服务错误');
        }
      }
    }
    if (!finalData) throw new Error('AI 服务未返回结果');
    el.innerHTML = '';
    chatMessages.push({ type: 'assistant', content: finalData.reply || '（无文字回复）' });
    saveChatHistory();
    _agentCard(el, finalData.reply, finalData.actions || [], finalData.expectedStates);
    scrollChat();
  } catch (e) {
    el.innerHTML = '';
    const msg = document.createElement('div');
    msg.className = 'msg-bubble';
    msg.textContent = e.message || 'AI 服务调用失败';
    el.appendChild(msg);
    scrollChat();
  } finally {
    agentBusy = false;
    chatBusy = false;
    updateSendState();
  }
}
