/* =========================================================================
 * 简记 · clip-bridge.js —— 剪藏书签的接收端（2026-11 安全专项自查 #4）
 *
 * 旧做法：书签代码里内嵌一枚可读写全部笔记的访问令牌，并在**当前网页的环境里**调
 * fetch——网页只要替换 window.fetch 就能把令牌原样读走。新做法：书签代码只做一件事，
 * 用新标签页打开简记自身页面，把 标题+选中文字+链接 经地址栏带进来：
 *     <简记地址>/?clip=<base64url(JSON {u, t, s})>
 * 简记这边把内容带进**快速捕获框**（与语音速记同一条路：先回填、用户确认后点「记下」）：
 *  · 全程只用浏览器里已登录的会话，书签代码里不含任何令牌；
 *  · 不直接落库——地址栏谁都能拼，任意网页都能让浏览器打开这个地址；先回填、由本人
 *    点「记下」，别人塞不进笔记；
 *  · 地址栏里的内容刷新一次就会再带一遍，所以取到后立刻挪出地址栏。
 * 接线：users.js loginAs 末尾调 clipApplyPending()（启动恢复会话与手动登录两条路都经它）。
 * 守卫：tests/frontend/security-hardening.test.cjs（书签代码 → 地址 → 捕获框 全链路）。
 * ========================================================================= */
'use strict';

const CLIP_PENDING_KEY = 'jianji.clip.pending';
const CLIP_TITLE_MAX = 300;
const CLIP_URL_MAX = 2000;
const CLIP_SELECT_MAX = 8000;   // 书签端截 6000 字，这里留余量兜底

function clipDecode(payload) {
  /* base64url → UTF-8 JSON；任何一步出错都按「没有剪藏」处理，绝不让坏地址拦住启动。 */
  try {
    const bin = atob(String(payload).replace(/-/g, '+').replace(/_/g, '/'));
    const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
    const obj = JSON.parse(new TextDecoder().decode(bytes));
    if (!obj || typeof obj !== 'object') return null;
    const text = (v, max) => String(v == null ? '' : v).slice(0, max);
    // 来源只认 http(s)：它只是正文里的一行文字，不给别的协议留渲染空间
    const u = text(obj.u, CLIP_URL_MAX);
    return {
      u: /^https?:\/\//i.test(u) ? u : '',
      t: text(obj.t, CLIP_TITLE_MAX),
      s: text(obj.s, CLIP_SELECT_MAX),
    };
  } catch (e) {
    return null;
  }
}

function clipTakePending() {
  /* 取出待处理的剪藏：地址栏优先（取到即从地址栏抹掉），其次是上次没来得及处理而暂存的。 */
  try {
    const raw = new URLSearchParams(location.search).get('clip');
    if (raw) {
      history.replaceState(null, '', location.pathname + location.hash);
      const item = clipDecode(raw);
      if (item) sessionStorage.setItem(CLIP_PENDING_KEY, JSON.stringify(item));
      return item;
    }
    const kept = sessionStorage.getItem(CLIP_PENDING_KEY);
    return kept ? JSON.parse(kept) : null;
  } catch (e) {
    return null;
  }
}

function clipCompose(item) {
  /* 与旧版剪藏同一版式；首行即标题（走快速捕获的标题推导），末行 #剪藏 由捕获框解析成标签。 */
  return ['剪藏：' + (item.t || '无标题网页'), '', '> 来源：' + (item.u || '（未记录地址）'), '',
    item.s || '（未选中文字，仅存链接）', '', '#剪藏'].join('\n');
}

function clipApplyPending() {
  /* 把待处理的剪藏带进快速捕获框。未登录时不消费（loginAs 之后会再调一次）。 */
  if (typeof currentUser === 'undefined' || !currentUser) return false;
  const item = clipTakePending();
  if (!item) return false;
  const ta = document.getElementById('qcText');
  if (!ta) return false;
  const body = clipCompose(item);
  // 捕获框里已有内容就接在后面——同语音速记的回填口径，不覆盖别人正在写的东西
  ta.value = ta.value.trim() ? ta.value.replace(/\s*$/, '') + '\n\n' + body : body;
  if (typeof autoGrowQuickCapture === 'function') autoGrowQuickCapture();
  if (typeof showMobilePane === 'function') showMobilePane('mid');
  try { ta.focus(); } catch (e) { /* 焦点失败不影响内容已带入 */ }
  if (typeof toast === 'function') toast('已带入剪藏内容，确认后点「记下」保存');
  try { sessionStorage.removeItem(CLIP_PENDING_KEY); } catch (e) { /* 隐私模式 */ }
  return true;
}
