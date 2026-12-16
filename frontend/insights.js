/* =========================================================================
 * 简记 · insights.js（阶段二 2026-09-11）
 * 关系图谱（canvas 力导向） + 每日回顾（热力图） + 公开分享
 * ⚠️ 普通 <script> 共享全局作用域，加载顺序见 index.html。
 * ========================================================================= */
'use strict';

/* ======================= 关系图谱（全屏 canvas） ======================= */
/* ======================= 每日回顾（热力图 + 统计） ======================= */

async function openReview(force) {
  $('#reviewModal').hidden = false;
  const body = $('#reviewBody');
  const epoch = saveEpoch;
  body.innerHTML = '<div class="trash-empty">加载中…</div>';
  try {
    const d = await apiFetch('/api/stats/daily');
    if (epoch === saveEpoch) renderReview(d, force);
  } catch (e) {
    body.innerHTML = '<div class="trash-empty">加载失败：' + esc(e.message || '') + '</div>';
  }
}

function renderReview(d, keepRandom) {
  const body = $('#reviewBody');
  const dayMap = new Map((d.days || []).map(x => [x.day, x.count]));
  // 连续记录天数：从今天（若今天还没记则从昨天）往回数
  let streak = 0;
  const cur = new Date();
  if (!dayMap.get(fmtDate(cur))) cur.setDate(cur.getDate() - 1);
  while (dayMap.get(fmtDate(cur))) { streak++; cur.setDate(cur.getDate() - 1); }

  // 近一年热力图：371 天（53 周）按周列排布，周一为每列首行
  let cells = '';
  const today = new Date();
  for (let i = 370; i >= 0; i--) {
    const day = new Date(today.getFullYear(), today.getMonth(), today.getDate() - i);
    const key = fmtDate(day);
    const c = dayMap.get(key) || 0;
    const level = c >= 7 ? 'l4' : c >= 4 ? 'l3' : c >= 2 ? 'l2' : c >= 1 ? 'l1' : '';
    cells += '<div class="hm-cell ' + level + '" title="' + key + ' · ' + c + ' 篇"></div>';
  }

  const todayCount = d.todayCount ?? dayMap.get(fmtDate(today)) ?? (d.today || []).length;
  const fmtChars = d.totalChars >= 10000 ? (d.totalChars / 10000).toFixed(1) + ' 万' : String(d.totalChars);
  let html =
    '<div class="stat-cards">' +
      '<div class="stat-card"><div class="n">' + d.totalNotes + '</div><div class="l">笔记总数</div></div>' +
      '<div class="stat-card"><div class="n">' + fmtChars + '</div><div class="l">总字数</div></div>' +
      '<div class="stat-card"><div class="n">' + streak + ' 天</div><div class="l">连续记录</div></div>' +
      '<div class="stat-card"><div class="n">' + Number(todayCount) + '</div><div class="l">今日新建</div></div>' +
    '</div>' +
    '<div class="heatmap">' + cells + '</div>' +
    '<div class="hm-legend">近一年 · 颜色越深当天记录越多（悬停显示日期与篇数）</div>' +
    '<div class="review-block"><h4>今日新建' + (todayCount > d.today?.length ? '（最近 ' + d.today.length + ' 篇）' : '') + '</h4>' +
      ((d.today || []).length
        ? d.today.map(it => reviewItemHtml(it.id, it.title, fmtTime(it.createdAt))).join('')
        : '<div class="backlink-empty">今天还没有新笔记</div>') +
    '</div>' +
    '<div class="review-block"><h4>随机回顾 <button class="ghost-btn sm" id="btnRandomRefresh">换一批</button></h4>' +
      ((d.random || []).length
        ? d.random.map(it => reviewItemHtml(it.id, it.title, relativeTime(it.updatedAt))).join('')
        : '<div class="backlink-empty">暂无 7 天前记录的旧笔记</div>') +
    '</div>';
  body.innerHTML = html;
  body.dataset.loaded = '1';
  body.querySelectorAll('.review-item').forEach(el => {
    el.addEventListener('click', () => { $('#reviewModal').hidden = true; openNote(el.dataset.id); });
  });
  const rb = body.querySelector('#btnRandomRefresh');
  if (rb) rb.addEventListener('click', () => openReview(true));
}

