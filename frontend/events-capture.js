/* =========================================================================
 * 简记 · events-capture.js —— 快速捕获域：捕获框/语音速记/剪藏书签/今日笔记
 * （Round28 W1 自 events.js 按域拆分，函数体逐字搬移不改逻辑）
 * ========================================================================= */
'use strict';

/* ------------------------- 阶段3：快速捕获 / 专注模式 / 剪藏书签 ------------------------- */

// 快速捕获（memos 式）：标题=首行（走既有推导规则 titleEdited=false），#标签 解析进 tags，
// 正文原样保留行内 #标签；保存走既有 sync 增量链路（版本/双链/AI 助手/Webhook 自然生效）
function saveQuickCapture() {
  const ta = $('#qcText');
  if (retryUnstoredCapture(ta)) return;
  const text = String(ta.value || '').trim();
  if (!text) { toast('先写点什么再记下'); return; }
  const sel = $('#qcNotebook');
  let nbId = sel ? sel.value : '';
  if (!notebookById(nbId)) nbId = currentNotebookId;
  if (!notebookById(nbId)) nbId = state.notebooks.length ? state.notebooks[0].id : '';
  if (!nbId) { toast('请先创建一个笔记本'); return; }
  const tags = [];
  const re = /(^|\s)#([^\s#，。,、；;]+)/g;
  let m;
  while ((m = re.exec(text))) {
    if (tags.indexOf(m[2]) < 0) tags.push(m[2]);
  }
  const note = {
    id: uid(), notebookId: nbId,
    title: deriveTitle(text), content: text, titleEdited: false, tags,
    createdAt: Date.now(), updatedAt: Date.now(),
  };
  state.notes.push(note);
  qcNotebookId = nbId; // 记忆本次选择
  markNote(note.id);
  trackQuickCapture(note, ta);
  renderNotebooks();
  renderNotes();
  renderTags();
  renderQuickCapture();
  ta.focus();
}

// 捕获框自适应高度（1 行起，最高 6 行）
function autoGrowQuickCapture() {
  const ta = $('#qcText');
  if (!ta) return;
  ta.style.height = 'auto';
  ta.style.height = Math.min(ta.scrollHeight, 144) + 'px';
}

/* ---------- 语音速记（第二批：MediaRecorder → /api/ai/transcribe → 回填捕获框） ---------- */
let qcRecorder = null;
let qcRecTimer = 0;
let qcRecSeconds = 0;
let qcRecBusy = false;  // 重入守卫：getUserMedia 等 await 期间 qcRecorder 仍为 null，双击会开两路录音（审计）

function qcStopUi() {
  clearTimeout(qcRecTimer);
  qcRecTimer = 0;
  const st = $('#qcRecState');
  if (st) st.hidden = true;
  const mic = $('#qcMic');
  if (mic) mic.classList.remove('rec');
}

async function toggleQuickRecord() {
  if (qcRecorder && qcRecorder.state === 'recording') {
    qcRecorder.stop(); // onstop 里做转写
    return;
  }
  if (qcRecBusy) return;
  qcRecBusy = true;
  try {
    await startQuickRecord();
  } finally {
    qcRecBusy = false;
  }
}

