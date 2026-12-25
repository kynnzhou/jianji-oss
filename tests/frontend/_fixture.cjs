'use strict';

/* Round51 三个真实浏览器测试（note-history / note-ai-exclusion / ai-instructions）共用的夹具。
 * 做法与 ai-default-model.test.cjs 同源：真实 index.html + 真实 CSS；页面启动流程（boot.js 等）不跑。
 * 差别：真实模块不再抄成内联，而是把 index.html 里选中的 <script src> 改写成绝对 file:// 路径、
 * 按 index.html 原有的顺序加载——加载顺序本身也是被测对象（history-diff 必须先于 history 等）。
 * 三个测试都要这一套样板，收在一处（AGENTS 11）。 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('@playwright/test');

const root = path.resolve(__dirname, '..', '..');
/* 读源码一律把 CRLF 归一成 LF：本机工作区多是 LF，Windows 全新检出是 CRLF——按 \n 写的正则与锚点
 * 不能因为检出方式不同而一红一绿（2026-11-29 把提交导出来核对时，history-diff 的接线断言就是这样红的）。 */
const read = (p) => fs.readFileSync(path.join(root, p), 'utf8').replace(/\r\n/g, '\n');
const fe = (f) => read(path.join('frontend', f));
const src = (f) => read(f);

// 旧的静态结构守卫与两个不启动业务脚本的表单夹具，直接读取实际 SFC 的模板，不复制文案。
function settingsMarkup() {
  const template = name => src(`web/workspace/Settings${name}.vue`).split('<template>')[1].split('</template>')[0];
  const center = template('Center').replace(/<Settings(\w+) [^>]*\/>/g, (_, name) => {
    if (name === 'Tabs') return '';
    const pane = template(name);
    return pane.replace(':hidden="!active"', name === 'Security' ? '' : 'hidden');
  });
  return fe('index.html').replace(/(id="userManageModal" hidden>)/, (_, open) => open + center);
}

/* 取某个源码文件里一个顶层函数的源码（head 起、nextMarker 止） */
function fnSource(file, head, nextMarker) {
  const code = read(file);
  const a = code.indexOf(head);
  assert.ok(a > 0, `${file} 里必须找得到 ${head}`);
  const b = code.indexOf(nextMarker, a);
  assert.ok(b > a, `${file} 里 ${head} 之后必须找得到 ${nextMarker}`);
  return code.slice(a, b);
}

/* 所有测试共用的桩。apiFetch 与真实实现一样恒为异步（返回 Promise），每次调用都记进 __calls；
 * 响应交给页面的 __respond（各测试自定），没给就回 { ok: true }。
 * toast / toastAction 不打桩：真实实现在 events-status.js，由测试一并加载（它只缺 store.js 里
 * 声明的两个计时器变量，这里补上）。 */
const COMMON = `
var __calls = [];
let toastTimer = null, listTimer = null, searchHLMarks = [];
function $(sel) { return document.querySelector(sel); }
function apiFetch(p, opts) {
  var rec = { path: p, method: (opts && opts.method) || 'GET', body: opts ? opts.body : undefined };
  __calls.push(rec);
  return Promise.resolve().then(function () { return window.__respond ? window.__respond(rec) : { ok: true }; });
}
`;

/* 组装夹具页面。
 *   load：要真实加载的页面脚本（必须都在 index.html 的脚本列表里，按 index.html 的顺序加载）
 *   init：页面启动前先执行的一段源码（测试自己的桩与状态）
 *   extra：真实脚本之后追加内联的源码（从大文件里按函数截出来的真实函数，如 chat.js 的 saveChatSettings）
 *   bare：true = 不注入 COMMON 桩。要整份加载 core.js / render.js 时必须用（它们自己声明 $、searchHLMarks，
 *         和桩里的同名声明冲突，整份脚本会以「Identifier has already been declared」拒绝执行）。 */
