/* =========================================================================
 * 简记 · ai-instructions.js
 * 个人 AI 指令（Round51，design/round51-personal-ai-instructions.html 方案 A）：
 * 每个账号可写一段给 AI 的长期要求，问答 / 动手 / 改写 / 摘要 / 周报都带着它（服务端注入）。
 * 与 ai-personal.js / ai-admin-limits.js 同一种挂钩方式（chat.js 已超 300 行，不再往里堆）：
 *   loadAiPrefs()      → renderAiInstructions(prefs)            回填输入框 + 字数
 *   saveChatSettings() → collectAiInstructions()                没改动返回 null；超限抛错，由保存流程 toast
 * ========================================================================= */
'use strict';

const AI_INSTRUCTIONS_MAX = 2000; // 与服务端 AI_CUSTOM_INSTRUCTIONS_MAX 一致
const AI_INSTRUCTIONS_HINT = '问答、改写和摘要都会参考。只对本账号生效，手机端同样生效；留空 = 不添加。';
let aiInstructionsSaved = '';      // 最近一次从服务端读到的值：保存时据此判断有没有改动
let aiInstructionsTouched = false; // 读到之后用户改过输入框：迟到的回填不得盖掉正在写的内容

function paintAiInstructions() {
  const ta = $('#aiCustomInstructions');
  if (!ta) return;
  const n = ta.value.trim().length;
  const over = n > AI_INSTRUCTIONS_MAX;
  const count = $('#aiCustomInstructionsCount');
  const hint = $('#aiCustomInstructionsHint');
  ta.classList.toggle('over', over);
  if (count) {
    count.classList.toggle('over', over);
    count.textContent = over ? '超出 ' + (n - AI_INSTRUCTIONS_MAX) + ' 字' : n + ' / ' + AI_INSTRUCTIONS_MAX;
  }
  if (hint) {
    hint.classList.toggle('over', over);
    hint.textContent = over
      ? '超出上限，保存不会生效；请精简到 ' + AI_INSTRUCTIONS_MAX + ' 字以内。'
      : AI_INSTRUCTIONS_HINT;
  }
}

function renderAiInstructions(d) {
  const ta = $('#aiCustomInstructions');
  if (!ta || !d) return;
  const server = String(d.customInstructions || '');
  // 打开设置后接口才回来时（网络慢），用户可能已经在写：服务端值没变就别盖掉输入，否则打了一半的字会丢
  if (aiInstructionsTouched && server === aiInstructionsSaved) return;
  aiInstructionsSaved = server;
  aiInstructionsTouched = false;
  ta.value = server;
  paintAiInstructions();
}

function collectAiInstructions() {
  const ta = $('#aiCustomInstructions');
  if (!ta) return null;
  const text = ta.value.trim();
  if (text.length > AI_INSTRUCTIONS_MAX) {
    throw new Error('个人 AI 指令最多 ' + AI_INSTRUCTIONS_MAX + ' 字（现在 ' + text.length + ' 字），请精简后再保存');
  }
  return text === aiInstructionsSaved ? null : { customInstructions: text };
}

document.addEventListener('DOMContentLoaded', () => {
  const ta = $('#aiCustomInstructions');
  if (ta) ta.addEventListener('input', () => { aiInstructionsTouched = true; paintAiInstructions(); });
});
