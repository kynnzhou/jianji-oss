/* =========================================================================
 * 简记 · punctuation.js
 * 中英文标点智能互转纯函数（跳过代码块、行内代码、Markdown 链接/图片、裸 URL 与 HTML 标签）
 * mode: 'to-en'（中文标点 → 英文标点） | 'to-zh'（英文标点 → 中文标点）
 * ========================================================================= */
'use strict';

(function () {
  const ZH_TO_EN = {
    '，': ',', '。': '.', '！': '!', '？': '?', '；': ';', '：': ':',
    '（': '(', '）': ')', '【': '[', '】': ']', '《': '<', '》': '>',
    '“': '"', '”': '"', '‘': "'", '’': "'", '、': ',',
  };
  const EN_TO_ZH = {
    ',': '，', '.': '。', '!': '！', '?': '？', ';': '；', ':': '：',
    '(': '（', ')': '）', '[': '【', ']': '】',
  };
  const PROTECTED_RE = /(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]+`|!?\[[^\]]*\]\([^)]*\)|https?:\/\/[^\s<>)\]]+|<\/?[A-Za-z][^>\n]*>)/g;
  const EN_URL_HOST_RE = /^[A-Za-z0-9._-]+\.[A-Za-z]{2,}/;
  const EN_DECIMAL_RE = /^\d$/;

  function convertSegment(seg, mode) {
    if (!seg) return seg;
    if (mode === 'to-en') {
      let out = '';
      for (let i = 0; i < seg.length; i++) {
        const ch = seg[i];
        out += Object.prototype.hasOwnProperty.call(ZH_TO_EN, ch) ? ZH_TO_EN[ch] : ch;
      }
      return out;
    }
    if (mode === 'to-zh') {
      let out = '';
      for (let i = 0; i < seg.length; i++) {
        const ch = seg[i];
        if (!Object.prototype.hasOwnProperty.call(EN_TO_ZH, ch)) {
          out += ch;
          continue;
        }
        const prev = i > 0 ? seg[i - 1] : '';
        const next = i + 1 < seg.length ? seg[i + 1] : '';
        // 保留小数点/版本号（如 3.14、v1.0.49）和英文域名/文件名（如 foo.txt）
        if (ch === '.') {
          const afterDot = seg.slice(i + 1);
          if ((/\d/.test(prev) && /\d/.test(next)) || EN_URL_HOST_RE.test(afterDot) || prev === '.' || next === '.') {
            out += ch;
            continue;
          }
        }
        // 紧贴 ASCII 字母/数字内部的冒号（如 http:、8:30、key: value）仅在括号或中文语境转全角
        if (ch === ':' && (/\d/.test(prev) && EN_DECIMAL_RE.test(next))) {
          out += ch;
          continue;
        }
        // 逗号若紧夹在两个数字之间（如 1,000），保留半角
        if (ch === ',' && /\d/.test(prev) && /\d/.test(next)) {
          out += ch;
          continue;
        }
        // 成对括号内部若全是 ASCII URL/路径（如 (https://...)），保持半角
        if (ch === '(') {
          const close = seg.indexOf(')', i + 1);
          if (close > i && /^https?:\/\/\S+$/.test(seg.slice(i + 1, close))) {
            out += seg.slice(i, close + 1);
            i = close;
            continue;
          }
        }
        out += EN_TO_ZH[ch];
      }
      return out;
    }
    return seg;
  }

  function convertPunctuation(text, mode) {
    const src = String(text == null ? '' : text);
    if (mode !== 'to-en' && mode !== 'to-zh') return src;
    let out = '';
    let last = 0;
    PROTECTED_RE.lastIndex = 0;
    let m;
    while ((m = PROTECTED_RE.exec(src)) !== null) {
      out += convertSegment(src.slice(last, m.index), mode);
      out += m[0];
      last = PROTECTED_RE.lastIndex;
    }
    out += convertSegment(src.slice(last), mode);
    return out;
  }

  globalThis.convertPunctuation = convertPunctuation;
})();