function buildPage({ load, init, extra, bare = false }) {
  load = ['vendor/jianji-ui/workspace.js', ...load];
  const indexHtml = fe('index.html');
  const abs = (p) => 'file:///' + path.join(root, 'frontend', p).replace(/\\/g, '/');
  const missing = load.filter((name) => !indexHtml.includes(`<script src="${name}"></script>`));
  assert.deepEqual(missing, [], `这些脚本必须在 index.html 里入列加载：${missing.join('、')}`);
  const html = indexHtml
    .replace(/<link rel="stylesheet" href="([^"]+)">/g, (m, href) => m.replace(href, abs(href)))
    .replace(/<script src="([^"]+)"><\/script>/g, (m, name) => (load.includes(name) ? m.replace(name, abs(name)) : ''));
  const k = html.indexOf('</head>');
  assert.ok(k > 0, 'index.html 必须有 </head>');
  const head = (bare ? '' : `<script>${COMMON}</script>\n`) + `<script>\n${init}\n</script>\n`;
  return html.slice(0, k) + head + html.slice(k).replace('</body>', () => `<script>\n${extra || ''}\n</script>\n</body>`);
}

/* 在无头 Edge 里打开夹具页面；run 拿到 page。结束时页面不得有未捕获的脚本错误。 */
async function withPage(html, tag, run) {
  const tmp = path.join(os.tmpdir(), `jianji-${tag}-${process.pid}-${Date.now()}.html`);
  fs.writeFileSync(tmp, html);
  const browser = await chromium.launch({ channel: 'msedge', headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    await page.goto('file:///' + tmp.replace(/\\/g, '/'));
    await run(page);
    assert.deepEqual(errors, [], '页面不得有脚本错误');
  } finally {
    await browser.close();
    fs.rmSync(tmp, { force: true });
  }
}

/* 等页面里的断言函数返回真（轮询），msg 用于失败时说明在等什么 */
async function until(page, fn, arg, msg) {
  await page.waitForFunction(fn, arg, { timeout: 5000 }).catch((e) => {
    throw new Error(`${msg}（5 秒内未出现）：${e.message.split('\n')[0]}`);
  });
}

/* 在真实源上打开 frontend/ 下的真实页面，并跑完整的页面脚本（含 init / boot）。
 * /api/* 交给 respond(pathname, body) 应答——返回 { status, body, headers? }，不出网，https 源也不需要证书；
 * 其余路径按 frontend/ 下的真实静态文件应答。返回 { context, page, calls, errors }：
 * calls 是每一次 /api 调用（路径、方法、JSON 体），errors 是未捕获的脚本错误（调用方断言为空）。
 * 用它的守卫：register-entry / auth-registration / admin-registration（2026-12-24）。 */
const REAL_HOST = 'jianji.test';
const MIME = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8', '.json': 'application/json', '.svg': 'image/svg+xml',
  '.png': 'image/png', '.woff2': 'font/woff2', '.woff': 'font/woff', '.ico': 'image/x-icon',
};

function staticFile(pathname) {
  const rel = pathname === '/' ? 'index.html' : decodeURIComponent(pathname).replace(/^\/+/, '');
  const file = path.resolve(root, 'frontend', rel);
  return file.startsWith(path.join(root, 'frontend') + path.sep) && fs.existsSync(file) && fs.statSync(file).isFile() ? file : null;
}

async function openRealPage(browser, origin, respond, opts) {
  opts = opts || {};
  const context = await browser.newContext({ serviceWorkers: 'block', viewport: { width: opts.width || 1100, height: opts.height || 900 } });
  const calls = [];
  await context.route(new RegExp('^' + origin.replace(/[.]/g, '\\.') + '/'), async (route) => {
    const req = route.request();
    const { pathname } = new URL(req.url());
    if (pathname.startsWith('/api/')) {
      let body = null;
      try { body = req.postDataJSON(); } catch (_) { /* 没有 JSON 体 */ }
      calls.push({ path: pathname, method: req.method(), body });
      const r = respond(pathname, body);
      return route.fulfill({ status: r.status, contentType: 'application/json', headers: r.headers || {}, body: JSON.stringify(r.body) });
    }
    const file = staticFile(pathname);
    if (!file) return route.fulfill({ status: 404, body: '' });
    return route.fulfill({ status: 200, contentType: MIME[path.extname(file)] || 'application/octet-stream', body: fs.readFileSync(file) });
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  // opts.init：页面脚本执行前先注入的一段（如接管 setInterval 来手动触发定时刷新）
  if (opts.init) await page.addInitScript(opts.init);
  // init() 挂在 DOMContentLoaded 上：等到 load 就一定跑完了
  await page.goto(origin + (opts.path || '/'), { waitUntil: 'load' });
  return { context, page, calls, errors };
}

module.exports = { settingsMarkup, fe, src, fnSource, buildPage, withPage, until, openRealPage, REAL_HOST };
