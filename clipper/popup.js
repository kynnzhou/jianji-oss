/* 简记剪藏 · 弹窗逻辑（Chrome MV3）。
 * 凭据/目标记忆在 chrome.storage.local；页面抽取经 activeTab+scripting 注入
 * __jjCollectPage（自包含函数，不引用任何外部符号）；保存走开放 API
 * POST /api/open/v1/notes（notebookId 后端做归属校验+回退默认本）。 */
'use strict';

const $ = (s) => document.querySelector(s);

let state = {
  server: '',
  token: '',
  tabId: null,
  collected: null,   // __jjCollectPage 结果 {title,url,selection,text}
  mode: 'selection', // selection | page
  notebooks: [],
  tags: new Set(['剪藏']),
};

/* ==================== 页面抽取（注入函数：必须自包含） ==================== */
/* @extract-start */
function __jjCollectPage() {
  const sel = String(window.getSelection ? window.getSelection() : '').trim();
  const title = document.title || '';
  const url = location.href;
  const root = document.querySelector('article') || document.querySelector('main') || document.body;
  const clone = root.cloneNode(true);
  const kill = clone.querySelectorAll('script,style,noscript,iframe,nav,header,footer,aside,form,button,svg');
  kill.forEach((n) => n.remove());
  const blocks = [];
  clone.querySelectorAll('h1,h2,h3,h4,p,li,blockquote,pre').forEach((n) => {
    const raw = (n.textContent || '').replace(/\s+/g, ' ').trim();
    if (!raw) return;
    const tag = n.tagName.toLowerCase();
    if (tag === 'h1' || tag === 'h2' || tag === 'h3' || tag === 'h4') {
      blocks.push('#'.repeat(Number(tag[1])) + ' ' + raw);
    } else if (tag === 'li') {
      blocks.push('- ' + raw);
    } else if (tag === 'blockquote') {
      blocks.push('> ' + raw);
    } else if (tag === 'pre') {
      blocks.push('```\n' + (n.textContent || '').trim() + '\n```');
    } else {
      blocks.push(raw);
    }
  });
  // 嵌套容器会经 textContent 产生相邻重复：只保留首次
  const seen = [];
  for (const b of blocks) {
    if (seen.length === 0 || seen[seen.length - 1] !== b) seen.push(b);
  }
  return { title: title, url: url, selection: sel, text: seen.join('\n\n').slice(0, 50000) };
}
/* @extract-end */

/* 纯函数：由采集结果组装 Markdown（node 单测覆盖） */
/* @compose-start */
function __jjCompose(mode, collected) {
  const src = '> 来源：' + (collected.url || '');
  if (mode === 'selection' && collected.selection) {
    const quoted = collected.selection.split('\n').map((l) => '> ' + l).join('\n');
    return quoted + '\n\n' + src;
  }
  const body = (collected.text || '').trim() || '（未抽取到正文）';
  return src + '\n\n' + body;
}
/* @compose-end */

/* ==================== 存取与小工具 ==================== */
async function getStore(keys) { return chrome.storage.local.get(keys); }
function setStore(obj) { return chrome.storage.local.set(obj); }

function setConn(text, ok) {
  const el = $('#connState');
  el.textContent = text;
  el.className = 'st ' + (ok ? 'ok' : 'bad');
}

function showErr(id, msg) {
  const el = $(id);
  el.hidden = !msg;
  el.textContent = msg || '';
  if (msg) el.scrollIntoView({block: 'nearest'});
}

function api(path, options) {
  return fetch(state.server.replace(/\/+$/, '') + path, Object.assign({
    headers: { 'X-Access-Token': state.token, 'Content-Type': 'application/json' },
  }, options || {})).then(async (r) => {
    if (r.status === 401) throw new Error('令牌无效或已删除：请到设置重新粘贴');
    if (!r.ok) {
      let detail = 'HTTP ' + r.status;
      try { detail = (await r.json()).detail || detail; } catch (e) { /* 非 JSON */ }
      throw new Error(detail);
    }
    return r.json();
  });
}

/* ==================== 视图切换 ==================== */
function show(view) {
  ['viewMain', 'viewDone', 'viewSettings'].forEach((id) => { $('#' + id).hidden = id !== view; });
}

/* ==================== 初始化 ==================== */
document.addEventListener('DOMContentLoaded', async () => {
  const cfg = await getStore(['jj_server', 'jj_token', 'jj_notebook', 'jj_tags']);
  state.server = cfg.jj_server || '';
  state.token = cfg.jj_token || '';
  bindEvents();
  if (!state.server || !state.token) {
    show('viewSettings');
    $('#setServer').value = state.server;
    $('#connState').textContent = '未配置';
    $('#connState').className = 'st bad';
    return;
  }
  show('viewMain');
  $('#serverLabel').textContent = state.server.replace(/^https?:\/\//, '');
  await Promise.all([collectPage(), loadNotebooks()]);
});

async function collectPage() {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    state.tabId = tab && tab.id;
    const [res] = await chrome.scripting.executeScript({
      target: { tabId: state.tabId },
      func: __jjCollectPage,
    });
    state.collected = res.result || { title: '', url: '', selection: '', text: '' };
  } catch (e) {
    // 浏览器内部页（chrome://）等无法注入：降级为只有链接
    state.collected = { title: '', url: '', selection: '', text: '' };
    setConn('此页面无法剪藏，仅保存链接', false);
  }
  state.mode = state.collected.selection ? 'selection' : 'page';
  renderMode();
  renderTags();
}

