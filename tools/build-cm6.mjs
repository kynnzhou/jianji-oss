#!/usr/bin/env node
/* CM6 vendor 预打包（Round35 · B1 编辑器内核立项）。
 * 架构约束（市场调研 B1 结论）：运行时仍零构建——本脚本只在开发机跑，
 * 产物 frontend/vendor/cm6/cm6.bundle.js 直接入库提交（与 vendor/katex 同策略），
 * 浏览器拿到的永远是静态 JS，CSP self 合规、不 eval。
 * 用法：node tools/build-cm6.mjs（改 tools/cm6-entry.js 导出面或依赖版本后重跑）。
 * 依赖版本 pin 在 package.json devDependencies（--save-exact）。 */
import { build } from 'esbuild';
import { statSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const outfile = join(root, 'frontend', 'vendor', 'cm6', 'cm6.bundle.js');

await build({
  entryPoints: [join(root, 'tools', 'cm6-entry.js')],
  bundle: true,
  format: 'iife',
  globalName: 'JJCM6Lib',
  // 不设 target（默认 esnext）：CM6 官方 dist 已是现代 JS，仅打包+压缩不做转译，
  // 与本项目「无构建、现代浏览器基线」一致；es2020 多目标列表反而触发 esbuild
  // 「destructuring 不支持转译」误报。
  minify: true,
  legalComments: 'none',
  charset: 'utf8',
  outfile,
  logLevel: 'info',
});

const kb = Math.round(statSync(outfile).size / 1024);
console.log(`cm6.bundle.js written: ${kb} KB (minified, pre-gzip)`);
