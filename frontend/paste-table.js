/* =========================================================================
 * 简记 · paste-table.js
 * 粘贴 Excel / WPS / 网页 HTML 表格时自动转为 GFM Markdown 表格（2026-12-20）。
 *
 * 规则：
 *  - 仅在编辑区（#noteEditor，非预览态、非代码块内）生效；图片/文件粘贴优先；
 *  - 单格（1×1）不转换，按普通文本粘贴；超大表格（>500 行或 >50 列）放行原生粘贴；
 *  - HTML 表格走 inert DOMParser 解析（无 XSS 风险），支持 colspan/rowspan 与 <br>；
 *  - 无 HTML 表格时，对 ≥2 行 × ≥2 列的制表符文本（TSV）做兜底识别。
 * ========================================================================= */
'use strict';

const _PASTE_TABLE_MAX_ROWS = 500;
const _PASTE_TABLE_MAX_COLS = 50;
const _PASTE_TABLE_MAX_SPAN = 50;

function _extractCellRawText(node) {
  if (!node) return '';
  if (node.nodeType === 3) return node.nodeValue || '';
  if (node.nodeType !== 1 && node.nodeType !== 11) return '';
  const tag = (node.tagName || '').toLowerCase();
  if (tag === 'script' || tag === 'style') return '';
  if (tag === 'br') return '\n';
  const block = tag === 'div' || tag === 'p' || tag === 'li';
  let out = '';
  const kids = node.childNodes || [];
  for (let i = 0; i < kids.length; i++) {
    out += _extractCellRawText(kids[i]);
  }
  return block && out && !out.endsWith('\n') ? out + '\n' : out;
}

function cleanTableCell(raw) {
  const text = String(raw || '')
    .replace(/\u00a0/g, ' ')
    .replace(/\r\n?/g, '\n');
  const lines = text.split('\n')
    .map(line => line.replace(/[ \t]+/g, ' ').trim())
    .filter((line, idx, arr) => line.length > 0 || (idx > 0 && idx < arr.length - 1 && arr[idx - 1] && arr[idx + 1]));
  let joined = lines.join('<br>').replace(/^(?:<br>)+|(?:<br>)+$/g, '').trim();
  if (!joined) return '';
  return joined.replace(/\|/g, '\\|');
}

function _trimGrid(grid) {
  let rows = grid.map(r => r.slice());
  while (rows.length && rows[rows.length - 1].every(c => !c)) rows.pop();
  if (!rows.length) return [];
  let cols = 0;
  for (const r of rows) if (r.length > cols) cols = r.length;
  for (const r of rows) while (r.length < cols) r.push('');
  while (cols > 0 && rows.every(r => !r[cols - 1])) cols--;
  if (cols === 0) return [];
  return rows.map(r => r.slice(0, cols));
}

function parseHtmlTable(html, ParserCtor) {
  if (!html || !/<table\b/i.test(html)) return null;
  const Ctor = ParserCtor || (typeof DOMParser !== 'undefined' ? DOMParser : null);
  if (!Ctor) return null;
  let doc;
  try {
    doc = new Ctor().parseFromString(String(html), 'text/html');
  } catch (e) {
    return null;
  }
  const table = doc && doc.querySelector ? doc.querySelector('table') : null;
  if (!table) return null;

  const allRows = Array.from(table.querySelectorAll('tr')).filter(tr => tr.closest('table') === table);
  if (!allRows.length || allRows.length > _PASTE_TABLE_MAX_ROWS) return null;

  const grid = [];
  const occupied = new Set();

  for (let r = 0; r < allRows.length; r++) {
    const tr = allRows[r];
    const cells = Array.from(tr.children).filter(
      el => (el.tagName === 'TD' || el.tagName === 'TH') && el.closest('table') === table
    );
    let c = 0;
    if (!grid[r]) grid[r] = [];

    for (const cell of cells) {
      while (occupied.has(r + ',' + c)) c++;
      if (c >= _PASTE_TABLE_MAX_COLS) return null;

      const rawCs = parseInt(cell.getAttribute('colspan') || '1', 10);
      const rawRs = parseInt(cell.getAttribute('rowspan') || '1', 10);
      const cs = Number.isFinite(rawCs) && rawCs > 1 ? Math.min(rawCs, _PASTE_TABLE_MAX_SPAN) : 1;
      const rs = Number.isFinite(rawRs) && rawRs > 1 ? Math.min(rawRs, _PASTE_TABLE_MAX_SPAN) : 1;
      if (c + cs > _PASTE_TABLE_MAX_COLS || r + rs > _PASTE_TABLE_MAX_ROWS) return null;

      const value = cleanTableCell(_extractCellRawText(cell));
      for (let dr = 0; dr < rs; dr++) {
        if (!grid[r + dr]) grid[r + dr] = [];
        for (let dc = 0; dc < cs; dc++) {
          const rr = r + dr;
          const cc = c + dc;
          occupied.add(rr + ',' + cc);
          grid[rr][cc] = (dr === 0 && dc === 0) ? value : '';
        }
      }
      c += cs;
    }
  }

  const trimmed = _trimGrid(grid);
  if (!trimmed.length) return null;
  if (trimmed.length > _PASTE_TABLE_MAX_ROWS || trimmed[0].length > _PASTE_TABLE_MAX_COLS) return null;
  if (trimmed.length * trimmed[0].length < 2) return null;
  if (!trimmed.some(r => r.some(c => c.length > 0))) return null;
  return trimmed;
}

