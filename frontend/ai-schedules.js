/* =========================================================================
 * 简记 · ai-schedules.js —— AI 定时任务管理卡（Round62，design/round62-ai-schedules.html）
 * 复用 shared.js（esc/fmtDateTime）与 api.js（apiFetch）；由 users.js acSwitchTab('ai')
 * 唯一驱动加载，登出由 users.js clearAiSchedulesUi() 清理状态防串号。
 * ========================================================================= */
'use strict';

let _aiSchedMounted = false;
let _aiSchedEpoch = 0;

function clearAiSchedulesUi() {
  _aiSchedEpoch++;
  _aiSchedMounted = false;
  const root = typeof $ === 'function' ? $('#aiSchedules') : null;
  if (root) {
    root._aiSchedReload = null;
    root.replaceChildren();
  }
}

function loadAiSchedules() {
  const root = typeof $ === 'function' ? $('#aiSchedules') : null;
  if (!root || typeof mountAiSchedules !== 'function') return;
  if (!_aiSchedMounted || typeof root._aiSchedReload !== 'function') {
    _aiSchedMounted = true;
    mountAiSchedules(root, (path, opts) => apiFetch(path, opts));
    return;
  }
  root._aiSchedReload();
}

function mountAiSchedules(root, request) {
  const base = '/api/ai/tasks';
  const states = { active: '已启用', paused: '已停用', completed: '已完成', cancelled: '已取消' };
  const results = { running: '运行中', success: '成功', failed: '失败', skipped: '已跳过', cancelled: '已取消' };
  const examples = [
    ['单次', '明天 09:00 汇总会议准备事项'], ['间隔', '每隔 2 小时汇总新增待办'],
    ['每天', '每天 08:30 整理昨日笔记'], ['每周', '每周五下午 6 点总结本周笔记'],
    ['每月', '每月 1 日 09:00 回顾上月项目进度'],
  ];
  let tasks = [], ended = false, busy = false, ready = false, draft = '', preview = null;
  let panel = '', selected = '', runs = [], message = '', error = '', focusReturn = 'new';
  const sessionEpoch = _aiSchedEpoch;
  let reqSeq = 0;
  const host = document.createElement('div');
  host.className = 'ai-schedules';
  root.replaceChildren(host);
  const get = s => host.querySelector(s);
  const isEnded = t => t.status === 'completed' || t.status === 'cancelled';
  const icon = id => `<svg class="ic" aria-hidden="true"><use href="#i-${id}"/></svg>`;
  function button(action, text, cls = '', tip = text, symbol = '') {
    return `<button type="button" class="ghost-btn ${cls}" data-sched="${action}" title="${esc(tip)}">${symbol ? icon(symbol) : ''}${esc(text)}</button>`;
  }
  function notice() {
    if (error) return `<div role="alert" class="modal-info settings-note-warn">${esc(error)}</div>`;
    return message ? `<p role="status" class="sched-feedback">${esc(message)}</p>` : '';
  }
  function composer() {
    if (panel === 'review') {
      const { task, summary } = preview;
      return `<div class="sched-detail"><strong tabindex="-1">确认任务</strong>
        <div class="modal-info"><b>${esc(summary)}</b> · 按服务器时间执行
          <p class="sched-prompt">${esc(task.prompt)}</p></div>
        <p>启用后，每次运行都会使用 AI 额度，在你的笔记中生成一篇新笔记。</p>
        ${notice()}<div class="sched-actions">${button('edit', '返回修改')}
        ${button('save', '创建但停用')}${button('activate', '确认并启用', 'primary', '创建任务并按计划执行', 'check')}</div></div>`;
    }
    return `<div class="sched-detail"><label class="settings-field">想让 AI 什么时候做什么？
      <textarea class="settings-textarea" rows="2" maxlength="2200" placeholder="例如：每周五下午 6 点总结本周笔记">${esc(draft)}</textarea></label>
      <div class="sched-examples">试用示例${examples.map(([name, text], i) => button('ex' + i, name, 'sm', text)).join('')}</div>
      <p>请先写时间，再写要生成的笔记内容。预览不会创建任务。</p>${notice()}
      <div class="sched-actions">${button('back', '取消')}${button('preview', '预览任务', 'primary', '先核对周期和任务内容')}</div></div>`;
  }
  function runResult(run) {
    return `<span class="sched-${esc(run.status)}">${esc(results[run.status] || '未知状态')}</span>`;
  }
  function details(task) {
    if (panel === 'cancel') return `<div class="modal-info settings-note-warn sched-detail">
      <strong tabindex="-1">确定取消「${esc(task.title)}」？</strong>
      <p>取消后无法重新启用。已生成的笔记和运行记录会保留。</p>${notice()}
      <div class="sched-actions">${button('back', '保留任务')}${button('remove', '确认取消任务', 'danger')}</div></div>`;
    if (panel !== 'runs') return notice();
    return `<div class="modal-info sched-detail"><strong tabindex="-1">运行记录</strong>
      <p class="sched-prompt">${esc(task.prompt)}</p>${notice()}
      ${runs.map(r => `<div class="sched-run"><div class="sched-run-head"><span>${runResult(r)}　${fmtDateTime(r.startedAt || r.scheduledAt)}</span>
        ${r.noteId ? `<button type="button" class="ghost-btn sm" data-sched="open-note" data-noteid="${esc(r.noteId)}" title="打开这次生成的笔记">${icon('file')}查看笔记</button>` : ''}</div>
        <p>${esc(r.message || (r.noteId ? '已生成笔记' : ''))}</p></div>`).join('') || (!error ? '<p>还没有运行记录。</p>' : '')}
      <div class="sched-actions">${button('back', '收起')}${button('runs', '刷新记录', '', '重新读取该任务的运行记录', 'sync')}</div></div>`;
  }
  function row(t) {
    const opened = selected === t.id;
    const history = opened && panel === 'runs';
    const last = t.lastRun;
    return `<article data-task="${esc(t.id)}"><div class="sched-line">
      <div class="sched-main"><strong>${esc(t.title)}</strong><span class="sched-${esc(t.status)}">${esc(states[t.status] || t.status)}</span>
      <p>${esc(t.summary)}${t.nextRunAt ? ' · 下次 ' + fmtDateTime(t.nextRunAt) : ''}</p>
      <p>${last ? '上次 ' + fmtDateTime(last.startedAt || last.scheduledAt) + '　' + runResult(last) : '尚未运行'}</p></div>
      <div class="sched-actions">${button(history ? 'back' : 'runs', history ? '收起记录' : '运行记录', '', '查看「' + t.title + '」的运行记录')}
      ${isEnded(t) ? '' : button('toggle', t.enabled ? '停用' : '启用', 'on', t.enabled ? '停止执行，之后可重新启用' : '按当前计划重新开始执行') + button('cancel', '取消任务', '', '永久取消，保留运行记录')}</div>
      </div>${opened ? details(t) : ''}</article>`;
  }
  function render(focus) {
    if (sessionEpoch !== _aiSchedEpoch || host.parentNode !== root) return;
    const writing = panel === 'edit' || panel === 'review';
    const list = tasks.filter(t => isEnded(t) === ended);
    const count = tasks.filter(t => t.enabled).length;
    const empty = ended ? '没有已结束的任务。' : '还没有待执行的任务。点击“新建任务”安排第一次运行。';
    host.innerHTML = `<div class="settings-card-head"><div><h4>AI 定时任务</h4>
      <p>${ready ? `${count} 个已启用 · ` : ''}按服务器时间执行，任务单独保存。</p></div>
      ${writing ? button('back', '返回列表') : button('new', '新建任务', 'primary', '用一句话安排任务', 'plus')}</div>
      ${writing ? composer() : `<div class="sched-tools">
        ${button('current', '当前任务 ' + tasks.filter(t => !isEnded(t)).length, ended ? '' : 'on')}
        ${button('ended', '已结束 ' + tasks.filter(isEnded).length, ended ? 'on' : '')}
        ${button('reload', '刷新', '', '重新读取任务列表', 'sync')}</div>
        ${!selected ? notice() : ''}${list.map(row).join('') || (ready ? `<p class="modal-info">${empty}</p>` : '')}`}`;
    if (!focus) return;
    const scope = Array.from(host.querySelectorAll('article')).find(el => el.dataset.task === selected) || host;
    const target = get('textarea, .sched-detail strong[tabindex]') || scope.querySelector(`[data-sched="${focus}"]`) || get('[data-sched="new"]');
    target?.focus();
    (get('[role="alert"], [role="status"]') || target)?.scrollIntoView?.({ block: 'nearest' });
  }
  function reset() {
    panel = selected = message = error = '';
    preview = null;
    runs = [];
  }
  async function act(action, id = '', noteId = '') {
    if (action === 'open-note' && noteId) {
      const modal = $('#userManageModal');
      if (modal) modal.hidden = true;
      if (typeof selectNote === 'function') selectNote(noteId);
      return;
    }
    if (busy) return;
    const task = tasks.find(t => t.id === id);
    const path = base + '/' + encodeURIComponent(id);
    let focus = action;
    message = error = '';
    if (action === 'back' || action === 'edit') {
      if (panel === 'review' && action === 'edit') panel = 'edit';
      else {
        focus = focusReturn;
        reset();
        selected = id;
      }
      render(focus);
      return;
    }
    if (action.startsWith('ex')) {
      draft = examples[Number(action.slice(2))][1];
      render(action);
      return;
    }
    if (action === 'new' || action === 'cancel' || action === 'current' || action === 'ended') {
      reset();
      if (action === 'new') { panel = 'edit'; focusReturn = action; }
      else if (action === 'cancel') { selected = id; panel = action; focusReturn = action; }
      else ended = action === 'ended';
      render(action);
      return;
    }
    busy = true;
    host.setAttribute('aria-busy', 'true');
    const anchor = task ? Array.from(host.querySelectorAll('article')).find(el => el.dataset.task === id) : host;
    const status = document.createElement('p');
    status.className = 'sched-feedback';
    status.setAttribute('role', 'status');
    status.textContent = action === 'reload' || action === 'runs' ? '正在读取…' : '正在处理…';
    anchor?.append(status);
    host.querySelectorAll('button,textarea').forEach(el => { el.disabled = true; });
    const seq = ++reqSeq;
    try {
      if (action === 'reload') {
        reset();
        const res = await request(base);
        if (seq !== reqSeq || sessionEpoch !== _aiSchedEpoch) return;
        tasks = res.tasks || [];
        focus = ready ? 'reload' : '';
        ready = true;
      } else if (action === 'preview') {
        if (!draft.trim()) throw new Error('请先写明时间和任务，或选择一个示例。');
        const res = await request(base + '/preview', { method: 'POST', body: { text: draft.trim() } });
        if (seq !== reqSeq || sessionEpoch !== _aiSchedEpoch) return;
        preview = res;
        panel = 'review';
      } else if (action === 'save' || action === 'activate') {
        const { title, prompt: taskPrompt, schedule } = preview.task;
        const body = { title, prompt: taskPrompt, schedule, confirmed: true, enabled: action === 'activate' };
        const created = (await request(base, { method: 'POST', body })).task;
        if (seq !== reqSeq || sessionEpoch !== _aiSchedEpoch) return;
        tasks.unshift(created);
        reset();
        ended = false;
        draft = '';
        selected = created.id;
        message = created.enabled ? '已创建并启用任务。' : '已创建任务，启用后才会执行。';
        focus = 'toggle';
      } else if (action === 'runs') {
        reset();
        selected = id;
        panel = focusReturn = 'runs';
        const res = await request(path + '/runs');
        if (seq !== reqSeq || sessionEpoch !== _aiSchedEpoch) return;
        runs = res.runs || [];
      } else if (action === 'toggle' || action === 'remove') {
        const cancel = action === 'remove';
        const opts = cancel ? { method: 'DELETE' } : { method: 'PATCH', body: { enabled: !task.enabled } };
        const updated = (await request(path, opts)).task;
        if (seq !== reqSeq || sessionEpoch !== _aiSchedEpoch) return;
        tasks[tasks.indexOf(task)] = updated;
        reset();
        selected = cancel ? '' : id;
        message = cancel ? `已取消「${task.title}」。可在“已结束”查看记录。` : updated.enabled ? '已启用任务。' : '已停用任务，可随时重新启用。';
        focus = cancel ? 'ended' : 'toggle';
      }
    } catch (err) {
      if (seq !== reqSeq || sessionEpoch !== _aiSchedEpoch) return;
      if (action === 'toggle') { reset(); selected = id; }
      error = err.message || '操作失败，请重试。';
    } finally {
      busy = false;
      host.removeAttribute('aria-busy');
      if (host.parentNode === root) render(focus);
    }
  }
  root._aiSchedReload = () => { if (!busy) act('reload'); };
  host.addEventListener('input', e => { if (e.target.matches('textarea')) draft = e.target.value; });
  host.addEventListener('click', e => {
    const btn = e.target.closest('[data-sched]');
    if (btn) act(btn.dataset.sched, btn.closest('article')?.dataset.task, btn.dataset.noteId || '');
  });
  host.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || e.isComposing || (!panel && !busy)) return;
    e.preventDefault();
    e.stopPropagation();
    act(panel === 'review' ? 'edit' : 'back', selected);
  });
  render();
  act('reload');
}