async function startQuickRecord() {
  const mic = $('#qcMic');
  if (mic.dataset.voiceState === 'unknown') {
    await loadAiServerConfig();
    if (mic.dataset.voiceState === 'unknown') {
      toast('暂时无法读取语音服务状态，请稍后重试');
      return;
    }
  }
  if (mic.dataset.voiceState !== 'ready') {
    if (mic.dataset.canConfigure === 'true') {
      openChatSettings();
      toast('请在 AI 设置中填写语音转录接口、模型和 Key');
    } else toast('语音速记尚未配置，请联系管理员');
    return;
  }
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    toast(window.isSecureContext ? '此浏览器不支持录音，请使用较新的 Chrome、Edge 或 Safari' : '录音需要 HTTPS 或本机 localhost 访问');
    return;
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (e) {
    toast('无法访问麦克风：' + (e.name === 'NotAllowedError' ? '权限被拒绝' : e.message));
    return;
  }
  const mime = MediaRecorder.isTypeSupported('audio/webm') ? 'audio/webm' : '';
  const chunks = [];
  try {
    qcRecorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
  } catch (e) {
    stream.getTracks().forEach(t => t.stop());
    toast('录音初始化失败：' + e.message);
    return;
  }
  qcRecorder.ondataavailable = (e) => { if (e.data && e.data.size) chunks.push(e.data); };
  qcRecorder.onstop = async () => {
    stream.getTracks().forEach(t => t.stop());
    qcStopUi();
    const blob = new Blob(chunks, { type: qcRecorder.mimeType || 'audio/webm' });
    if (blob.size < 1000) { toast('录音太短，未转写'); return; }
    toast('转写中…（语音较长时约需几十秒）');
    try {
      const res = await fetch(API_BASE + '/api/ai/transcribe', {
        method: 'POST',
        headers: { 'Content-Type': blob.type || 'audio/webm', 'X-Jianji-CSRF': '1' },
        body: blob,
      });
      if (!res.ok) {
        let msg = 'HTTP ' + res.status;
        try { msg = (await res.json()).detail || msg; } catch (e) { /* 非 JSON */ }
        throw new Error(msg);
      }
      const d = await res.json();
      const ta = $('#qcText');
      if (!ta) return;
      const text = String(d.text || '').trim();
      ta.value = ta.value ? (ta.value.replace(/\s*$/, '') + '\n' + text) : text;
      autoGrowQuickCapture();
      ta.focus();
      toast('已转写 ' + text.length + ' 字，确认后点「记下」保存');
    } catch (e) {
      toast('转写失败：' + (e.message || ''));
    }
  };
  qcRecorder.start();
  qcRecSeconds = 0;
  const st = $('#qcRecState');
  if (st) st.hidden = false;
  if (mic) mic.classList.add('rec');
  const tick = () => {
    qcRecSeconds++;
    const t = $('#qcRecTime');
    if (t) t.textContent = Math.floor(qcRecSeconds / 60) + ':' + String(qcRecSeconds % 60).padStart(2, '0');
    if (qcRecSeconds >= 300) { qcRecorder.stop(); toast('录音已达 5 分钟上限，自动结束'); return; }
    qcRecTimer = setTimeout(tick, 1000);
  };
  qcRecTimer = setTimeout(tick, 1000);
  toast('录音中…再点麦克风结束');
}

