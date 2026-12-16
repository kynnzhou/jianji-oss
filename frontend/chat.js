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

function cancelChatStream(silent) {
  chatRequestEpoch++;
  if (chatAbortController) chatAbortController.abort();
  chatAbortController = null;
  chatBusy = false;
  updateSendState();
  if (!silent) setChatStatus('已停止生成');
}

function scrollChat() {
  const c = $('#chatMessages');
  if (c) c.scrollTop = c.scrollHeight;
}

/* ---------- 服务端配置状态（登录后调用；admin 在设置弹窗里可改） ---------- */
async function loadAiServerConfig() {
  try {
    const d = await apiFetch('/api/ai/config');
    aiServerConfigured = !!d.configured;
    renderAiSettingsMeta(d);
  } catch (e) {
    aiServerConfigured = null; // 不可达/未登录：状态行维持默认文案
    renderAiSettingsMeta(null);
  }
  applyAiEntryState(); // 速赢批 A3：AI 入口未配置联动（ai-entry.js 唯一驱动点）
  setChatStatus();
  loadAiModels(); // Round44：问答栏模型切换器数据源（失败静默隐藏，不拦配置加载）
}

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

/* ---------- 来源卡片（与服务端下发的检索结果联动，可点击打开笔记） ---------- */
function renderSourceCards(noteIds) {
  const wrap = document.createElement('div');
  wrap.className = 'chat-sources';
  const title = document.createElement('div');
  title.className = 'chat-sources-title';
  title.innerHTML = '<svg class="ic" style="width:12px;height:12px;vertical-align:-1.5px"><use href="#i-file"/></svg> 参考笔记（点击打开）';
  wrap.appendChild(title);
  for (const id of noteIds) {
    const n = noteById(id);
    if (!n) continue;
    const nb = notebookById(n.notebookId);
    const btn = document.createElement('button');
    btn.className = 'source-chip';
    btn.innerHTML =
      '<span class="source-title">' + esc(n.title) + '</span>' +
      '<span class="source-nb">' + esc(nb ? nb.name : '') + '</span>';
    btn.addEventListener('click', () => openNote(n.id));
    wrap.appendChild(btn);
  }
  return wrap;
}

