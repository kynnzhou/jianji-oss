/* =========================================================================
 * 简记 · cm6-editor.js —— 编辑器门面（Round35 · B1 CM6 编辑器立项）
 * 所有旧 textarea 调用点的唯一入口：window.JJEd。
 *  - 双后端：CM6（vendor/cm6/cm6.bundle.js 异步注入）+ textarea 完整兜底
 *    （__jjTaBackend，bundle 失败/极旧内核时行为与历史版逐字一致）；
 *  - bundle 未就绪时先挂 textarea，就绪后同实例热切换（内容保留）；
 *  - 撤销：CM6 history（官方命令事务=userEvent input，一步一撤销）；
 *    textarea 后备走 execCommand('insertText')（历史语义不变）；
 *  - Live Preview 装饰见 cm6-live.js；纯逻辑见 cm6-pure.js；
 *  - 版本历史只读预览：mountReadonly（CM6 只读视图，失败回退纯文本）。
 * 加载顺序（index.html）：cm6-pure → cm6-live → cm6-ta → 本文件（均在 render.js 前）。
 * ========================================================================= */
'use strict';

const JJEd = (function () {
  const P = window.__jjEditorPure;
  let lib = null;          // window.JJCM6Lib
  let libState = 'none';   // none | loading | ok | failed
  let libWaiters = [];
  let backend = null;      // 当前后端（kind: 'cm6' | 'ta'）
  let opts = null;         // 当前 attach 的选项
  let wrap = null;         // 挂载容器（.text-area-wrap）
  let roView = null;       // 只读预览视图（历史版本弹窗）

  /* ---------- bundle 加载器（首次 attach 触发，不进首屏） ---------- */
  function ensureLib() {
    if (libState === 'ok') return Promise.resolve(true);
    if (libState === 'failed') return Promise.resolve(false);
    // 库已在场（测试夹具预置 / 重复注入防护）：直接采信，不再注入
    if (window.JJCM6Lib) { lib = window.JJCM6Lib; libState = 'ok'; return Promise.resolve(true); }
    if (libState === 'loading') return new Promise(res => libWaiters.push(res));
    libState = 'loading';
    return new Promise((res) => {
      const s = document.createElement('script');
      s.src = 'vendor/cm6/cm6.bundle.js';
      s.onload = () => {
        lib = window.JJCM6Lib;
        libState = lib ? 'ok' : 'failed';
        libWaiters.forEach(w => w(libState === 'ok'));
        libWaiters = [];
        res(libState === 'ok');
      };
      s.onerror = () => {
        libState = 'failed';
        libWaiters.forEach(w => w(false));
        libWaiters = [];
        res(false);
      };
      document.head.appendChild(s);
    });
  }

  /* ---------- CM6 后端 ---------- */
  function cm6Backend() {
    let view = null, o = null;
    const { EditorState, EditorView, Decoration } = lib;

    // 行首「[ ]/[x]」+空格 → 任务语法（语义与 textarea 后备一致，逻辑在 cm6-pure）
    const taskSpace = (v) => {
      const sel = v.state.selection.main;
      if (!sel.empty) return false;
      const line = v.state.doc.lineAt(sel.from);
      const rep = P.taskSpaceRep(v.state.doc.sliceString(line.from, sel.from));
      if (!rep) return false;
      v.dispatch({ changes: { from: line.from, to: sel.from, insert: rep },
        selection: { anchor: line.from + rep.length }, userEvent: 'input' });
      return true;
    };
    // Tab：块缩进/插入两空格；Shift+Tab：整行/块反缩进
    const tabKey = (shift) => (v) => {
      const st = v.state, sel = st.selection.main;
      if (sel.empty && !shift) {
        v.dispatch({ changes: { from: sel.from, to: sel.to, insert: '  ' },
          selection: { anchor: sel.from + 2 }, userEvent: 'input' });
        return true;
      }
      if (sel.empty && shift) {
        const l = st.doc.lineAt(sel.from);
        const shifted = P.indentBlock(st.doc.sliceString(l.from, l.to), true);
        if (shifted === st.doc.sliceString(l.from, l.to)) return true;
        v.dispatch({ changes: { from: l.from, to: l.to, insert: shifted },
          selection: { anchor: Math.min(sel.from, l.from + shifted.length) }, userEvent: 'input' });
        return true;
      }
      const from = st.doc.lineAt(sel.from).from, to = st.doc.lineAt(sel.to).to;
      const shifted = P.indentBlock(st.doc.sliceString(from, to), shift);
      v.dispatch({ changes: { from, to, insert: shifted },
        selection: { anchor: from, head: from + shifted.length }, userEvent: 'input' });
      return true;
    };
    // Round63：围栏代码块内回车自动续缩进（非代码块返回 false，交回官方列表续写）
    const codeBlockKey = (v) => {
      if (!P.codeBlockEnter) return false;
      const sel = v.state.selection.main;
      if (!sel.empty) return false;
      const doc = v.state.doc.toString();
      const cb = P.codeBlockEnter(doc, sel.from);
      if (!cb) return false;
      const ins = '\n' + cb.indent;
      v.dispatch({
        changes: { from: sel.from, to: sel.to, insert: ins },
        selection: { anchor: sel.from + ins.length },
        userEvent: 'input',
      });
      return true;
    };

    return {
      kind: 'cm6',
      mount(host, o2) {
        o = o2;
        const exts = [
          lib.markdown({ extensions: lib.GFM, addKeymap: false, completeHTMLTags: false }),
          window.__jjLivePreview(lib, { readonly: !!o2.readonly }),
          lib.history(),
          lib.drawSelection(),
          lib.dropCursor(),
          lib.rectangularSelection(),
          lib.crosshairCursor(),
          EditorView.lineWrapping,
          o2.placeholder ? lib.placeholder(o2.placeholder) : [],
          lib.keymap.of([
            { key: ' ', run: taskSpace },
            { key: 'Tab', run: tabKey(false) },
            { key: 'Shift-Tab', run: tabKey(true) },
            { key: 'Enter', run: codeBlockKey },
            { key: 'Enter', run: lib.insertNewlineContinueMarkup },
            { key: 'Backspace', run: lib.deleteMarkupBackward },
            ...lib.historyKeymap,
            ...lib.defaultKeymap,
          ]),
          EditorView.updateListener.of((u) => {
            if (u.docChanged && o && o.onChange) o.onChange(u.state.doc.toString());
          }),
        ];
        view = new EditorView({ state: EditorState.create({ doc: o2.doc || '', extensions: exts }), parent: host });
        view.contentDOM.addEventListener('focus', () => o && o.onFocus && o.onFocus());
        view.contentDOM.addEventListener('blur', () => o && o.onBlur && o.onBlur());
        setTimeout(() => o && o.onMounted && o.onMounted(view.scrollDOM), 0);
      },
      destroy() { if (view) { view.destroy(); view = null; } o = null; },
      getText() { return view ? view.state.doc.toString() : ''; },
      // 程序化整篇替换：重建视图（换新撤销栈，Ctrl+Z 不会一键清空整篇）；
      // 与 textarea 后备一致，完成后精确触发一次 onChange（收尾链单源）
      setText(v) {
        if (!view) return;
        const host = view.dom.parentElement;
        const prevOpts = o;
        this.destroy();
        this.mount(host, Object.assign({}, prevOpts, { doc: v }));
        if (o && o.onChange) o.onChange(v);
      },
      getSel() { const s = view.state.selection.main; return { start: s.from, end: s.to }; },
      setSel(a, b) { view.dispatch({ selection: { anchor: a, head: b != null ? b : a } }); },
      isFocused() { return view.hasFocus; },
      focus() { view.focus(); },
      replaceRange(start, end, text, caretStart, caretEnd) {
        const sel = caretStart != null
          ? { anchor: caretStart, head: caretEnd != null ? caretEnd : caretStart }
          : undefined;
        view.dispatch({ changes: { from: start, to: end, insert: text }, selection: sel, userEvent: 'input' });
      },
      insertText(text) {
        const sel = view.state.selection.main;
        view.dispatch({ changes: { from: sel.from, to: sel.to, insert: text },
          selection: { anchor: sel.from + text.length }, userEvent: 'input' });
      },
      wrapSel(before, after) {
        const st = view.state, sel = st.selection.main;
        const inner = st.doc.sliceString(sel.from, sel.to);
        view.dispatch({ changes: { from: sel.from, to: sel.to, insert: before + inner + after },
          selection: { anchor: sel.from + before.length, head: sel.from + before.length + inner.length },
          userEvent: 'input' });
      },
      prefixLines(prefix) {
        const st = view.state, sel = st.selection.main;
        const from = st.doc.lineAt(sel.from).from, to = st.doc.lineAt(sel.to).to;
        const lines = st.doc.sliceString(from, to).split('\n').map(l => prefix + l).join('\n');
        view.dispatch({ changes: { from, to, insert: lines },
          selection: { anchor: from, head: from + lines.length }, userEvent: 'input' });
      },
      caretRect(pos) {
        const c = view.coordsAtPos(pos);
        return c ? { top: c.top, bottom: c.bottom, left: c.left } : null;
      },
      hostRect() { return view.scrollDOM.getBoundingClientRect(); },
      lineBounds(idx) { const l = view.state.doc.line(idx + 1); return { start: l.from, end: l.to }; },
      lineCount() { return view.state.doc.lines; },
      metrics() {
        const cs = getComputedStyle(view.contentDOM);
        return {
          padL: parseFloat(cs.paddingLeft) || 36,
          padT: parseFloat(cs.paddingTop) || 10,
          lh: parseFloat(cs.lineHeight) || 26,
          rect: view.scrollDOM.getBoundingClientRect(),
          scrollTop: view.scrollDOM.scrollTop,
        };
      },
      scroller() { return view.scrollDOM; },
      scrollFrac() { const el = view.scrollDOM, m = el.scrollHeight - el.clientHeight; return m > 0 ? el.scrollTop / m : 0; },
      setScrollFrac(p) { const el = view.scrollDOM, m = el.scrollHeight - el.clientHeight; el.scrollTop = m > 0 ? p * m : 0; },
    };
  }

  /* ---------- 装配 / 热切换 ---------- */
  function mountWith(kind, o) {
    if (backend) { try { backend.destroy(); } catch (e) { /* 容错换后端 */ } backend = null; }
    const host = document.createElement('div');
    // id 固定挂当前宿主：focusin/快捷键/浮层的 closest('#noteEditor') 判定双后端通用
    host.className = 'jj-ed-host';
    host.id = 'noteEditor';
    wrap.innerHTML = '';
    wrap.appendChild(host);
    const b = kind === 'cm6' ? cm6Backend() : window.__jjTaBackend();
    try {
      b.mount(host, o);
      backend = b;
    } catch (e) {
      // CM6 运行时创建失败：降级 textarea（红线⑩：功能不能没），异常必须留痕可诊
      if (kind === 'cm6') {
        if (window.console) console.error('[cm6] 挂载失败，降级 textarea：', e);
        libState = 'failed';
        mountWith('ta', o);
        return;
      }
      throw e;
    }
  }

  /* ---------- 门面 ---------- */
  const api = {
    mode() { return backend ? backend.kind : 'none'; },
    cm6Ready() { return libState === 'ok'; },
    has() { return !!backend; },
    getText() { return backend ? backend.getText() : ''; },
    setText(v) { if (backend) backend.setText(v); },
    getSel() { return backend ? backend.getSel() : { start: 0, end: 0 }; },
    setSel(a, b) { if (backend) backend.setSel(a, b); },
    isFocused() { return backend ? backend.isFocused() : false; },
    focus() { if (backend) backend.focus(); },
    focusEnd() { if (backend) { backend.focus(); const n = backend.getText().length; backend.setSel(n, n); } },
    replaceRange(start, end, text, cs, ce) { if (backend) backend.replaceRange(start, end, text, cs, ce); },
    insertText(text) { if (backend) backend.insertText(text); },
    wrapSel(before, after) { if (backend) backend.wrapSel(before, after); },
    prefixLines(prefix) { if (backend) backend.prefixLines(prefix); },
    caretRect(pos) { return backend ? backend.caretRect(pos) : null; },
    hostRect() { return backend ? backend.hostRect() : new DOMRect(0, 0, 0, 0); },
    lineBounds(i) { return backend ? backend.lineBounds(i) : { start: 0, end: 0 }; },
    lineCount() { return backend ? backend.lineCount() : 0; },
    metrics() { return backend ? backend.metrics() : null; },
    scroller() { return backend ? backend.scroller() : null; },
    scrollFrac() { return backend ? backend.scrollFrac() : 0; },
    setScrollFrac(p) { if (backend) backend.setScrollFrac(p); },
    detach() {
      if (backend) { try { backend.destroy(); } catch (e) { /* 容错 */ } backend = null; }
      opts = null; wrap = null;
    },

    // 编辑面挂载：bundle 未就绪先挂 textarea，就绪后同容器热切换（内容/光标保留）
    attach(wrapEl, o) {
      wrap = wrapEl; opts = o;
      if (libState === 'ok') { mountWith('cm6', o); return; }
      if (libState === 'failed') { mountWith('ta', o); return; }
      mountWith('ta', o);
      const pending = backend;
      ensureLib().then((ok) => {
        if (!ok || backend !== pending || wrap !== wrapEl) return;
        const cur = pending.getText();
        const sel = pending.getSel();
        const next = Object.assign({}, o, { doc: cur });
        mountWith('cm6', next);
        const n = backend.getText().length;
        backend.setSel(Math.min(sel.end, n), Math.min(sel.end, n));
      }).catch((e) => {
        // 热切换失败留痕并保持 textarea 可用（红线⑩：功能不能没）
        if (window.console) console.error('[cm6] 热切换失败：', e);
        libState = 'failed';
      });
    },

    // 只读预览（历史版本弹窗）：CM6 只读视图 + Live Preview（任务点击禁用）；失败回退纯文本
    mountReadonly(el, text) {
      if (roView) { try { roView.destroy(); } catch (e) { /* 容错重建 */ } roView = null; }
      if (libState !== 'ok') {
        if (libState === 'failed') { el.textContent = text; return; }
        ensureLib().then((ok) => {
          if (!ok) { el.textContent = text; return; }
          // 期间未被覆盖重挂才补 CM6（对比当前内容，粗糙但足够）
          if (!roView && el.textContent === text) this.mountReadonly(el, text);
        });
        el.textContent = text;
        return;
      }
      try {
        el.textContent = ''; // 清掉静态占位/上次残留（CM6 只 append 不清容器）
        const { EditorState, EditorView } = lib;
        roView = new EditorView({
          state: EditorState.create({
            doc: text || '',
            extensions: [
              lib.markdown({ extensions: lib.GFM, addKeymap: false, completeHTMLTags: false }),
              window.__jjLivePreview(lib, { readonly: true }),
              EditorView.lineWrapping,
              EditorView.editable.of(false),
            ],
          }),
          parent: el,
        });
        el.classList.add('jj-ro');
      } catch (e) {
        el.textContent = text;
      }
    },
  };
  return api;
})();
window.JJEd = JJEd;