function reviewItemHtml(id, title, meta) {
  return '<button class="review-item" data-id="' + esc(id) + '"><span class="t">' + esc(title || '无标题笔记') + '</span><span class="d">' + esc(meta) + '</span></button>';
}

/* ======================= 公开分享 ======================= */

// 剪贴板写入：优先 Clipboard API（需 https/localhost），失败降级 execCommand（局域网 http）
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (e) {
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      return ok;
    } catch (e2) {
      return false;
    }
  }
}

async function openShareModal() {
  const note = currentNote();
  if (!note) { toast('先选择一篇笔记'); return; }
  $('#shareNoteTitle').textContent = note.title;
  $('#shareStatus').textContent = '查询分享状态…';
  $('#shareRow').hidden = true;
  $('#btnShareCreate').hidden = true;
  $('#btnShareRevoke').hidden = true;
  $('#shareExpRow').hidden = true;   // 效率批：有效期选择（查询到「未分享」才显示）
  $('#shareModal').hidden = false;
  try {
    const d = await apiFetch('/api/notes/' + note.id + '/share');
    renderShareStatus(d);
  } catch (e) {
    $('#shareStatus').textContent = '查询失败：' + (e.message || '');
  }
}

function renderShareStatus(d) {
  const status = $('#shareStatus');
  const expRow = $('#shareExpRow');
  const passRow = $('#sharePassRow');
  if (d.shared) {
    // 效率批：展示有效期（永久链接不显示到期行）
    let expText = '';
    if (d.expiresAt) {
      const exp = new Date(d.expiresAt);
      const gone = d.expiresAt < Date.now();
      expText = ' · ' + (gone ? '已于 ' : '有效期至 ') + fmtDateTime(exp) + (gone ? ' 过期' : '');
    }
    // 批2-B：浏览量 + 密码状态（改密码需先撤销再重建）
    const viewsText = ' · 已被浏览 ' + (d.views || 0) + ' 次';
    const passText = d.hasPassword ? ' · 访问密码：已设置' : '';
    status.innerHTML = '<span class="share-on">● 分享中</span> · 创建于 ' + fmtDateTime(d.createdAt) +
      expText + passText + viewsText + ' · 链接指向的内容始终为笔记最新版，撤销即失效';
    $('#shareUrl').textContent = location.origin + '/share.html?t=' + d.token;
    $('#shareRow').hidden = false;
    $('#btnShareCreate').hidden = true;
    $('#btnShareRevoke').hidden = false;
    if (expRow) expRow.hidden = true;
    if (passRow) passRow.hidden = true;
  } else {
    status.textContent = '尚未分享。创建链接后，任何拿到链接的人都能只读查看这篇笔记（看不到你的其他笔记）。';
    $('#shareRow').hidden = true;
    $('#btnShareCreate').hidden = false;
    $('#btnShareRevoke').hidden = true;
    if (expRow) expRow.hidden = false; // 创建前可选有效期
    if (passRow) { passRow.hidden = false; $('#sharePass').value = ''; }
  }
}

async function shareCreate() {
  const note = currentNote();
  if (!note) return;
  // 效率批：按下拉选择传有效期（7/30 天；永久 = 不带字段）
  const expSel = $('#shareExp');
  const days = expSel && expSel.value ? Number(expSel.value) : null;
  const body = days ? { expiresInDays: days } : {};
  // 批2-B：可选访问密码（至少 6 位，服务端二次校验；位数与服务端 SHARE_PASS_MIN_LEN 一致）
  const pass = ($('#sharePass') && $('#sharePass').value.trim()) || '';
  if (pass) {
    if (pass.length < 6) { toast('访问密码至少 6 位'); return; }
    body.password = pass;
  }
  try {
    const d = await apiFetch('/api/notes/' + note.id + '/share', { method: 'POST', body });
    renderShareStatus({ shared: true, token: d.token, createdAt: d.createdAt,
                        expiresAt: d.expiresAt, hasPassword: d.hasPassword, views: 0 });
    const url = location.origin + '/share.html?t=' + d.token;
    toast((await copyText(url)) ? '链接已创建并复制' : '链接已创建，请手动复制');
  } catch (e) {
    toast(e.message || '创建失败');
  }
}