function parseTsvTable(text) {
  if (!text || !text.includes('\t')) return null;
  const rawLines = String(text).replace(/\r\n?/g, '\n').split('\n');
  while (rawLines.length && !rawLines[rawLines.length - 1].trim()) rawLines.pop();
  if (rawLines.length < 2 || rawLines.length > _PASTE_TABLE_MAX_ROWS) return null;

  let cols = 0;
  const rows = [];
  for (const line of rawLines) {
    if (!line.includes('\t')) return null;
    const parts = line.split('\t');
    if (parts.length < 2 || parts.length > _PASTE_TABLE_MAX_COLS) return null;
    if (parts.length > cols) cols = parts.length;
    rows.push(parts.map(cleanTableCell));
  }
  if (cols < 2 || cols > _PASTE_TABLE_MAX_COLS) return null;
  const trimmed = _trimGrid(rows);
  if (!trimmed.length || trimmed.length < 2 || trimmed[0].length < 2) return null;
  if (!trimmed.some(r => r.some(c => c.length > 0))) return null;
  return trimmed;
}

function formatMarkdownTable(rows) {
  if (!Array.isArray(rows) || !rows.length || !rows[0].length) return '';
  const cols = rows[0].length;
  const pad = (row, isHeader) => {
    const out = [];
    for (let i = 0; i < cols; i++) {
      const cell = String(row[i] || '');
      out.push(isHeader && !cell ? ' ' : cell);
    }
    return '| ' + out.join(' | ') + ' |';
  };
  const sep = '| ' + new Array(cols).fill('---').join(' | ') + ' |';
  const lines = [pad(rows[0], true), sep];
  for (let i = 1; i < rows.length; i++) lines.push(pad(rows[i], false));
  return lines.join('\n');
}

function isInsideCodeFence(docText, pos) {
  const before = String(docText || '').slice(0, Math.max(0, pos));
  const fences = before.match(/^[ \t]*```/gm);
  return !!(fences && fences.length % 2 === 1);
}

function buildTablePastePayload(rows, docText, sel) {
  if (!Array.isArray(rows) || !rows.length) return null;
  const text = String(docText || '');
  const start = Math.max(0, Math.min(sel && typeof sel.start === 'number' ? sel.start : text.length, text.length));
  const end = Math.max(start, Math.min(sel && typeof sel.end === 'number' ? sel.end : start, text.length));
  if (isInsideCodeFence(text, start)) return null;

  const tableMd = formatMarkdownTable(rows);
  if (!tableMd) return null;

  const lineStart = text.lastIndexOf('\n', Math.max(0, start - 1)) + 1;
  const beforeOnLine = text.slice(lineStart, start);
  const nextNl = text.indexOf('\n', end);
  const afterOnLine = text.slice(end, nextNl === -1 ? text.length : nextNl);

  const prefix = beforeOnLine.trim().length > 0 ? '\n\n' : '';
  const suffix = afterOnLine.trim().length > 0 ? '\n\n' : (end < text.length ? '\n' : '');
  const full = prefix + tableMd + suffix;
  return { text: full, rows: rows.length, cols: rows[0].length };
}

function handleEditorTablePaste(e) {
  if (!e || !e.clipboardData) return false;
  if (!e.target || !e.target.closest || !e.target.closest('#noteEditor')) return false;
  const body = typeof document !== 'undefined' ? document.getElementById('editorBody') : null;
  if (body && body.classList.contains('mode-preview')) return false;
  if (typeof JJEd === 'undefined' || !JJEd.has()) return false;

  const html = e.clipboardData.getData ? (e.clipboardData.getData('text/html') || '') : '';
  const plain = e.clipboardData.getData ? (e.clipboardData.getData('text/plain') || '') : '';
  const rows = parseHtmlTable(html) || parseTsvTable(plain);
  if (!rows) return false;

  const docText = JJEd.getText();
  const sel = JJEd.getSel();
  const payload = buildTablePastePayload(rows, docText, sel);
  if (!payload) return false;

  e.preventDefault();
  const caret = sel.start + payload.text.length;
  JJEd.replaceRange(sel.start, sel.end, payload.text, caret, caret);
  if (typeof toast === 'function') {
    toast('已粘贴为 Markdown 表格（' + payload.rows + ' 行 × ' + payload.cols + ' 列）');
  }
  return true;
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    cleanTableCell,
    parseHtmlTable,
    parseTsvTable,
    formatMarkdownTable,
    isInsideCodeFence,
    buildTablePastePayload,
    handleEditorTablePaste,
  };
}
