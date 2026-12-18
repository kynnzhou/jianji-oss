/* =========================================================================
 * 简记 · cm6-ta.js —— textarea 后备后端（Round35 · B1）
 * CM6 bundle 加载失败/极旧内核时的完整功能兜底：行为与历史 textarea 版逐字对齐
 * （execCommand('insertText') 撤销安全写入、回车续列表/Tab 缩进/任务空格补全——
 * 纯逻辑走 cm6-pure.js 单源）。由 cm6-editor.js 门面在 mode='ta' 时装配。
 * ========================================================================= */
'use strict';

window.__jjTaBackend = function () {
  const P = window.__jjEditorPure;
  let ta = null, opts = null;

  // 撤销安全的选区写入（原 events-editfmt.js editorInsert 单源收编至此）
  function insert(start, end, text, caretStart, caretEnd) {
    ta.focus();
    ta.setSelectionRange(start, end);
    let ok = false;
    try { ok = document.execCommand('insertText', false, text); } catch (e) { /* 极旧内核走兜底 */ }
    if (!ok) ta.value = ta.value.slice(0, start) + text + ta.value.slice(end);
    ta.selectionStart = caretStart != null ? caretStart : start + text.length;
    ta.selectionEnd = caretEnd != null ? caretEnd : ta.selectionStart;
  }

  function fireChange() { if (opts) opts.onChange(ta.value); }

  // 回车续列表 / Tab 缩进 / 任务空格补全（原 handleEditorKeys 语义，逻辑在 cm6-pure）
  function onKeydown(e) {
    if (e.ctrlKey || e.metaKey) return;
    if (e.key === ' ') {
      const pos = ta.selectionStart;
      if (pos !== ta.selectionEnd) return;
      const ls = P.lineStartOf(ta.value, pos);
      const rep = P.taskSpaceRep(ta.value.slice(ls, pos));
      if (!rep) return;
      e.preventDefault();
      insert(ls, pos, rep, ls + rep.length, ls + rep.length);
      fireChange();
    } else if (e.key === 'Enter' && !e.shiftKey) {
      const pos = ta.selectionStart;
      if (pos !== ta.selectionEnd) return;
      const ls = P.lineStartOf(ta.value, pos);
      const lineText = ta.value.slice(ls, pos);
      const cb = P.codeBlockEnter ? P.codeBlockEnter(ta.value, pos) : null;
      if (cb) {
        e.preventDefault();
        const ins = '\n' + cb.indent;
        insert(pos, pos, ins, pos + ins.length, pos + ins.length);
        fireChange();
        return;
      }
      const prefix = P.listContPrefix(lineText);
      if (prefix === null) return; // 非列表行保持默认换行
      e.preventDefault();
      if (prefix === '') {
        insert(ls, pos, '\n', ls + 1, ls + 1); // 空列表项：清前缀退出列表
      } else {
        const indent = (lineText.match(/^\s*/) || [''])[0];
        const insText = '\n' + indent + prefix;
        insert(pos, pos, insText, pos + insText.length, pos + insText.length);
      }
      fireChange();
    } else if (e.key === 'Tab') {
      e.preventDefault();
      const pos = ta.selectionStart, end = ta.selectionEnd;
      if (pos !== end) {
        const ls = P.lineStartOf(ta.value, pos);
        const block = ta.value.slice(ls, end);
        const shifted = P.indentBlock(block, e.shiftKey);
        insert(ls, end, shifted, ls, ls + shifted.length);
        fireChange();
      } else if (!e.shiftKey) {
        insert(pos, end, '  ', pos + 2, pos + 2);
        fireChange();
      }
      // Shift+Tab 空选区：无可反缩进，不动内容也不触发保存链（复核修复：空触发会白刷 updatedAt）
    }
  }

  return {
    mount(host, o) {
      opts = o;
      ta = document.createElement('textarea');
      ta.className = 'jj-ta';
      ta.placeholder = o.placeholder || '';
      ta.value = o.doc || '';
      ta.addEventListener('input', fireChange);
      ta.addEventListener('focus', () => o.onFocus && o.onFocus());
      ta.addEventListener('blur', () => o.onBlur && o.onBlur());
      ta.addEventListener('keydown', onKeydown);
      host.appendChild(ta);
      if (o.readonly) { ta.readOnly = true; }
      setTimeout(() => o.onMounted && o.onMounted(ta), 0);
    },
    destroy() { if (ta) { ta.remove(); ta = null; } opts = null; },
    getText() { return ta ? ta.value : ''; },
    setText(v) { if (!ta) return; ta.value = v; fireChange(); },
    getSel() { return ta ? { start: ta.selectionStart, end: ta.selectionEnd } : { start: 0, end: 0 }; },
    setSel(a, b) { if (ta) { ta.selectionStart = a; ta.selectionEnd = b; } },
    isFocused() { return !!ta && document.activeElement === ta; },
    focus() { if (ta) ta.focus(); },
    replaceRange(start, end, text, caretStart, caretEnd) {
      if (!ta) return;
      insert(start, end, text, caretStart, caretEnd);
      fireChange();
    },
    insertText(text) {
      if (!ta) return;
      const s = ta.selectionStart, e = ta.selectionEnd;
      insert(s, e, text, s + text.length, s + text.length);
      fireChange();
    },
    wrapSel(before, after) {
      if (!ta) return;
      const s = ta.selectionStart, e = ta.selectionEnd;
      const inner = ta.value.slice(s, e);
      insert(s, e, before + inner + after, s + before.length, s + before.length + inner.length);
      fireChange();
    },
    prefixLines(prefix) {
      if (!ta) return;
      const s = ta.selectionStart, e = ta.selectionEnd;
      const from = P.lineStartOf(ta.value, s);
      const nl = ta.value.indexOf('\n', e);
      const to = nl < 0 ? ta.value.length : nl;
      const lines = ta.value.slice(from, to).split('\n').map(l => prefix + l).join('\n');
      insert(from, to, lines, from, from + lines.length);
      fireChange();
    },
    caretRect(pos) {
      // 门面契约形状 {top,bottom,left}：measureCaretXY 的 y=光标行底边（浮层以它为上/下锚）
      const c = measureCaretXY(ta, pos);
      if (!c) return null;
      const lh = parseFloat(getComputedStyle(ta).lineHeight) || 26;
      return { top: c.y, bottom: c.y + lh, left: c.x };
    },
    hostRect() { return ta.getBoundingClientRect(); },
    lineBounds(idx) {
      const v = ta.value; let start = 0;
      for (let k = 0; k < idx; k++) {
        const nl = v.indexOf('\n', start);
        if (nl < 0) { start = v.length; break; }
        start = nl + 1;
      }
      let end = v.indexOf('\n', start);
      if (end < 0) end = v.length;
      return { start, end };
    },
    lineCount() { return ta.value.split('\n').length; },
    metrics() {
      const st = getComputedStyle(ta);
      return {
        padL: parseFloat(st.paddingLeft) || 36,
        padT: parseFloat(st.paddingTop) || 10,
        lh: parseFloat(st.lineHeight) || 26,
        rect: ta.getBoundingClientRect(),
        scrollTop: ta.scrollTop,
      };
    },
    scroller() { return ta; },
    scrollFrac() { const m = ta.scrollHeight - ta.clientHeight; return m > 0 ? ta.scrollTop / m : 0; },
    setScrollFrac(p) { const m = ta.scrollHeight - ta.clientHeight; ta.scrollTop = m > 0 ? p * m : 0; },
  };
};
