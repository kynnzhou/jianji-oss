/* =========================================================================
 * 简记 · cm6-pure.js —— 编辑器纯函数单一数据源（Round35 · B1 CM6 编辑器立项）
 * 无 DOM 依赖：浏览器全局脚本 + node vm 直载双用途
 * （tests/frontend/cm6-editor.test.cjs 直接 vm 加载断言行为）。
 * 覆盖：任务空格补全 / 列表续写前缀（textarea 后备路径）/ 块缩进 / 行起点。
 * CM6 路径的回车续列表走官方 insertNewlineContinueMarkup，不经此处。
 * ========================================================================= */
'use strict';

(function (g) {
  // 行首键入「[] / [ ] / [x]」+ 空格 → 标准任务语法（第十轮 D1 语义；
  // 原 events-editor.js handleEditorKeys 内联正则收口至此，两条后端共用）
  function taskSpaceRep(before) {
    const m = String(before).match(/^(\[\]|\[ \]|\[[xX]\])$/);
    if (!m) return null;
    return '- ' + m[1].replace('[]', '[ ]').replace(/[X]/, 'x') + ' ';
  }

  // 回车续列表：null=普通换行；''=空列表项（清前缀退出列表）；其余=下一行前缀
  function listContPrefix(line) {
    const m = String(line).match(/^(\s*)([-*+] \[[ xX]\] |[-*+] |\d+\. )(.*)$/);
    if (!m) return null;
    if (!m[3].trim()) return '';
    let prefix = m[2];
    const num = prefix.match(/^(\d+)\. $/);
    if (num) prefix = (parseInt(num[1], 10) + 1) + '. ';
    return prefix.replace(/\[[xX]\] /, '[ ] ');
  }

  // 多行块缩进（Tab/Shift+Tab，textarea 后备路径；shift=true 反向去 1-2 空格）
  function indentBlock(block, shift) {
    return String(block).split('\n')
      .map(l => (shift ? l.replace(/^ {1,2}/, '') : '  ' + l))
      .join('\n');
  }

  // 文本内 pos 所在行的行首偏移（pos=0 时得 0）
  function lineStartOf(text, pos) {
    return String(text).lastIndexOf('\n', pos - 1) + 1;
  }

  // Round63：围栏代码块内回车自动续缩进（纯函数，CM6 与 textarea 后备共用）。
  // 返回 null = 不在围栏代码块内；返回 { indent } = 下一行应补的缩进空白。
  function codeBlockEnter(text, pos) {
    const s = String(text || '');
    const curLs = lineStartOf(s, pos);
    const before = s.slice(0, curLs);
    const curLine = s.slice(curLs, pos);
    let fenceChar = '';
    let fenceLen = 0;
    const lines = before.split('\n');
    for (let i = 0; i < lines.length; i++) {
      const m = lines[i].match(/^\s*(`{3,}|~{3,})/);
      if (!m) continue;
      const ch = m[1][0];
      const len = m[1].length;
      if (!fenceChar) {
        fenceChar = ch;
        fenceLen = len;
      } else if (ch === fenceChar && len >= fenceLen && /^\s*[`~]{3,}\s*$/.test(lines[i])) {
        fenceChar = '';
        fenceLen = 0;
      }
    }
    if (!fenceChar) return null;
    // 光标停在闭合围栏行上时按普通换行处理
    if (new RegExp('^\\s*' + fenceChar + '{' + fenceLen + ',}\\s*$').test(curLine)) return null;
    const baseIndent = (curLine.match(/^\s*/) || [''])[0];
    const trimmed = curLine.trimEnd();
    const extra = (trimmed.endsWith('{') || trimmed.endsWith('[') || trimmed.endsWith('(') || trimmed.endsWith(':')) ? '  ' : '';
    return { indent: baseIndent + extra };
  }

  const api = { taskSpaceRep, listContPrefix, indentBlock, lineStartOf, codeBlockEnter };
  g.__jjEditorPure = api;
})(typeof window !== 'undefined' ? window : globalThis);
