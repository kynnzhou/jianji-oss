'use strict';

function loadChatConfig() {
  try {
    const raw = localStorage.getItem(userStorageKey(CHAT_CFG_KEY));
    if (raw) {
      const c = JSON.parse(raw);
      // 旧版本此处在浏览器存过 apiKey（阶段一后 Key 只存服务端）：不再读取，
      // 并顺手把旧值从 localStorage 清掉，减少一处明文残留
      const cfg = { model: CHAT_MODELS.includes(c.model) ? c.model : 'deepseek-chat' };
      if (c.apiKey) {
        localStorage.setItem(userStorageKey(CHAT_CFG_KEY), JSON.stringify(cfg));
      }
      return cfg;
    }
  } catch (e) { /* ignore */ }
  return { model: 'deepseek-chat' };
}
function saveChatConfig() {
  localStorage.setItem(userStorageKey(CHAT_CFG_KEY), JSON.stringify(chatConfig));
}
function loadChatHistory() {
  try {
    const raw = localStorage.getItem(userStorageKey(CHAT_HISTORY_KEY));
    const arr = raw ? JSON.parse(raw) : [];
    return Array.isArray(arr) ? arr.slice(-50) : [];
  } catch (e) { return []; }
}
function saveChatHistory() {
  localStorage.setItem(userStorageKey(CHAT_HISTORY_KEY), JSON.stringify(chatMessages.slice(-50)));
}

let chatStatusText = '';   // 当前显示的提示；'' = 空闲文案（检索方式 · 模型 · 流式）
function setChatStatus(text) {
  const el = $('#chatStatus');
  if (!el) return;
  chatStatusText = text || '';
  if (text) {
    el.textContent = text;
  } else {
    const model = (typeof aiSessionModel === 'string' && aiSessionModel) ? aiSessionModel : '默认模型';
    if (aiServerConfigured === false) {
      el.textContent = '服务端未配置 AI · 请联系管理员';
    } else {
      // 面板只有 340px，状态行固定一行：模型下拉可见时模型名已在下拉里，这里不再重复一遍
      const sel = $('#chatModelSel');
      const modelShown = !!(sel && !sel.hidden);
      el.textContent = '服务端检索 · ' + (modelShown ? '' : model + ' · ') + '流式';
    }
  }
  el.title = el.textContent;   // 放不下被省略时，悬停能看全文
}
// 模型下拉的显示状态 / 所选模型变了：按当前状态重画一遍（正在显示的提示不被冲掉）。ai-models.js 调用。
function refreshChatStatus() {
  setChatStatus(chatStatusText);
}

function updateSendState() {
  const btn = $('#btnChatSend');
  const input = $('#chatInput');
  if (btn) btn.disabled = chatBusy;
  if (input) input.disabled = chatBusy;
  const stop = $('#btnChatStop');
  if (stop) stop.hidden = !chatBusy;
}

// 问答和动手共享同一请求生命周期；切换会话、清空和登出都会使旧响应失效。
function beginChatStream() {
  chatBusy = true;
  convLoadSeq++;
  liveAnswer = '';
  const epoch = ++chatRequestEpoch;
  const ownerId = currentUser?.id;
  const controller = chatAbortController = new AbortController();
  const isCurrent = () => chatRequestEpoch === epoch && currentUser?.id === ownerId;
  updateSendState();
  return {controller, isCurrent};
}
function endChatStream() {
  liveAnswer = '';
  chatAbortController = null;
  chatBusy = agentBusy = false;
  updateSendState();
}
function cancelChatStream(silent) {
  if (!silent && chatBusy && liveAnswer) {
    chatMessages.push({type:'assistant', content:liveAnswer});
    saveChatHistory();
  }
  chatRequestEpoch++;
  if (chatAbortController) chatAbortController.abort();
  endChatStream();
  if (!silent) { renderChat(); setChatStatus('已停止生成'); }
}

function scrollChat() {
  const c = $('#chatMessages');
  if (c) c.scrollTop = c.scrollHeight;
}

function _insertAiToEditor(text) {
  if (!JJEd.has()) { toast('先选择或新建一篇笔记'); return; }
  insertAtCursor(String(text || '').trim() + '\n\n');
  afterToolbarEdit();
  toast('已插入到当前笔记');
}

// Round44-2：整篇替换当前笔记正文（面向「文稿转 Markdown」这类整篇生成）。
// 替换前 uiConfirm 二次确认；走 JJEd.setText → 既有保存管线，服务端覆盖前自动快照，
// 原文随时可在「历史版本」回滚。
async function _replaceNoteWithAi(text) {
  if (!JJEd.has() || !currentNoteId) { toast('先选择一篇笔记'); return; }
  const note = noteById(currentNoteId);
  const body = String(text || '').trim();
  if (!body) { toast('本条回复没有可替换的内容'); return; }
  const ok = await uiConfirm({
    title: '整篇替换当前笔记？',
    message: '「' + esc(note ? (note.title || '无标题笔记') : '当前笔记') + '」的正文将替换为本条 AI 回复（约 ' +
      body.length + ' 字）。替换前自动保存历史版本，可随时回滚。',
    confirmText: '替换',
  });
  if (!ok) return;
  JJEd.setText(body);
  afterToolbarEdit();
  toast('已整篇替换 · 原文在历史版本可回滚');
}

