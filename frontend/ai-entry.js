/* =========================================================================
 * 简记 · ai-entry.js
 * 速赢批 A3（design/round34-ai-entry-gating.html 方案 C）：服务端未配置 AI
 * （aiServerConfigured === false）时，AI 入口统一联动——按钮类入口全隐藏，
 * AI 面板就地切空态卡兜底（管理员附「去配置」直达设置中心 AI 页）。
 * 收口约定（AGENTS 12）：入口在 index.html 挂 .js-ai-entry 类即自动纳入联动，
 * 本文件的 applyAiEntryState() 是唯一驱动点，禁止在别处再写隐藏分支；
 * 状态 null（网络不可达/未登录）一律维持现状——一次请求失败不能藏功能。
 * 状态来源：chat.js loadAiServerConfig()（登录/设置中心保存/速记等处都会刷新）。
 * ========================================================================= */
'use strict';

function applyAiEntryState() {
  // Round44 修订：入口恒显示——AI 助手已是问答+动手整理的家，藏入口会让未配置的
  // 管理员连「去配置」都找不到（自托管场景管理员常就是自己）。未配置/未开通时点
  // 进去由空态卡按角色引导；仅动作类入口（格式条 AI 改写）维持隐藏——那是会失败
  // 的动作，不是入口。null（网络不可达/未登录）一律维持现状不藏功能。
  const notAllowed = !!(currentUser && currentUser.aiEnabled === false);
  const off = aiServerConfigured === false || notAllowed;
  // Round51：当前笔记设了「不参与 AI」时同样藏掉——改写会把选中的正文发给模型，而服务端认不出
  // 选区来自哪篇笔记，这道闸只能在入口处设。判断走 ai-exclusion.js 的 noteAiExcluded（单一来源）。
  const noteOff = typeof currentNote === 'function' && typeof noteAiExcluded === 'function'
    && noteAiExcluded(currentNote());
  // 浮动格式条的 AI 改写项是 events-toolbar 动态建的，类名单独列举
  document.querySelectorAll('.ft-ai').forEach((el) => { el.hidden = off || noteOff; });
  const page = document.querySelector('#paneChat .ctx-page[data-page="ai"]');
  if (page) page.classList.toggle('ai-off', off);
  const empty = $('#aiEmptyState');
  if (empty) {
    empty.hidden = !off;
    if (off) {
      const admin = !!(currentUser && currentUser.role === 'admin');
      const desc = empty.querySelector('.d');
      if (desc) {
        desc.textContent = notAllowed
          ? '管理员未为你开通 AI。如需使用问答、摘要与标签建议，请联系管理员开通。'
          : admin
            ? '你还没有配置 AI 服务。配置后即可使用问答、摘要与标签建议。'
            : '管理员还没有配置共享 AI 服务。你可以在「设置 → AI 与智能服务」配置个人 AI 服务（自带 Key），或联系管理员。';
      }
      const go = $('#btnAiGoConfig');
      if (go) go.hidden = !admin || notAllowed;
    }
  }
}

document.addEventListener('DOMContentLoaded', () => {
  const go = $('#btnAiGoConfig');
  if (go) {
    go.addEventListener('click', () => {
      openAccountCenter(); // 设置中心（users.js）
      acSwitchTab('ai');   // 直达「AI 与智能服务」页
    });
  }
});
