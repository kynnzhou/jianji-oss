#!/usr/bin/env node
/* CSS 守门自查（第十二轮 2026-09-22，零依赖）
 * 起因：第九轮 OKLCH @supports 块被未闭合花括号吞进 .drop-target 规则内存活 11 轮，
 * 靠人眼+浏览器 CSSOM 才抓到。本脚本在 restart.bat 停服前跑，不过即中止重启。
 * 检查项：
 *  E1 花括号失衡（剥离注释/字符串后 depth 归零且不为负）
 *  E2 at-rule 出现在「样式规则块」内部（本项目不用 CSS 嵌套——这正是第九轮事故的形态）
 *  E3 非法声明模式：`-var(`（CSS 不支持对 var 取负，浏览器静默丢弃）
 *  W1 顶层完全重复的整条规则（同选择器同声明，提示级不拦截）
 * 用法：node tools/check-css.mjs [文件或目录...]，缺省检查 frontend 下全部 .css */
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');

function targets() {
  const args = process.argv.slice(2);
  if (!args.length) {
    return readdirSync(join(ROOT, 'frontend'))
      .filter((f) => f.endsWith('.css'))
      .map((f) => join(ROOT, 'frontend', f));
  }
  return args.flatMap((a) => {
    const p = resolve(ROOT, a);
    if (statSync(p).isDirectory())
      return readdirSync(p).filter((f) => f.endsWith('.css')).map((f) => join(p, f));
    return [p];
  });
}

/* 剥离注释与字符串内容（保留长度无关的结构字符） */
function stripComments(src) {
  return src.replace(/\/\*[\s\S]*?\*\//g, (m) => ' '.repeat(m.length));
}

function checkFile(path) {
  const raw = readFileSync(path, 'utf8');
  const src = stripComments(raw);
  const errs = [], warns = [];
  // stack 元素：'at'（@media/@supports/@keyframes 等条件块）或 'style'（选择器块）
  const stack = [];
  let depth0Line = 0;
  let i = 0;
  let selStart = 0;
  const lineOf = (pos) => src.slice(0, pos).split('\n').length;

  while (i < src.length) {
    const c = src[i];
    if (c === '"' || c === "'") { // 跳过字符串
      const q = c; i++;
      while (i < src.length && src[i] !== q) { if (src[i] === '\\') i++; i++; }
      i++; continue;
    }
    if (c === '{') {
      const head = src.slice(selStart, i).trim();
      const isAt = /^@[a-z-]+/i.test(head);
      if (isAt && stack.some((s) => s === 'style'))
        errs.push(`E2 :${lineOf(i)} at-rule「${head.split(/[\s{]/)[0]}」出现在样式规则块内（疑似上游花括号未闭合）: ${head.slice(0, 60)}`);
      stack.push(isAt ? 'at' : 'style');
      if (stack.length === 1) depth0Line = lineOf(i);
      selStart = i + 1; i++; continue;
    }
    if (c === '}') {
      if (!stack.length) { errs.push(`E1 :${lineOf(i)} 多余的 }（无对应 {）`); i++; continue; }
      const kind = stack.pop();
      if (kind === 'style' && stack.length === 0) {
        const rule = src.slice(selStart - 200 > 0 ? selStart - 200 : 0, i + 1);
        void rule; // 顶层整条规则收集见下方二次扫描
      }
      selStart = i + 1; i++; continue;
    }
    if (c === ';' && stack.length) selStart = i + 1; // 声明结束，下一选择器/声明起点
    if (c === '\n') selStart = Math.max(selStart, i + 1); // 行边界防止跨行粘连
    i++;
  }
  if (stack.length) {
    const unclosed = stack.length;
    errs.push(`E1 文件结束时仍有 ${unclosed} 个未闭合 {（最早开于行 ${depth0Line}）`);
  }

  const negVar = raw.match(/:\s*[^;{}]*-var\(/g) || [];
  for (const m of negVar)
    errs.push(`E3 :${lineOf(raw.indexOf(m))} 非法声明「-var(...)」（CSS 不支持对 var 取负，浏览器会静默丢弃）`);

  // W1 顶层整条规则完全重复
  const top = src.replace(/\s+/g, ' ');
  const rules = top.match(/[^{}@;]+\{[^{}]*\}/g) || [];
  const seen = new Map();
  for (const r of rules) {
    const key = r.trim();
    if (!key || key.startsWith('@')) continue;
    seen.set(key, (seen.get(key) || 0) + 1);
  }
  for (const [k, n] of seen)
    if (n > 1) warns.push(`W1 顶层整条规则重复 ×${n}: ${k.slice(0, 70)}`);

  return { errs, warns };
}

let fail = 0;
for (const f of targets()) {
  const { errs, warns } = checkFile(f);
  const rel = (f.startsWith(ROOT + '\\') || f.startsWith(ROOT + '/')
    ? f.slice(ROOT.length + 1) : f).replace(/\\/g, '/');
  for (const e of errs) { console.error(`[FAIL] ${rel} ${e}`); fail++; }
  for (const w of warns) console.log(`[warn] ${rel} ${w}`);
  if (!errs.length) console.log(`[ok]   ${rel} (${warns.length} warn)`);
}
if (fail) { console.error(`\nCSS 自查未通过：${fail} 项错误`); process.exit(1); }
console.log('\nCSS 自查通过');