let _chatActsBound = false;

function renderChat() {
  const wrap = $('#chatMessages');
  if (!_chatActsBound) {
    _chatActsBound = true;
    // 事件委托：气泡随流式/重渲反复重建，动作只在容器上绑一次
    wrap.addEventListener('click', (e) => {
      const b = e.target.closest ? e.target.closest('[data-msg-act]') : null;
      if (!b) return;
      const bubble = b.closest('.msg-bubble');
      if (!bubble) return;
      const text = bubble.dataset.raw || bubble.textContent;
      if (b.dataset.msgAct === 'copy') {
        copyText(text).then(ok => toast(ok ? '已复制' : '复制失败，请手动选择复制'));
      } else if (b.dataset.msgAct === 'insert') {
        _insertAiToEditor(text);
      } else if (b.dataset.msgAct === 'replace') {
        _replaceNoteWithAi(bubble.dataset.raw || text);
      }
    });
  }
  const messages = chatMessages.map(m => {
    if (m.type === 'sources') {
      const sources = (m.noteIds || []).map(noteById).filter(Boolean).map(n => ({
        id:n.id, title:n.title, book:notebookById(n.notebookId)?.name || '',
      }));
      return {type:m.type, sources};
    }
    return {type:m.type, content:m.content, html:m.type === 'user' ? '' : renderMarkdown(m.content)};
  });
  JianjiWorkspace.chat(wrap, {messages, open:id => openNote(id)});
  scrollChat();
}

async function clearChat() {
  if (!chatMessages.length) return;
  const ok = await uiConfirm({
    title: '清空当前对话？',
    message: '历史将不可找回。', danger: true, confirmText: '清空',
  });
  if (!ok) return;
  cancelChatStream(true);
  convLoadSeq++;
  // 阶段三：会话在服务端 —— 有会话 id 就同步清服务端消息
  if (currentConvId) {
    apiFetch('/api/ai/conversations/' + currentConvId + '/messages', { method: 'DELETE' })
      .catch(() => toast('服务端消息清理失败（本地已清空）'));
  }
  chatMessages = [];
  saveChatHistory();
  renderChat();
  toast('对话已清空');
}

/* ---------- 服务端会话（阶段三）：恢复最近会话 / 历史列表 / 切换 / 删除 / 新建 ---------- */

// 登录后恢复最近一个会话（无会话时静默；失败必须可见，红线⑩）
async function loadLastConversation() {
  const seq = convLoadSeq;
  try {
    const d = await apiFetch('/api/ai/conversations');
    if (seq !== convLoadSeq || chatBusy) return;
    if (!(d.items || []).length) return;
    await loadConversation(d.items[0].id, d.items[0].title);
  } catch (e) {
    if (seq !== convLoadSeq) return;
    setChatStatus('最近会话读取失败，当前显示本机历史');
  }
}

async function loadConversation(convId, title) {
  cancelChatStream(true);
  const seq = ++convLoadSeq;
  try {
    const d = await apiFetch('/api/ai/conversations/' + convId + '/messages');
    // 竞态守卫（审计）：await 期间用户切会话/登出/新建会话，迟到响应不得写旧目标状态
    if (seq !== convLoadSeq) return;
    currentConvId = convId;
    const nameEl = $('#convName');
    if (nameEl) nameEl.textContent = title || '历史会话';
    chatMessages = (d.items || []).map(it => {
      if (it.type === 'sources') return { type: 'sources', noteIds: it.noteIds };
      if (it.role === 'user') return { type: 'user', content: it.content };
      return { type: 'assistant', content: it.content };
    });
    saveChatHistory();
    renderChat();
  } catch (e) {
    if (seq !== convLoadSeq) return; // 已被后来的切换作废：不再打扰
    // 失败必须可见（审计 R4 #17）：此前点击历史会话失败无任何反馈
    toast('会话加载失败：' + (e.message || '未知错误'));
  }
}

// Round65：openConvModal 已拆至独立模块 frontend/chat-history.js（支持标题/正文搜索与归档切换）。

function newConversation() {
  cancelChatStream(true);
  convLoadSeq++;      // 使在途的历史会话加载作废
  currentConvId = null;
  chatMessages = [];
  saveChatHistory();
  const nameEl = $('#convName');
  if (nameEl) nameEl.textContent = '新会话';
  renderChat();
  toast('已开始新会话（首条提问后自动命名）');
}
