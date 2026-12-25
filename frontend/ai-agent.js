/* =========================================================================
 * 简记 · ai-agent.js —— AI 动手模式（Round44 提案制，design/round44-ai-agent.html）
 * 开关在会话栏「动手」：开启后提问走 /api/ai/agent，AI 除回答外产出结构化操作
 * 提案（六件套：标签/移动/新建/追加/改正文/回收站），气泡内出提案卡逐条勾选，
 * 执行所选才真改库（服务端单事务 + 前状态入 agent_ops 日志），可整批撤销。
 * 提案卡是会话内临时态（刷新后只保留文字消息，batchId 随卡片消失）。
 * ========================================================================= */
'use strict';

const AGENT_MODE_KEY = 'jianji.agent.mode';
let agentModeOn = false;   // 动手开关（本机持久化）
let agentBusy = false;     // 提案请求进行中（与 chatBusy 共用发送态）

function _agentModeStoreKey() {
  return typeof userStorageKey === 'function' ? userStorageKey(AGENT_MODE_KEY) : AGENT_MODE_KEY;
}

/* ---------- 操作摘要（业务术语；标题取真实笔记，杜绝模型编造的展示文案） ---------- */
function _agentActSummary(a) {
  const titles = (a.noteIds || []).map(id => {
    const n = typeof noteById === 'function' ? noteById(id) : null;
    return n ? (n.title || '无标题笔记') : null;
  }).filter(Boolean);
  const shown = titles.slice(0, 3).map(t => '「' + t + '」').join('、') + (titles.length > 3 ? ' 等' + titles.length + ' 篇' : '');
  if (a.op === 'tag') {
    const add = (a.add || []).map(t => '#' + t).join('、');
    const rm = (a.remove || []).map(t => '#' + t).join('、');
    return '给 ' + (shown || (a.noteIds || []).length + ' 篇笔记') + (add ? ' 加标签 ' + add : '') +
      (add && rm ? '，' : '') + (rm ? ' 删除标签 ' + rm : '');
  }
  if (a.op === 'move') {
    const nb = typeof notebookById === 'function' ? notebookById(a.notebookId) : null;
    return '把 ' + (shown || (a.noteIds || []).length + ' 篇笔记') + ' 移动到笔记本「' + (nb ? nb.name : '指定笔记本') + '」';
  }
  if (a.op === 'create') return '新建笔记「' + (a.title || '无标题') + '」' + ((a.tags || []).length ? '（标签 ' + a.tags.map(t => '#' + t).join('、') + '）' : '') + ((a.sourceNoteIds || []).length ? '（文末附来源 ' + a.sourceNoteIds.length + ' 篇）' : '');
  if (a.op === 'append') {
    const n = typeof noteById === 'function' ? noteById(a.noteId) : null;
    return '在「' + (n ? (n.title || '无标题笔记') : '指定笔记') + '」末尾追加一段文字';
  }
  if (a.op === 'content') {
    const n = typeof noteById === 'function' ? noteById(a.noteId) : null;
    return '重写「' + (n ? (n.title || '无标题笔记') : '指定笔记') + '」的正文（自动存历史版本）';
  }
  if (a.op === 'trash') return '删除 ' + (shown || (a.noteIds || []).length + ' 篇笔记') + '（进回收站，30 天内可恢复）';
  return '未知操作';
}

const _AGENT_OP_ICON = { tag: 'i-tag', move: 'i-folder', create: 'i-plus', append: 'i-file', content: 'i-edit', trash: 'i-trash' };

/* ---------- 提案卡渲染（checkbox 默认全选；执行/撤销状态原地切换） ---------- */
function agentTargetIds(actions) {
  return [...new Set(actions.flatMap(a => a.op === 'create' ? [] : a.noteIds || [a.noteId]))];
}