// Round31 W2：AI 气泡尾部动作（流式结束/历史载入后都有；复制=纯文本，插入=光标处走既有保存管线）
// Round44-2 增「整篇替换」：面向整篇生成（如文稿转 Markdown）——确认后替换当前笔记全文
function _msgActionsHtml() {
  return '<div class="msg-acts">' +
    '<button type="button" data-msg-act="copy">📋 复制</button>' +
    '<button type="button" data-msg-act="insert" title="插入到当前编辑的笔记光标处">⬇ 插入到笔记</button>' +
    '<button type="button" data-msg-act="replace" title="用本条回复替换当前笔记的整篇正文（原文本自动进历史版本，可回滚）">🔄 整篇替换</button>' +
    '</div>';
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
  wrap.innerHTML = '';
  if (!chatMessages.length) {
    wrap.innerHTML =
      '<div class="chat-empty"><div class="big"><svg class="ic" style="width:30px;height:30px"><use href="#i-bot"/></svg></div>' +
      '<p>基于你的笔记提问<br>自动检索最相关的笔记片段<br>回答逐字流式生成，支持多轮追问</p></div>';
    return;
  }
  for (const m of chatMessages) {
    if (m.type === 'sources') {
      wrap.appendChild(renderSourceCards(m.noteIds));
      continue;
    }
    const el = document.createElement('div');
    el.className = 'chat-msg ' + m.type;
    if (m.type === 'user') {
      el.innerHTML = '<div class="msg-bubble">' + esc(m.content) + '</div>';
    } else {
      // Round31 W2：AI 气泡带复制/插入动作（raw 存原文，插入/复制不受渲染影响）
      el.innerHTML = '<div class="msg-bubble" data-raw="' + esc(m.content) + '">' + renderMarkdown(m.content) + _msgActionsHtml() + '</div>';
    }
    wrap.appendChild(el);
  }
  scrollChat();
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
  chatBusy = true;
  const requestEpoch = ++chatRequestEpoch;
  const requestUserId = currentUser && currentUser.id;
  const controller = new AbortController();
  chatAbortController = controller;
  const isCurrent = () => chatRequestEpoch === requestEpoch && currentUser && currentUser.id === requestUserId;
  updateSendState();

  chatMessages.push({ type: 'user', content: q });
  saveChatHistory();
  renderChat();

  // 流式气泡：先占位，随 delta 节流重渲染（打字机效果）
  const wrap = $('#chatMessages');
  const el = document.createElement('div');
  el.className = 'chat-msg assistant';
  el.innerHTML = '<div class="msg-bubble"><span class="msg-cursor"></span></div>';
  wrap.appendChild(el);
  scrollChat();
  const bubble = el.querySelector('.msg-bubble');
  let acc = '';
  let renderTimer = null;
  let sources = null;
  const flush = () => {
    bubble.innerHTML = renderMarkdown(acc) + '<span class="msg-cursor"></span>';
    scrollChat();
  };
  const onDelta = (t) => {
    acc += t;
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
    bubble.innerHTML = renderMarkdown(acc);
    bubble.dataset.raw = acc;
    bubble.insertAdjacentHTML('beforeend', _msgActionsHtml());
    chatMessages.push({ type: 'assistant', content: acc });
    if (sources && sources.length) {
      // 参考卡片放在回答气泡之前（与旧行为一致：先看来源再看回答）
      wrap.insertBefore(renderSourceCards(sources.map(n => n.id)), el);
      chatMessages.push({ type: 'sources', noteIds: sources.map(n => n.id) });
    }
  } catch (e) {
    if (renderTimer) clearTimeout(renderTimer);
    if (!isCurrent() || e.name === 'AbortError') {
      if (acc) {
        bubble.innerHTML = renderMarkdown(acc);
        bubble.dataset.raw = acc;
        bubble.insertAdjacentHTML('beforeend', _msgActionsHtml());
        chatMessages.push({ type: 'assistant', content: acc });
      } else {
        el.remove();
      }
      return;
    }
    const msg = e.message && e.message.indexOf('管理员尚未配置') >= 0
      ? '管理员尚未配置 AI 服务：请在 **⚙ 设置** 里由管理员填入接口地址与 API Key。'
      : '生成失败：' + (e.message || '网络异常') + '\n\n可以检查网络后重试。';
    el.className = 'chat-msg error';
    bubble.innerHTML = renderMarkdown(msg);
    chatMessages.push({ type: 'error', content: msg });
  }
  finally {
    if (renderTimer) clearTimeout(renderTimer);
    if (isCurrent()) {
      saveChatHistory();
      scrollChat();
      chatBusy = false;
      chatAbortController = null;
      updateSendState();
      setChatStatus();
    }
  }
}

