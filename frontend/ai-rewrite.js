/* =========================================================================
 * 简记 · ai-rewrite.js
 * Round31 W2（design/round31-web-w2.html B 节）：AI 行内改写。
 * 入口=W1 浮动格式条 ✨ 键（events-toolbar.js 传入锁定的选区）；
 * 预设指令 chips + 自定义要求 → POST /api/ai/rewrite → 结果预览 →
 * 替换选区 / 插入到下方 / 复制 三选。Esc 两级取消：先回指令步，再关弹层。
 * 写回走 events-editfmt.js 的 editorInsert（execCommand，原生撤销栈安全）。
 * ========================================================================= */
'use strict';

let _rwEl = null;          // 弹层 DOM
let _rwSel = null;         // { start, end } 锁定的选区
let _rwBusy = false;

const _RW_PRESETS = [
  { label: '润色', instruction: '润色这段文字：表达更通顺、更有文气，不改变原意' },
  { label: '精简', instruction: '精简这段文字：去掉冗余，保留全部关键信息' },
  { label: '扩写', instruction: '扩写这段文字：补充细节与例证，使内容更充实' },
  { label: '改成列表', instruction: '把这段文字整理成 Markdown 无序列表，每条要点一行' },
  { label: '译成英文', instruction: '把这段文字翻译成地道的英文' },
];

function aiRewriteStart(saved) {
  if (!saved || saved.start === saved.end) { toast('先选中一段文字'); return; }
  if (!JJEd.has()) { toast('先选择或新建一篇笔记'); return; }
  _rwSel = { start: saved.start, end: saved.end };
  if (_rwEl) _rwEl.remove();
  _rwEl = _rwBuild();
  document.body.appendChild(_rwEl);
  _rwPosition();
  const first = _rwEl.querySelector('.rw-chip');
  if (first) first.focus();
}

function _rwBuild() {
  const el = document.createElement('div');
  el.className = 'rw-pop';
  el.innerHTML =
    '<div class="rw-lab">改写所选文字</div>' +
    '<div class="rw-chips">' +
    _RW_PRESETS.map((p, i) => '<button type="button" class="rw-chip' + (i === 0 ? ' on' : '') + '" data-i="' + i + '">' + p.label + '</button>').join('') +
    '</div>' +
    '<textarea class="rw-custom" rows="1" placeholder="自定义要求，如：语气更客观…（可选）"></textarea>' +
    '<div class="rw-actions"><button type="button" class="rw-go">✨ 生成</button></div>' +
    '<div class="rw-result" hidden></div>';
  // 指令选择
  let preset = 0;
  el.querySelector('.rw-chips').addEventListener('click', (e) => {
    const c = e.target.closest ? e.target.closest('.rw-chip') : null;
    if (!c) return;
    preset = Number(c.dataset.i);
    el.querySelectorAll('.rw-chip').forEach(x => x.classList.toggle('on', x === c));
  });
  el.querySelector('.rw-custom').addEventListener('input', () => {
    // 自定义输入优先：清掉预设高亮语义（生成时以自定义为准）
    const v = el.querySelector('.rw-custom').value.trim();
    el.querySelectorAll('.rw-chip').forEach(x => x.classList.toggle('on', !v && Number(x.dataset.i) === preset));
  });
  el.querySelector('.rw-go').addEventListener('click', () => _rwRun(el, preset));
  el.querySelector('.rw-custom').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); _rwRun(el, preset); }
  });
  el.addEventListener('mousedown', (e) => e.preventDefault()); // 防止点弹层时编辑器选区塌掉
  return el;
}

async function _rwRun(el, preset) {
  if (_rwBusy) return;
  if (!JJEd.has() || !_rwSel) return;
  const custom = el.querySelector('.rw-custom').value.trim();
  const instruction = custom || _RW_PRESETS[preset].instruction;
  const text = JJEd.getText().slice(_rwSel.start, _rwSel.end);
  const go = el.querySelector('.rw-go');
  const res = el.querySelector('.rw-result');
  _rwBusy = true;
  go.disabled = true;
  go.textContent = '生成中…';
  res.hidden = false;
  res.classList.remove('err');
  res.textContent = '正在改写…';
  try {
    const d = await apiFetch('/api/ai/rewrite', { method: 'POST', body: { text, instruction } });
    if (!res.isConnected) return;
    res.textContent = d.text || '（结果为空）';
    el.querySelector('.rw-actions').hidden = true;
    const foot = document.createElement('div');
    foot.className = 'rw-foot';
    foot.innerHTML =
      '<button type="button" class="rw-sec" data-act="copy">📋 复制</button>' +
      '<button type="button" class="rw-sec" data-act="below">⬇ 插入到下方</button>' +
      '<button type="button" class="rw-pri" data-act="replace">✓ 替换选区</button>';
    res.after(foot);
    foot.addEventListener('click', (e) => {
      const b = e.target.closest ? e.target.closest('[data-act]') : null;
      if (!b) return;
      _rwApply(b.dataset.act, d.text);
    });
  } catch (e) {
    if (!res.isConnected) return;
    res.classList.add('err');
    res.textContent = '改写失败：' + (e.message || '网络异常');
  } finally {
    _rwBusy = false;
    go.disabled = false;
    go.textContent = '✨ 生成';
  }
}

function _rwApply(act, text) {
  if (!JJEd.has() || !_rwSel) return;
  if (act === 'copy') {
    copyText(text).then(ok => toast(ok ? '已复制' : '复制失败，请手动选择复制'));
    return;
  }
  JJEd.focus();
  if (act === 'replace') {
    JJEd.replaceRange(_rwSel.start, _rwSel.end, text);
  } else { // below：选区末尾之后插入
    const at = _rwSel.end;
    JJEd.replaceRange(at, at, '\n\n' + text);
  }
  afterToolbarEdit();
  toast(act === 'replace' ? '已替换所选文字' : '已插入到下方');
  aiRewriteClose();
}

function aiRewriteClose() {
  if (_rwEl) { _rwEl.remove(); _rwEl = null; }
  _rwSel = null;
}

// Esc 两级取消：有结果先回指令步（重建弹层），否则整层关闭。
// 返回 true 表示吃掉了这次 Esc（供 events.js 全局 Esc 链最顶层调用）。
function aiRewriteEsc() {
  if (!_rwEl) return false;
  const result = _rwEl.querySelector('.rw-result');
  if (result && !result.hidden && !_rwBusy) {
    const sel = _rwSel;
    aiRewriteClose();
    aiRewriteStart(sel);
    return true;
  }
  if (!_rwBusy) aiRewriteClose();
  return true;
}

function _rwPosition() {
  if (!_rwEl) return;
  const r = JJEd.hostRect();
  const vw = window.innerWidth;
  let left = Math.min(r.right - 320, vw - 330);
  _rwEl.style.left = Math.max(8, left) + 'px';
  _rwEl.style.top = Math.max(8, r.top + 56) + 'px';
}
