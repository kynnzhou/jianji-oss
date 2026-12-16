/* =========================================================================
 * 简记 · ai-admin-limits.js —— 个人 AI 服务限制（Round50：管理员卡）
 * 设置中心 AI 页管理员区的「个人 AI 服务限制」卡：是否允许成员在「个人 AI 服务」里
 * 填服务器本机地址（127.0.0.1 / localhost 这类）。默认不允许——否则任何成员都能让
 * 服务器替他去访问本机上的其他服务；模型服务和简记装在同一台机器上时再打开。
 * 对应服务端 /api/ai/config 的 personalAllowPrivate（仅管理员可读可写；落盘到 config.yaml
 * 顶层键 ai_personal_allow_private 并记审计，保存后立即生效）。局域网内的模型服务不受影响。
 * 挂钩：renderAiSettingsMeta → renderAiAdminLimits(d)；saveChatSettings → collectAiAdminLimits()。
 * ========================================================================= */
'use strict';

let _aiAllowPrivateLoaded = null; // 打开设置时读到的服务端值；null = 没读到（保存时不碰这个字段）

const AI_ALLOW_PRIVATE_META_ON =
  '<b>已允许</b>：任何成员都可以让简记服务器去访问本机上的服务。只在对成员都信任时打开。';
const AI_ALLOW_PRIVATE_META_OFF =
  '已关闭（默认）：成员不能把个人 AI 服务填成服务器本机地址。模型服务和简记装在同一台机器上时再打开。';
const AI_ALLOW_PRIVATE_META_UNKNOWN = '未能读取当前状态，这次保存不会改动它；请关闭设置后重新打开。';

/* d：/api/ai/config 的响应（管理员）；null = 不是管理员，或读取失败 */
function renderAiAdminLimits(d) {
  const sw = document.getElementById('aiPersonalAllowPrivate');
  const meta = document.getElementById('aiPersonalAllowMeta');
  if (!sw || !meta) return;
  _aiAllowPrivateLoaded = d ? !!d.personalAllowPrivate : null;
  if (_aiAllowPrivateLoaded === null) {
    sw.checked = false;
    meta.className = 'modal-info';
    meta.textContent = AI_ALLOW_PRIVATE_META_UNKNOWN;
    return;
  }
  paintAiAllowPrivate(_aiAllowPrivateLoaded);
}

function paintAiAllowPrivate(on) {
  const sw = document.getElementById('aiPersonalAllowPrivate');
  const meta = document.getElementById('aiPersonalAllowMeta');
  if (!sw || !meta) return;
  sw.checked = on;
  meta.className = on ? 'modal-info settings-note-warn' : 'modal-info';
  if (on) {
    meta.innerHTML = AI_ALLOW_PRIVATE_META_ON; // 固定文案，不含任何用户输入
  } else {
    meta.textContent = AI_ALLOW_PRIVATE_META_OFF;
  }
}

/* 保存挂钩：返回要提交的 body（没改动 / 没读到服务端值 → null，绝不用控件默认值覆盖服务端） */
function collectAiAdminLimits() {
  const sw = document.getElementById('aiPersonalAllowPrivate');
  if (!sw || _aiAllowPrivateLoaded === null) return null;
  return sw.checked === _aiAllowPrivateLoaded ? null : { personalAllowPrivate: sw.checked };
}

/* 拨动开关：说明文字与配色跟着变（点「保存 AI 设置」才生效，点「取消」则放弃） */
document.addEventListener('DOMContentLoaded', () => {
  const sw = document.getElementById('aiPersonalAllowPrivate');
  if (sw) sw.addEventListener('change', () => paintAiAllowPrivate(sw.checked));
});