async function shareCopy() {
  const ok = await copyText($('#shareUrl').textContent);
  toast(ok ? '已复制' : '复制失败，请手动选择复制');
}

async function shareRevoke() {
  const note = currentNote();
  if (!note) return;
  const ok = await uiConfirm({
    title: '撤销分享？',
    message: '公开链接将立即失效。', danger: true, confirmText: '撤销',
  });
  if (!ok) return;
  try {
    await apiFetch('/api/notes/' + note.id + '/share', { method: 'DELETE' });
    renderShareStatus({ shared: false });
    toast('已撤销，链接已失效');
  } catch (e) {
    toast(e.message || '撤销失败');
  }
}

/* ======================= AI 助手（阶段三，按需触发） ======================= */

async function runAiAssist() {
  const note = currentNote();
  if (!note) { toast('先选择一篇笔记'); return; }
  const btn = $('#btnAiAssist');
  btn.disabled = true;
  btn.textContent = 'AI…';
  const old = $('#aiAssistBar');
  if (old) old.remove();
  try {
    const d = await apiFetch('/api/ai/assist', { method: 'POST', body: { noteId: note.id } });
    const bar = document.createElement('div');
    bar.className = 'ai-assist-bar';
    bar.id = 'aiAssistBar';
    const chips = (d.tags || []).map((t, i) =>
      '<span class="sug' + (i < 2 ? ' on' : '') + '" data-tag="' + esc(t) + '">#' + esc(t) + '</span>').join('');
    bar.innerHTML =
      '<div class="hd"><span>AI 助手（' + esc((typeof aiSessionModel === 'string' && aiSessionModel) || '默认模型') + '）</span><span style="flex:1"></span>' +
      '<button class="ghost-btn sm" data-act="close"><svg class="ic ic-in"><use href="#i-x"/></svg>收起</button></div>' +
      '<div><b>摘要：</b>' + esc(d.summary || '（无摘要）') + '</div>' +
      '<div class="tags">建议标签：' + (chips || '<span style="font-size:11px;color:var(--text-2)">无</span>') + '</div>' +
      '<div class="acts">' +
        '<button class="ghost-btn sm" data-act="adopt">采纳选中的标签</button>' +
        '<button class="ghost-btn sm" data-act="insert">把摘要插入正文</button>' +
        '<button class="ghost-btn danger sm" data-act="ignore">忽略</button>' +
      '</div>';
    const top = document.querySelector('#editorBody .editor-top');
    (top || $('#editorBody')).appendChild(bar);
    bar.querySelectorAll('.sug').forEach(s => s.addEventListener('click', () => s.classList.toggle('on')));
    bar.querySelector('[data-act="close"]').addEventListener('click', () => bar.remove());
    bar.querySelector('[data-act="ignore"]').addEventListener('click', () => bar.remove());
    bar.querySelector('[data-act="adopt"]').addEventListener('click', () => {
      const picked = Array.from(bar.querySelectorAll('.sug.on')).map(s => s.dataset.tag);
      const cur = currentNote();
      if (!cur) return;
      cur.tags = cur.tags || [];
      let added = 0;
      for (const t of picked) if (!cur.tags.includes(t)) { cur.tags.push(t); added++; }
      if (added) {
        cur.updatedAt = Date.now();
        markNote(cur.id);
        save();
        renderTagChips(cur);
        renderTags();
        toast('已采纳 ' + added + ' 个标签');
      } else {
        toast('没有新增标签');
      }
      bar.remove();
    });
    bar.querySelector('[data-act="insert"]').addEventListener('click', () => {
      const cur = currentNote();
      if (!cur || !d.summary) return;
      if (JJEd.has()) {
        insertAtCursor('> AI 摘要：' + d.summary + '\n');
        afterContentChanged();
      }
      toast('摘要已插入正文');
      bar.remove();
    });
  } catch (e) {
    toast('AI 助手失败：' + (e.message || ''));
  } finally {
    btn.disabled = false;
    btn.textContent = 'AI';
  }
}