function agentProposalStates(actions, supplied) {
  // 新服务端返回读取时的快照。仅旧接口缺少此字段时，才采集展示瞬间的原文。
  if (supplied != null) return supplied;
  const entries = [];
  for (const id of agentTargetIds(actions)) {
    const n = noteById(id);
    if (n) entries.push([id, { title: n.title, content: n.content, tags: [...n.tags],
      notebookId: n.notebookId, updatedAt: n.updatedAt, deletedAt: n.deletedAt ?? null }]);
  }
  return Object.fromEntries(entries);
}

function agentUndoMessage(result) {
  if (!result.skipped) return '已撤销这批操作';
  const reasons = { changed: '内容已变化', missing_note: '笔记已移除',
    missing_snapshot: '缺少原始记录', missing_notebook: '原笔记本已移除' };
  const details = [...new Set((result.conflicts || []).map(c => reasons[c.reason] || '无法确认原版本'))];
  return '已撤销 ' + result.reverted + ' 项，跳过 ' + result.skipped + ' 项' +
    (details.length ? '（' + details.join('、') + '）' : '') + '。已保留后续修改。';
}

function _agentCard(container, reply, actions, supplied) {
  const states = agentProposalStates(actions, supplied);
  const epoch = saveEpoch;
  function checkEpoch() {
    if (epoch !== saveEpoch) throw new Error('账号状态已变化，请重新生成提案');
  }
  JianjiWorkspace.proposal(container, {
    reply, actions: actions.map(a => ({label:_agentActSummary(a), icon:_AGENT_OP_ICON[a.op] || 'i-bot'})),
    async apply(indexes) {
      checkEpoch();
      if (agentBusy) throw new Error('请等待当前回答完成');
      const chosen = indexes.map(i => actions[i]);
      const ids = agentTargetIds(chosen);
      if (ids.some(id => !Object.hasOwn(states, id))) throw new Error('缺少原始版本，请重新生成提案');
      if (ids.some(id => dirty.notes.has(id) || dirty.delNotes.has(id)) || savingBody) {
        throw new Error('请先同步当前改动，再执行提案');
      }
      const expectedStates = Object.fromEntries(ids.map(id => [id, states[id]]));
      try {
        const result = await apiFetch('/api/ai/agent/apply', {method:'POST', body:{actions:chosen, expectedStates}});
        checkEpoch();
        toast('已执行 ' + result.applied + ' 项操作');
        return result;
      } catch (e) {
        throw new Error(e.status === 409 ? '笔记已变化，请重新生成提案' : (e.message || '执行失败'));
      }
    },
    async undo(batchId) {
      checkEpoch();
      if (savingBody || hasPendingChanges()) throw new Error('请先同步当前修改，再撤销');
      const result = await apiFetch('/api/ai/agent/revert', {method:'POST', body:{batchId}});
      checkEpoch();
      const message = agentUndoMessage(result);
      toast(message);
      return message;
    },
    reload: () => reloadAllFromServer(),
  });
}

function initAgentBindings() {
  try { agentModeOn = localStorage.getItem(_agentModeStoreKey()) === '1'; } catch (e) { /* 隐私态 */ }
  const btn = document.getElementById('btnAgentMode');
  if (!btn) return;
  const sync = () => {
    btn.classList.toggle('on', agentModeOn);
    btn.setAttribute('aria-pressed', String(agentModeOn));
    btn.title = agentModeOn ? '动手模式已开启：AI 可提出整理操作，批准后执行' : '动手模式：让 AI 提出整理操作提案（批准后执行，可撤销）';
  };
  sync();
  btn.addEventListener('click', () => {
    agentModeOn = !agentModeOn;
    try { localStorage.setItem(_agentModeStoreKey(), agentModeOn ? '1' : '0'); } catch (e) { /* 隐私态 */ }
    sync();
    toast(agentModeOn ? '动手模式已开启：AI 的整理建议会以提案卡出现，批准才执行' : '动手模式已关闭');
  });
}
