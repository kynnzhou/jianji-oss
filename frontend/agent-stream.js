'use strict';

/* ---------- 动手模式提问主流程（chat.js sendChatMessage 在开关开启时转入） ---------- */
async function aiAgentSend(q) {
  const input = $('#chatInput');
  if (agentBusy) return;
  input.value = '';
  agentBusy = true;
  const { controller, isCurrent } = beginChatStream();

  chatMessages.push({ type: 'user', content: q });
  saveChatHistory();
  renderChat();
  const wrap = $('#chatMessages');
  const el = document.createElement('div');
  el.className = 'chat-msg assistant';
  JianjiWorkspace.progress(el);
  wrap.appendChild(el);
  scrollChat();

  const timer = setTimeout(() => controller.abort(), 120000);
  try {
    // Round44-2：工具循环（服务端多轮 search/read），SSE 推进度；提案卡随 final 事件渲染
    const res = await fetch('/api/ai/agent', {
      method: 'POST',
      signal: controller.signal,
      headers: { 'Content-Type': 'application/json', 'X-Jianji-CSRF': '1' },
      body: JSON.stringify({
        question: q,
        noteId: (typeof currentNoteId === 'string' && currentNoteId) ? currentNoteId : '',
        history: chatMessages.slice(-8).map(m => ({ role: m.type === 'user' ? 'user' : 'assistant', content: m.content })),
      }),
    });
    if (!isCurrent()) return;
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
      if (!isCurrent()) return;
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
          JianjiWorkspace.progress(el, '（' + evt.step + '/5）' + (evt.note || '检索中…') +
            (evt.hits ? ' · 命中 ' + evt.hits + ' 条' : ''));
          scrollChat();
        } else if (evt.type === 'final') {
          finalData = evt;
        } else if (evt.type === 'error') {
          throw new Error(evt.message || 'AI 服务错误');
        }
      }
    }
    if (!finalData) throw new Error('AI 服务未返回结果');
    chatMessages.push({ type: 'assistant', content: finalData.reply || '（无文字回复）' });
    saveChatHistory();
    _agentCard(el, finalData.reply, finalData.actions || [], finalData.expectedStates);
    scrollChat();
  } catch (e) {
    if (!isCurrent()) return;
    JianjiWorkspace.progress(el, e.name === 'AbortError' ? '请求超时，请重试' : e.message || 'AI 服务调用失败', true);
    scrollChat();
  } finally {
    clearTimeout(timer);
    if (isCurrent()) endChatStream();
  }
}
