/* =========================================================================
 * 简记 · api.js
 * 会话存储 + 用户内存缓存 + apiFetch 封装 + 口令哈希
 *
 * 2026-08-22 审计后由单文件 app.js（2488 行）按域拆分而来。
 * ⚠️ 这些文件是普通 <script>（非 ES module），共享同一个全局作用域，
 *    **加载顺序有依赖**，唯一权威顺序见 index.html 的 <script> 序列。
 *    前端 node 测试也从 index.html 解析该顺序，避免两处走偏。
 * ========================================================================= */
'use strict';

/* ------------------------- 用户系统（服务器 API + 内存缓存） ------------------------- */
// USERS_KEY（'jianji.users'）已随 bootstrap 迁移下线（2026-09-20）删除
const SESSION_KEY = 'jianji.session';  // 存 JSON {token, userId}

// 用户缓存：登录/鉴权时从服务器拉取，用户管理操作后更新（服务器为权威存储）
let usersCache = [];

function getUsers() {
  return usersCache;
}
// 批3-⑤：saveUsers() 已移除（零调用点孤儿函数；缓存写入点都在各 API 调用处）。
// M1：localStorage 只留 UI 提示用的 userId（非凭据）；真实会话在 HttpOnly cookie。
// 旧格式 {token,userId} 里的 token 字段被忽略（升级后首刷按 cookie 重新判定登录态）。
function loadSession() {
  try {
    const raw = localStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const s = JSON.parse(raw);
    if (s && typeof s === 'object' && s.userId) {
      return getUsers().find(u => u.id === s.userId) || null;
    }
  } catch (e) { /* ignore */ }
  return null;
}
function setSession(userId) {
  localStorage.setItem(SESSION_KEY, JSON.stringify({ userId: userId || null }));
}
function clearSession() {
  localStorage.removeItem(SESSION_KEY);
}

// 当前用户的数据 key 前缀（数据按用户隔离；聊天等仍用 localStorage）
function userStorageKey(base) {
  return currentUser ? base + '.' + currentUser.id : base;
}

/* ------------------------- API 封装（HttpOnly cookie 会话 + CSRF 头，15s 超时） ------------------------- */
// M1b：单服务合并——静态与 API 同进程同端口（:8008），API 天然同源。
// 凭据在 HttpOnly cookie 里，JS 不再持有任何会话令牌。
// API_BASE 保留为空串常量：export/上传/转写/SSE 等 raw fetch 调用点仍引用它（同源）。
const API_BASE = '';

async function apiFetch(path, opts) {
  opts = opts || {};
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 15000);
  // M1：cookie 自动随行（同源 fetch 默认 same-origin credentials）；CSRF 头恒带
  const headers = Object.assign({ 'Content-Type': 'application/json', 'X-Jianji-CSRF': '1' }, opts.headers);
  let res;
  try {
    res = await fetch(API_BASE + path, Object.assign({ signal: controller.signal }, opts, {
      method: opts.method || 'GET',
      headers: headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    }));
  } catch (e) {
    // 超时 abort 的引擎原文（"signal is aborted without reason"）不能进 toast（红线⑩）
    if (e && e.name === 'AbortError') throw new Error('请求超时，请稍后重试');
    throw e;
  } finally {
    clearTimeout(timer);
  }
  let data = null;
  try { data = await res.json(); } catch (e) { /* 非 JSON 响应 */ }
  if (!res.ok || !data || !data.ok) {
    const msg = (data && (data.detail || data.error || data.msg)) || ('HTTP ' + res.status);
    const err = new Error(msg);
    err.status = res.status;
    // Round68：后端对「页面要走不同分支」的出错带一个稳定的错误码（响应头 X-Jianji-Error-Code），
    // 如 registration_pending / captcha_invalid / rate_limited；文案仍以 detail 为准。
    // 老版本后端没有这个头 → code 是空串，各处按原来的「只看 message」走。
    err.code = (res.headers.get('X-Jianji-Error-Code') || '').trim();
    // 会话失效统一处理（2026-09-21 审计 Low）：此前过期后每个请求只抛错，
    // 整站只剩 toast，SSE 看门狗还拿死 token 每 15s 重连。登录接口自身除外，
    // 避免和「用户名或密码错误」提示打架。
    // 2026-09-30 审计 R5：仅**已登录**才触发清扫——未登录时的 boot 探测 /api/me 401
    // 也会走到这里，曾把静态 DOM 的 webhook 密钥框内容提前清掉，注册登录后
    // （同一页面实例）保存 webhook 必抛 TypeError（E2E smoke 稳定复现）。
    if (res.status === 401 && currentUser && !path.startsWith('/api/auth/')) {
      try {
        if (typeof handleSessionExpired === 'function') handleSessionExpired();
        else { clearSession(); currentUser = null; }
      } catch (e) { /* 变量未就绪时忽略 */ }
    }
    throw err;
  }
  return data;
}

// 已删除 hashPassword()（2026-08-22）：口令改由后端算 PBKDF2-HMAC-SHA256。
// 连带删掉的 cyrb53 降级分支是本项目最弱的一环 —— 局域网 http:// 属非 secure context、
// crypto.subtle 不可用，前端只能降级到这个**非加密**哈希（输出仅 53 位），而后端过去把它
// 当作合法凭据格式接受。哈希搬到后端后，这个降级需求整体消失。
// 注册/管理员重置现在都发明文（登录本来就是），由后端统一哈希。