async function clearChat() {
  if (!chatMessages.length) return;
  const ok = await uiConfirm({
    title: '清空当前对话？',
    message: '历史将不可找回。', danger: true, confirmText: '清空',
  });
  if (!ok) return;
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
  try {
    const d = await apiFetch('/api/ai/conversations');
    if (!(d.items || []).length) return;
    await loadConversation(d.items[0].id, d.items[0].title);
  } catch (e) {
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

async function openConvModal() {
  $('#convModal').hidden = false;
  const list = $('#convList');
  list.innerHTML = '<div class="trash-empty">加载中…</div>';
  try {
    const d = await apiFetch('/api/ai/conversations');
    if (!(d.items || []).length) {
      list.innerHTML = '<div class="trash-empty">还没有历史会话</div>';
      return;
    }
    list.innerHTML = '';
    for (const c of d.items) {
      const row = document.createElement('div');
      row.className = 'modal-info';
      row.style.cssText = 'margin-bottom:8px; display:flex; justify-content:space-between; align-items:center; gap:8px; cursor:pointer';
      row.innerHTML =
        '<span style="flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap">' + esc(c.title || '未命名会话') +
        ' · ' + c.count + ' 条</span>' +
        '<button class="ghost-btn danger sm" data-del="' + esc(c.id) + '">删</button>';
      row.addEventListener('click', (e) => {
        if (e.target.closest('[data-del]')) return;
        loadConversation(c.id, c.title);
        $('#convModal').hidden = true;
      });
      row.querySelector('[data-del]').addEventListener('click', async (e) => {
        e.stopPropagation();
        const ok = await uiConfirm({
          title: '删除会话「' + (c.title || '未命名') + '」？',
          danger: true, confirmText: '删除',
        });
        if (!ok) return;
        try {
          await apiFetch('/api/ai/conversations/' + c.id, { method: 'DELETE' });
          if (currentConvId === c.id) {
            currentConvId = null;
            const n = $('#convName');
            if (n) n.textContent = '新会话';
          }
          openConvModal();
        } catch (err) { toast(err.message || '删除失败'); }
      });
      list.appendChild(row);
    }
  } catch (e) {
    list.innerHTML = '<div class="trash-empty">加载失败：' + esc(e.message || '') + '</div>';
  }
}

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

// 第四批：语义向量状态行 + 重建
async function loadEmbStatus() {
  const el = $('#embStatus');
  if (!el) return;
  try {
    const d = await apiFetch('/api/ai/embeddings/status');
    el.textContent = d.configured
      ? '语义检索已启用（' + (d.model || '') + '）：已有向量 ' + d.withVectors + ' / ' + d.totalNotes + ' 篇'
        + (d.rebuildRunning ? ' · 重建中…' : '')
      : '语义检索未启用（当前为全文检索）';
  } catch (e) { el.textContent = '语义检索状态读取失败：' + (e.message || '请稍后重试'); }
}

async function rebuildEmbeddings() {
  try {
    const d = await apiFetch('/api/ai/embeddings/rebuild', { method: 'POST' });
    toast(d.msg || '重建已开始');
    setTimeout(loadEmbStatus, 800);
  } catch (e) {
    toast(e.message || '重建失败');
  }
}

async function openChatSettings() {
  $('#userManageModal').hidden = false;
  acSwitchTab('ai');
  await loadAiServerConfig(); // Round44-2：模型下拉由 renderModelSelects 统一填充（ai-models.js）
  loadAiPrefs(); // 阶段2：保存时 AI 助手偏好
  if (typeof renderAiPersonal === 'function') renderAiPersonal(); // Round45：个人 AI 服务卡
}

// 阶段2：保存时 AI 助手（自动摘要 + 标签模式）+ 用量展示（Round42：今日/本月 + 近 14 天迷你柱状）
async function loadAiPrefs() {
  const sw = $('#aiAutoSummary');
  const mode = $('#aiTagMode');
  const usage = $('#aiUsageLine');
  if (!sw) return;
  try {
    const d = await apiFetch('/api/ai/prefs');
    sw.checked = !!d.autoSummary;
    if (mode) mode.value = d.autoTagMode || 'suggest';
    if (typeof renderAiInstructions === 'function') renderAiInstructions(d); // Round51：个人 AI 指令（ai-instructions.js）
    if (usage) {
      usage.textContent = d.dailyLimit > 0
        ? '今日已用 ' + d.usedToday + ' / ' + d.dailyLimit + ' 次 AI 调用'
        : '今日已用 ' + d.usedToday + ' 次 AI 调用（未设限额）';
      // Round42：近 14 天迷你柱状 + 本月合计（失败不碍主行，静默留文本态）
      apiFetch('/api/ai/usage?days=14').then((u) => {
        if (!u.ok || !usage.isConnected) return;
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
