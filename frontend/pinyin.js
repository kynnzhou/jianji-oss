/* =========================================================================
 * 简记 · pinyin.js
 * 零依赖汉字拼音首字母速搜（基于内置 Intl.Collator('zh-CN-u-co-pinyin')）
 * 用于列表即时过滤：输入 jj 命中「简记」，输入 bb 命中「备份」，支持多词组合。
 * ========================================================================= */
'use strict';

(function () {
  const LETTERS = 'abcdefghjklmnopqrstwxyz';
  const BOUNDS = '阿八擦搭妸发旮哈丌咔垃妈拏噢妑七呥撒他屲夕丫匝';
  const CJK_RE = /[\u4e00-\u9fff]/;
  const CJK_ALL_RE = /[^\u4e00-\u9fff]+/g;
  let _collator = null;
  let _collatorReady = false;

  function getCollator() {
    if (_collatorReady) return _collator;
    _collatorReady = true;
    try {
      if (typeof Intl !== 'undefined' && typeof Intl.Collator === 'function') {
        _collator = new Intl.Collator('zh-CN-u-co-pinyin');
      }
    } catch (_) {
      _collator = null;
    }
    return _collator;
  }

  function charInitial(ch) {
    if (!CJK_RE.test(ch)) return ch.toLowerCase();
    const col = getCollator();
    if (!col) return ch;
    for (let i = LETTERS.length - 1; i >= 0; i--) {
      if (col.compare(ch, BOUNDS[i]) >= 0) return LETTERS[i];
    }
    return ch;
  }

  function pinyinInitials(text) {
    const s = String(text || '');
    if (!s || !CJK_RE.test(s)) return '';
    let out = '';
    for (let i = 0; i < s.length; i++) {
      const ch = s[i];
      if (CJK_RE.test(ch)) out += charInitial(ch);
      else if (/[a-zA-Z0-9]/.test(ch)) out += ch.toLowerCase();
    }
    return out;
  }

  function pinyinCompact(text) {
    return String(text || '').replace(CJK_ALL_RE, '').toLowerCase();
  }

  // 判断 haystack 是否匹配纯字母查询词 term（支持全拼前缀或首字母子串/前缀）
  function pinyinMatch(haystack, term) {
    const q = String(term || '').trim().toLowerCase();
    if (!q || !/^[a-z]+$/.test(q)) return false;
    const src = String(haystack || '');
    if (!CJK_RE.test(src)) return false;
    const initials = pinyinInitials(src);
    return initials.includes(q);
  }

  globalThis.pinyinInitials = pinyinInitials;
  globalThis.pinyinMatch = pinyinMatch;
  globalThis.pinyinCompact = pinyinCompact;
})();