// 剪藏书签（阶段3 C）：生成书签栏代码。
// 2026-11 安全专项自查 #4 改造：不再创建令牌、代码里也不再含令牌。旧版书签在**当前网页的
// 环境里**调 fetch 并带上可读写全部笔记的访问令牌——网页替换 window.fetch 就能读走它。
// 新版只做一件事：用新标签页打开简记自身页面，把内容经地址栏带进去，由简记回填到
// 快速捕获框、本人确认后保存（接收端见 clip-bridge.js）。全程只用已登录的浏览器会话。
async function genClipBookmark() {
  const ok = await uiConfirm({
    title: '生成剪藏书签？',
    message: '将给出一段书签栏代码：添加到浏览器书签后，在任意网页点一下，就会在新标签页打开简记，把 标题+选中文字+链接 带进快速捕获框，确认后点「记下」保存。书签代码里不含任何令牌，网页读不到你的简记凭据。',
    confirmText: '生成',
  });
  if (!ok) return;
  const base = (typeof API_BASE !== 'undefined' && API_BASE) ? API_BASE : '';
  // 内容走 base64url（中文安全；+ / 换成 - _ 以免在地址栏被解码成空格）；选中文字超长只带前 6000 字
  const code =
    "javascript:(function(){var n=6000,full=String(window.getSelection()),s=full.slice(0,n);" +
    "if(full.length>n)s+='\\n\\n（选中文字过长，只带上了前 '+n+' 字）';" +
    "var d=JSON.stringify({u:location.href,t:document.title,s:s});" +
    "open('" + base + "/?clip='+btoa(unescape(encodeURIComponent(d))).replace(/\\+/g,'-').replace(/\\//g,'_'),'_blank')})()";
  const box = $('#newTokenBox');
  box.hidden = false;
  box.innerHTML =
    '<b>书签代码</b>（浏览器书签栏右键「添加页面」，网址粘贴下面整段代码；之后在任意网页点一下即可剪藏）：<br>' +
    '<textarea class="bm-code-box" rows="4" readonly spellcheck="false"></textarea><br>' +
    '<button class="ghost-btn" id="btnBmCopy" style="margin-top:6px;padding:3px 12px">复制书签代码</button>' +
    '<div class="modal-info" style="margin-top:8px">如果你之前生成过旧版剪藏书签：它的代码里含有访问令牌明文，' +
    '网页可以读走。请换成这版新书签，并在下方令牌列表里删除名为「剪藏」的旧令牌。</div>';
  const ta = box.querySelector('textarea');
  ta.value = code;
  box.querySelector('#btnBmCopy').addEventListener('click', async () => {
    const done = await copyText(code);
    toast(done ? '已复制，去书签栏粘贴为网址' : '复制失败，请手动全选复制');
  });
}

// 每日笔记：打开今天那篇（标题=YYYY-MM-DD）；没有则用名为「每日笔记」的模板新建
async function openOrCreateDailyNote() {
  const d = new Date();
  const today = fmtDate(new Date());
  const exist = state.notes.find(n => n.title === today);
  if (exist) { openNote(exist.id); toast('打开今日笔记'); return; }
  let nbId = notebookById(qcNotebookId) ? qcNotebookId : currentNotebookId;
  if (!notebookById(nbId)) nbId = state.notebooks.length ? state.notebooks[0].id : '';
  if (!nbId) { toast('请先创建一个笔记本'); return; }
  let content = '';
  let tplFailed = false;
  try {
    const d2 = await apiFetch('/api/templates');
    const daily = (d2.items || []).find(t => t.name === '每日笔记');
    if (daily) {
      const d3 = await apiFetch('/api/templates/' + daily.id);
      content = (d3.template.content || '') + '\n';
    }
  } catch (e) { tplFailed = true; } // 模板读取失败不阻断，但结果要说出来（红线⑩）
  const note = {
    id: uid(), notebookId: nbId, title: today, content: '# ' + today + '\n\n' + content,
    titleEdited: true, tags: [], createdAt: Date.now(), updatedAt: Date.now(),
  };
  state.notes.push(note);
  currentNoteId = note.id;
  markNote(note.id);
  save();
  renderAll();
  showMobilePane('editor');
  if (JJEd.has()) JJEd.focusEnd();
  toast(tplFailed ? '模板加载失败，已创建空白笔记 ' + today : '已创建今日笔记 ' + today);
}

/* ------------------------- 绑定（由 events.js init() 调用） ------------------------- */
function initCaptureBindings() {
  // 阶段3：快速捕获（Ctrl+Enter 保存 / 输入自适应高度 / 笔记本切换记忆）
  $('#qcSend').addEventListener('click', saveQuickCapture);
  bindQuickCaptureFeedback();
  $('#qcText').addEventListener('keydown', (e) => {
    if (!e.isComposing && !e.repeat && (e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault();
      saveQuickCapture();
    }
  });
  $('#qcText').addEventListener('input', autoGrowQuickCapture);
  $('#qcNotebook').addEventListener('change', (e) => { qcNotebookId = e.target.value; });
  $('#qcMic').addEventListener('click', toggleQuickRecord);
  // 第二批：今日笔记
  $('#btnDaily').addEventListener('click', openOrCreateDailyNote);
}
