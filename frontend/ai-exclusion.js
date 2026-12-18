/* =========================================================================
 * 简记 · ai-exclusion.js
 * 「不参与 AI」单篇开关的前端（Round51，design/round51-note-ai-exclusion.html 方案 A）。
 * 收口约定（AGENTS 12）：
 *   · 写入口只有 setAiExcluded(ids, on)——右键菜单 / 编辑器「更多」/ 多选工具条 / AI 面板提示条都调它；
 *   · 界面联动只有 renderAiExclusion()——renderEditor() 末尾调用（切笔记、开关变化、整页重绘都会走到），
 *     列表标记、「更多」菜单、AI 面板提示条、AI 改写入口的状态都由它统一驱动，别处不再写分支。
 * 服务端才是硬保证（检索 / 摘要 / 向量 / 外部接口各自过滤，见 main.py 的 AI_VISIBLE_SQL）；
 * 这里负责让入口状态说实话：被挡掉的动作要么藏起、要么就地写明原因。
 * ========================================================================= */
'use strict';

const AI_EXCLUDED_TOAST = '已设为「不参与 AI」：问答、摘要、标签建议、语义检索和周报都不会再读取它';

function notebookAiExcluded(nbOrId) {
  const nb = typeof nbOrId === 'string' ? notebookById(nbOrId) : nbOrId;
  return !!(nb && nb.aiExcluded);
}

function noteSelfAiExcluded(n) {
  return !!(n && n.aiExcluded);
}

function noteAiExcluded(n) {
  return !!(n && (n.aiExcluded || notebookAiExcluded(n.notebookId)));
}

// 一批笔记是否全部已设为「不参与 AI」（多选工具条据此决定按钮是「设为」还是「恢复」）
function allAiExcluded(ids) {
  const list = ids || [];
  return list.length > 0 && list.every((id) => noteSelfAiExcluded(noteById(id)));
}

function selAiExcludeLabel(ids) {
  return allAiExcluded(ids) ? '恢复参与 AI' : '不参与 AI';
}

// 列表行上的标记：图标 + 文字，不裸用图标（noteRowInnerHtml 的单一数据源在 render.js，这里只出这一段）
function aiExcludedMarkHtml(n) {
  if (noteSelfAiExcluded(n)) {
    return '<span class="no-ai-mark" title="不参与 AI：不会发给 AI，外部应用也读不到"><svg class="ic"><use href="#i-shield"/></svg>不参与 AI</span>';
  }
  if (noteAiExcluded(n)) {
    return '<span class="no-ai-mark" title="所在笔记本已设为不参与 AI"><svg class="ic"><use href="#i-shield"/></svg>随本不参与 AI</span>';
  }
  return '';
}

// 笔记本栏护盾标记（整本不参与 AI）
function notebookAiExcludedMarkHtml(nb) {
  return notebookAiExcluded(nb)
    ? '<span class="nb-noai-mark" title="整本不参与 AI：问答、摘要、语义检索与外部应用均不会读取"><svg class="ic"><use href="#i-shield"/></svg>不参与 AI</span>'
    : '';
}

// 笔记本级「不参与 AI」开关：成功后就地更新笔记本对象并提示可撤销
async function setNotebookAiExcluded(nbId, on) {
  const nb = notebookById(nbId);
  if (!nb) return false;
  const target = !!on;
  try {
    await apiFetch('/api/notebooks/' + nbId + '/ai-excluded', { method: 'PUT', body: { excluded: target } });
    nb.aiExcluded = target;
    renderAll();
    toastAction(
      target
        ? '已将笔记本「' + nb.name + '」设为「不参与 AI」：整本笔记不会再发给 AI 或开放接口'
        : '已恢复笔记本「' + nb.name + '」参与 AI',
      '撤销',
      () => setNotebookAiExcluded(nbId, !target),
    );
    return true;
  } catch (err) {
    toast(err.message || '操作失败');
    return false;
  }
}