function renderMode() {
  document.querySelectorAll('#modeSwitch [data-mode]').forEach((s) => {
    const active = s.dataset.mode === state.mode;
    s.classList.toggle('on', active);
    s.setAttribute('aria-pressed', String(active));
  });
  renderPreview();
}

function renderPreview() {
  if (!state.collected) return;
  const title = state.mode === 'selection' && state.collected.title
    ? '剪藏：' + state.collected.title
    : (state.collected.title || '剪藏：' + (state.collected.url || '网页'));
  if (!$('#noteTitle').value) $('#noteTitle').value = title;
  else if ($('#noteTitle').dataset.touched !== '1') $('#noteTitle').value = title;
  $('#noteBody').value = __jjCompose(state.mode, state.collected);
}

function renderTags() {
  const row = $('#tagRow');
  row.innerHTML = '';
  for (const t of state.tags) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'tag on';
    b.textContent = '#' + t;
    b.title = '点击移除';
    b.addEventListener('click', () => { state.tags.delete(t); renderTags(); });
    row.appendChild(b);
  }
}

async function loadNotebooks() {
  try {
    const d = await api('/api/open/v1/notebooks');
    state.notebooks = d.items || [];
    const sel = $('#nbSelect');
    sel.innerHTML = '';
    for (const nb of state.notebooks) {
      const o = document.createElement('option');
      o.value = nb.id;
      o.textContent = nb.name + '（' + (nb.noteCount || 0) + '）';
      sel.appendChild(o);
    }
    const cfg = await getStore(['jj_notebook']);
    if (cfg.jj_notebook && state.notebooks.some((n) => n.id === cfg.jj_notebook)) {
      sel.value = cfg.jj_notebook;
    }
    setConn('已连接 · ' + state.server.replace(/^https?:\/\//, ''), true);
  } catch (e) {
    $('#nbSelect').innerHTML = '<option value="">加载失败</option>';
    setConn('连接失败：' + e.message, false);
  }
}

/* ==================== 事件绑定 ==================== */
function bindEvents() {
  $('#modeSwitch').addEventListener('click', (e) => {
    const s = e.target.closest ? e.target.closest('button[data-mode]') : null;
    if (!s) return;
    state.mode = s.dataset.mode;
    renderMode();
  });
  $('#noteTitle').addEventListener('input', (e) => { e.target.dataset.touched = '1'; });

  $('#tagInput').addEventListener('keydown', (e) => {
    if (e.key !== 'Enter') return;
    const t = e.target.value.trim().replace(/^#/, '');
    if (t) { state.tags.add(t); renderTags(); }
    e.target.value = '';
  });

  $('#btnSettings').addEventListener('click', () => {
    $('#setServer').value = state.server;
    $('#setToken').value = '';
    showErr('#setErr', '');
    show('viewSettings');
  });
  $('#btnBack').addEventListener('click', () => { show('viewMain'); });

  $('#btnSaveSet').addEventListener('click', async () => {
    const server = $('#setServer').value.trim().replace(/\/+$/, '');
    const token = $('#setToken').value.trim();
    showErr('#setErr', '');
    if (!/^https?:\/\//.test(server)) { showErr('#setErr', '服务器地址要以 http:// 或 https:// 开头'); return; }
    if (!token) { showErr('#setErr', '请粘贴开放 API 令牌（jk8_ 开头）'); return; }
    const btn = $('#btnSaveSet');
    btn.disabled = true;
    btn.textContent = '测试连接…';
    try {
      const r = await fetch(server + '/api/open/v1/notebooks', { headers: { 'X-Access-Token': token } });
      if (r.status === 401) throw new Error('令牌无效：请回简记设置里重新生成/复制');
      if (!r.ok) throw new Error('HTTP ' + r.status);
      await setStore({ jj_server: server, jj_token: token });
      state.server = server;
      state.token = token;
      show('viewMain');
      $('#serverLabel').textContent = server.replace(/^https?:\/\//, '');
      await loadNotebooks();
    } catch (e) {
      showErr('#setErr', '连接失败：' + e.message);
    } finally {
      btn.disabled = false;
      btn.textContent = '测试连接并保存';
    }
  });

  $('#btnSave').addEventListener('click', async () => {
    const title = $('#noteTitle').value.trim() || '无标题笔记';
    const content = $('#noteBody').value;
    const notebookId = $('#nbSelect').value || '';
    const btn = $('#btnSave');
    btn.disabled = true;
    btn.textContent = '保存中…';
    showErr('#mainErr', '');
    try {
      const d = await api('/api/open/v1/notes', {
        method: 'POST',
        body: JSON.stringify({ title: title, content: content, tags: [...state.tags], notebookId: notebookId }),
      });
      await setStore({ jj_notebook: notebookId, jj_tags: [...state.tags] });
      $('#doneMsg').innerHTML = '《' + escapeHtml(title) + '》<br>已保存' + (nbName(notebookId) ? '到「' + nbName(notebookId) + '」' : '');
      $('#lnkOpen').onclick = () => chrome.tabs.create({ url: state.server.replace(/\/+$/, '/') });
      show('viewDone');
      setTimeout(() => window.close(), 3000);
    } catch (e) {
      showErr('#mainErr', '保存失败：' + e.message);
    } finally {
      btn.disabled = false;
      btn.textContent = '保存到简记';
    }
  });
}

function nbName(id) {
  const nb = state.notebooks.find((n) => n.id === id);
  return nb ? nb.name : '';
}

function escapeHtml(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}
