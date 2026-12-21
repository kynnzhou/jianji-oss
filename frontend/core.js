/* =========================================================================
 * 简记 —— 三栏式笔记本应用 + AI 问答
 * 左侧：全部笔记 + 笔记本 + 标签 | 中间：笔记列表 | 右侧：Markdown 编辑器
 * 最右：AI 问答聊天栏（检索最相关笔记 → DeepSeek 生成回答）
 * 数据保存在服务器（FastAPI + SQLite），前端凭 HttpOnly 会话 cookie 鉴权访问（M1 起）；
 * 聊天数据暂留浏览器 localStorage。旧 localStorage 数据可一键迁移（bootstrap）。
 * ========================================================================= */
'use strict';

/* ------------------------- 小工具 ------------------------- */
// esc / safeUrl / fmtDate·fmtTime·fmtDateTime / markdown 渲染全家已收编到 shared.js
// （R7 审计 D3-002：三页镜像单源化，share.html/admin.html 同载）；本文件只留主应用专用工具。
const $ = (sel) => document.querySelector(sel);

function uid() {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
}

function relativeTime(ts) {
  const diff = Date.now() - ts;
  if (diff < 60e3) return '刚刚';
  if (diff < 3600e3) return Math.floor(diff / 60e3) + ' 分钟前';
  if (diff < 86400e3) return Math.floor(diff / 86400e3) + ' 小时前';
  if (diff < 7 * 86400e3) return Math.floor(diff / 86400e3) + ' 天前';
  return fmtDate(ts);
}

function charCount(s) {
  return String(s || '').replace(/\s/g, '').length;
}

// 切换第 lineIdx 行（0 起）的任务勾选状态：[ ] ↔ [x]，返回新源码；行不是任务行时原样返回
function toggleTaskLine(src, lineIdx) {
  const lines = String(src || '').replace(/\r\n/g, '\n').split('\n');
  if (lineIdx < 0 || lineIdx >= lines.length) return null;
  const m = lines[lineIdx].match(/^([-*+]|\d+\.)\s+\[([ xX])\]/);
  if (!m) return null;
  lines[lineIdx] = lines[lineIdx].replace(/^([-*+]|\d+\.)\s+\[([ xX])\]/,
    (s, bullet) => bullet + ' [' + (m[2].toLowerCase() === 'x' ? ' ' : 'x') + ']');
  return lines.join('\n');
}

/* ------------------------- 搜索词（Round52） ------------------------- */
// 搜索框里的查询串按空白拆成词（小写）。多个词 = 每个词都要出现，一个词在标题 / 正文 / 标签
// 任一处即可。本地即时过滤（下方 noteMatchesTerms）、列表高亮与正文内高亮（render.js）
// 都从这里取词——与服务端同口径（backend _search_terms / _search_notes_db）。
function searchTerms(q) {
  return String(q || '').trim().split(/\s+/).filter(Boolean).map(t => t.toLowerCase());
}

// 这些词的正则（命中任一词即算）。长的词在前：「项目」不会抢在「项目计划」前面把后者只亮一半。
// 没有词时返回 null，调用方按「不高亮」处理。
function searchTermsRegExp(terms) {
  const parts = terms.slice().sort((a, b) => b.length - a.length)
    .map(t => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  return parts.length ? new RegExp(parts.join('|'), 'gi') : null;
}

// 搜索框的本地即时过滤（服务端结果回来之前、或服务端不可用时用）。
// terms 来自 searchTerms；scope：'all' | 'title' | 'body' | 'tag'（noteTags 在 store.js）。
// 支持汉字拼音首字母速搜（pinyin.js）：纯字母词（如 jj / bb）除原文子串外还可命中汉字首字母。
function _matchTextOrPinyin(haystack, lowerText, term) {
  if (lowerText.includes(term)) return true;
  return /^[a-z]+$/.test(term) && typeof pinyinMatch === 'function' && pinyinMatch(haystack, term);
}

function noteMatchesTerms(note, terms, scope) {
  if (!terms.length) return true;
  const rawTitle = String(note.title || '');
  const rawBody = String(note.content || '');
  const rawTags = noteTags(note).map(t => String(t || ''));
  const title = rawTitle.toLowerCase();
  const body = rawBody.toLowerCase();
  const tags = rawTags.map(t => t.toLowerCase());
  const inTag = (t) => tags.some((x, i) => x.includes(t) || (/^[a-z]+$/.test(t) && typeof pinyinMatch === 'function' && pinyinMatch(rawTags[i], t)));
  const inTitle = (t) => _matchTextOrPinyin(rawTitle, title, t);
  const inBody = (t) => _matchTextOrPinyin(rawBody, body, t);
  const has = scope === 'title' ? inTitle
    : scope === 'body' ? inBody
    : scope === 'tag' ? inTag
    : (t) => inTitle(t) || inBody(t) || inTag(t);
  return terms.every(has);
}

/* ------------------------- 第七轮 M2（2026-09-21）：虚拟键盘高度 → --kb -------------------------
 * iOS Safari 弹键盘时 100dvh 不收缩（dvh 只跟地址栏收展），固定底部的聊天输入区/移动底栏
 * 会被键盘盖住。这里监听 visualViewport 把「被键盘占掉的高度」写进 CSS 变量 --kb，
 * style.css 里 .mobile-nav { bottom: var(--kb) } 与 .chat-input-area 的 padding-bottom 消费它。
 * 桌面端与老浏览器无 visualViewport / 高度不变 → --kb 恒为 0px，零影响。 */
(function () {
  if (!window.visualViewport) return;
  var raf = 0;
  function sync() {
    raf = 0;
    var kb = Math.max(0, window.innerHeight - window.visualViewport.height - window.visualViewport.offsetTop);
    document.documentElement.style.setProperty('--kb', kb.toFixed(0) + 'px');
  }
  function schedule() { if (!raf) raf = requestAnimationFrame(sync); }
  window.visualViewport.addEventListener('resize', schedule);
  window.visualViewport.addEventListener('scroll', schedule);
  sync();
})();