// 设为 / 取消「不参与 AI」。成功后就地更新本地笔记对象（服务端已是这个状态），提示可撤销。
// 逐篇提交：成功的与失败的都要说——部分失败时不留「全部成功」的错觉。
async function setAiExcluded(ids, on) {
  const list = [...new Set(ids || [])].filter((id) => noteById(id));
  if (!list.length) return false;
  const target = !!on;
  const okIds = [], failed = [];
  for (const id of list) {
    try {
      await apiFetch('/api/notes/' + id + '/ai-excluded', { method: 'PUT', body: { excluded: target } });
      const n = noteById(id);
      if (n) n.aiExcluded = target;
      okIds.push(id);
    } catch (err) {
      failed.push(err.message || '操作失败');
    }
  }
  const verb = target ? '设置' : '恢复';
  if (!okIds.length) {
    toast(list.length === 1 ? failed[0] : `有 ${failed.length} 篇没能${verb}：${failed[0]}`);
    return false;
  }
  renderAll();
  const one = okIds.length === 1 && !failed.length; // 有失败的篇时用带篇数的说法，两边对得上
  const done = target
    ? (one ? AI_EXCLUDED_TOAST : `已把 ${okIds.length} 篇设为「不参与 AI」：问答、摘要、语义检索和周报都不会再读取它们`)
    : (one ? '已恢复参与 AI' : `已恢复 ${okIds.length} 篇参与 AI`);
  toastAction(
    failed.length ? `${done}；另有 ${failed.length} 篇没能${verb}（${failed[0]}）` : done,
    '撤销',
    () => setAiExcluded(okIds, !target),
  );
  return true;
}

function renderAiExclusion() {
  const note = currentNote();
  const selfOff = noteSelfAiExcluded(note);
  const nbOff = !selfOff && notebookAiExcluded(note && note.notebookId);
  const off = selfOff || nbOff;
  // ① 编辑器「更多」：AI 摘要按钮禁用，原因写在菜单里（禁用项自己不会解释）；开关项文字随之翻转
  const assist = $('#btnAiAssist');
  if (assist) assist.disabled = off;
  const hint = $('#aiExcludeHint');
  if (hint) {
    hint.hidden = !off;
    hint.textContent = nbOff
      ? '所在笔记本已设为「不参与 AI」，这篇笔记不会发给 AI'
      : '已设为「不参与 AI」，这篇笔记不会发给 AI';
  }
  const toggle = $('#btnAiExclude');
  if (toggle) {
    toggle.innerHTML = '<svg class="ic"><use href="#i-shield"/></svg>' + (off ? '恢复参与 AI' : '不参与 AI');
    toggle.title = off
      ? '恢复后，AI 问答、摘要、标签建议、语义检索与外部应用可以重新读取这篇笔记'
      : '设为「不参与 AI」后，这篇笔记的标题和正文不会再发给 AI，外部应用（MCP / 快捷指令）也读不到；自己的搜索、分享、导出、多端同步不受影响';
  }
  // ② AI 助手面板：当前笔记不参与 AI 时，输入框上方就地说明（和被挡掉的动作同一视野）；
  //    「当前笔记」chip 这时没有意义，隐藏（提问照常走全库检索）
  const bar = $('#chatNoteOff');
  if (bar) {
    bar.hidden = !off;
    const txt = bar.querySelector('span');
    if (txt) {
      txt.textContent = nbOff
        ? '所在笔记本不参与 AI，提问不会带上它'
        : '当前笔记不参与 AI，提问不会带上它';
    }
  }
  const row = $('#chatCtxRow');
  if (row) row.hidden = off;
  // ③ 格式条的「AI 改写」是动作类入口（会把选中的正文发给模型）：由 applyAiEntryState 统一驱动，
  //    它读 noteAiExcluded(currentNote())
  if (typeof applyAiEntryState === 'function') applyAiEntryState();
}

document.addEventListener('DOMContentLoaded', () => {
  $('#btnAiExclude').addEventListener('click', () => {
    const n = currentNote();
    if (!n) return;
    if (!noteSelfAiExcluded(n) && notebookAiExcluded(n.notebookId)) {
      setNotebookAiExcluded(n.notebookId, false);
    } else {
      setAiExcluded([n.id], !noteSelfAiExcluded(n));
    }
  });
  $('#btnAiExcludedResume').addEventListener('click', () => {
    const n = currentNote();
    if (!n) return;
    if (!noteSelfAiExcluded(n) && notebookAiExcluded(n.notebookId)) {
      setNotebookAiExcluded(n.notebookId, false);
    } else {
      setAiExcluded([n.id], false);
    }
  });
});
