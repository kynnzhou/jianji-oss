'use strict';

let liveAnswer = '';
/* ---------- SSE 流式调用（fetch + ReadableStream 逐行解析服务端事件） ---------- */
async function aiStream(history, onDelta, onSources, controller, isCurrent) {
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, 120000);
  try {
    const res = await fetch(API_BASE + '/api/ai/chat', {
      method: 'POST',
      signal: controller.signal,
      headers: { 'Content-Type': 'application/json', 'X-Jianji-CSRF': '1' },
      body: JSON.stringify({
        messages: history,
        // Round44-2 收口：模型选择单一数据源 = aiSessionModel（空 = 服务端配置默认）；
        // 深度推理直接在上游模型列表里选（如 deepseek-reasoner），不再走硬编码 kind
        modelKind: 'chat',
        model: (typeof aiSessionModel === 'string' ? aiSessionModel : ''),
        topK: 4,
        conversationId: currentConvId || '',  // 阶段三：服务端会话持久化
        // Round31 W2：当前笔记上下文（chip 开且有打开的笔记才带）
        noteId: (chatCtxOn && typeof currentNoteId === 'string' && currentNoteId) ? currentNoteId : '',
      }),
    });
    // 服务端在响应头里回传会话 id（首次提问会自动新建会话）
    const convId = res.headers.get('X-Conversation-Id');
    if (convId && isCurrent()) {
      currentConvId = convId;
      const nameEl = $('#convName');
      if (nameEl && (nameEl.textContent === '新会话' || !nameEl.textContent)) {
        nameEl.textContent = history.length ? String(history[0].content).slice(0, 20) : '新会话';
      }
    }
    if (!res.ok) {
      let detail = 'HTTP ' + res.status;
      try {
        const j = await res.json();
        if (j && j.detail) detail = j.detail;
      } catch (e) { /* 非 JSON 响应体 */ }
      throw new Error(detail);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buf = '';
    for (;;) {
      const chunk = await reader.read();
      if (chunk.done) break;
      buf += decoder.decode(chunk.value, { stream: true });
      let idx;
      while ((idx = buf.indexOf('\n\n')) >= 0) {
        if (!isCurrent()) throw new DOMException('会话已切换', 'AbortError');
        const raw = buf.slice(0, idx).trim();
        buf = buf.slice(idx + 2);
        if (!raw.startsWith('data:')) continue;
        let evt;
        try { evt = JSON.parse(raw.slice(5).trim()); } catch (e) { continue; }
        if (evt.type === 'delta') {
          onDelta(evt.text || '');
        } else if (evt.type === 'sources') {
          onSources(evt.notes || []);
        } else if (evt.type === 'error') {
          throw new Error(evt.message || 'AI 服务错误');
        }
        // done：流自然结束即可
      }
    }
  } catch (e) {
    if (timedOut && e.name === 'AbortError') throw new Error('请求超时（120 秒），请稍后重试');
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

/* 主流程：多轮上下文 → 服务端检索+流式生成 → 增量渲染 */
async function sendChatMessage() {
  const input = $('#chatInput');
  const q = (input.value || '').trim();
  if (!q || chatBusy) return;
  // Round44：动手模式开启时走提案制 agent（ai-agent.js），普通问答不受影响
  if (typeof agentModeOn !== 'undefined' && agentModeOn && typeof aiAgentSend === 'function') {
    return aiAgentSend(q);
  }
  input.value = '';
  const { controller, isCurrent } = beginChatStream();

  chatMessages.push({ type: 'user', content: q });
  saveChatHistory();
  renderChat();

  // 流式气泡：先占位，随 delta 节流重渲染（打字机效果）
  const wrap = $('#chatMessages');
  const el = document.createElement('div');
  el.className = 'chat-msg assistant';
  JianjiWorkspace.stream(el, '');
  wrap.appendChild(el);
  scrollChat();
  let acc = '';
  let renderTimer = null;
  let sources = null;
  const flush = () => {
    if (!isCurrent()) return;
    JianjiWorkspace.stream(el, renderMarkdown(acc));
    scrollChat();
  };
  const onDelta = (t) => {
    if (!isCurrent()) return;
    acc += t; liveAnswer = acc;
    if (!renderTimer) {
      // 第四轮优化：60→150ms（流式期间渲染成本 O(全文)，最终态在流结束时无条件 flush）
      renderTimer = setTimeout(() => { renderTimer = null; flush(); }, 150);
    }
  };

  setChatStatus('正在检索笔记并生成回答…');

  // 多轮上下文：取最近 10 轮（user/assistant 各算一条；error 不进上下文）
  const history = [];
  for (const m of chatMessages.slice(-21)) {
    if (m.type === 'user') history.push({ role: 'user', content: m.content });
    else if (m.type === 'assistant') history.push({ role: 'assistant', content: m.content });
  }

  try {
    await aiStream(history, onDelta, (s) => { sources = s; }, controller, isCurrent);
    if (!isCurrent()) return;
    if (renderTimer) { clearTimeout(renderTimer); renderTimer = null; }
    if (!acc) acc = '（服务端没有返回内容，请稍后重试）';
    if (sources?.length) chatMessages.push({type:'sources', noteIds:sources.map(n => n.id)});
    chatMessages.push({type:'assistant', content:acc});
  } catch (e) {
    if (!isCurrent() || e.name === 'AbortError') return;
    const msg = e.message && e.message.indexOf('管理员尚未配置') >= 0
      ? '管理员尚未配置 AI 服务：请在 **⚙ 设置** 里由管理员填入接口地址与 API Key。'
      : '生成失败：' + (e.message || '网络异常') + '\n\n可以检查网络后重试。';
    chatMessages.push({ type: 'error', content: msg });
  }
  finally {
    if (renderTimer) clearTimeout(renderTimer);
    if (isCurrent()) {
      endChatStream();
      renderChat();
      saveChatHistory();
      setChatStatus();
    }
  }
}
