/* =========================================================================
 * 简记 · cm6-live.js —— Live Preview 轻渲染（Round35 · B1，Obsidian Live Preview 同款）
 * 非光标行渲染式呈现：标题放大、粗体/斜体/删除线/行内代码等标记隐藏、代码块底色、
 * 任务清单可点勾选、链接/内链着色；光标或选区落在某行时该行回落显示 Markdown 源码。
 * 全部走 CSS 类 + 既有令牌（style.css jj-* 节），深色随令牌自动生效。
 * 本文件在 CM6 bundle 就绪前加载，导出工厂函数，由 cm6-editor.js 注入库后调用。
 * ========================================================================= */
'use strict';

// 工厂：L = window.JJCM6Lib（tools/cm6-entry.js 导出面）；opts.readonly 禁任务点击
window.__jjLivePreview = function (L, opts) {
  const { Decoration, EditorView, ViewPlugin, WidgetType, syntaxTree } = L;
  const RO = !!(opts && opts.readonly);

  /* ---- 可点勾选框（Widget 替换 [x]/[ ]，点击改写源码，与 Obsidian 一致） ---- */
  class TaskBox extends WidgetType {
    constructor(done, pos) { super(); this.done = done; this.pos = pos; }
    eq(o) { return o.done === this.done && o.pos === this.pos; }
    toDOM(view) {
      const el = document.createElement('span');
      el.className = 'jj-task' + (this.done ? ' done' : '');
      el.setAttribute('role', 'checkbox');
      el.setAttribute('aria-checked', this.done ? 'true' : 'false');
      el.setAttribute('aria-label', this.done ? '取消完成' : '标记完成');
      if (!RO) el.addEventListener('mousedown', (e) => {
        e.preventDefault();
        view.dispatch({
          changes: { from: this.pos, to: this.pos + 3, insert: this.done ? '[ ]' : '[x]' },
          userEvent: 'input',
        });
        view.focus();
      });
      return el;
    }
    ignoreEvent() { return false; }
  }

  const HIDE = Decoration.mark({ class: 'jj-hide' });
  const markTo = (arr, from, to, cls) => arr.push(Decoration.mark({ class: cls }).range(from, to));
  const lineTo = (arr, from, cls) => arr.push(Decoration.line({ class: cls }).range(from));
  const lineClass = (doc, pos, cls, arr) => lineTo(arr, doc.lineAt(pos).from, cls);

  // 选区与 [from,to) 所在行相交 → 该行回落显示源码（隐藏类装饰全部跳过）
  function reveals(sel, doc, from, to) {
    const a = doc.lineAt(from), b = doc.lineAt(to);
    for (const r of sel) {
      if (r.from <= a.to && r.to >= a.from) return true;
      if (b.from !== a.from && r.from <= b.to && r.to >= b.from) return true;
    }
    return false;
  }

  function build(view) {
    const st = view.state, doc = st.doc, sel = st.selection.ranges;
    const deco = [], atomic = [];
    // 隐藏标记进两套集合：decorations（真正渲染 display:none）+ atomicRanges（光标/删除按块跳）
    const hideBoth = (from, to) => { deco.push(HIDE.range(from, to)); atomic.push(HIDE.range(from, to)); };
    const fenced = []; // 代码块行区间（wikilink 扫描要跳过）

    for (const vis of view.visibleRanges) {
      syntaxTree(st).iterate({
        from: vis.from, to: vis.to,
        enter: (node) => {
          const n = node.name, f = node.from, t = node.to;
          if (n === 'FencedCode' || n === 'CodeBlock') {
            fenced.push([f, t]);
            for (let pos = f; pos <= t;) {
              const l = doc.lineAt(pos);
              lineTo(deco, l.from, 'jj-codeblock');
              if (l.to >= t) break;
              pos = l.to + 1;
            }
            return; // 继续下沉：CodeMark/CodeInfo 走 jj-dim
          }
          if (/^ATXHeading[1-6]$/.test(n)) {
            const lv = Number(n.slice(-1));
            lineClass(doc, f, lv === 1 ? 'jj-hd1' : lv === 2 ? 'jj-hd2' : 'jj-hd3', deco);
            return; // 下沉处理 HeaderMark
          }
          if (n === 'SetextHeading1' || n === 'SetextHeading2') {
            lineClass(doc, f, n === 'SetextHeading1' ? 'jj-hd1' : 'jj-hd2', deco);
            return;
          }
          if (n === 'HeaderMark') { if (!reveals(sel, doc, f, t)) hideBoth(f, t); return; }
          if (n === 'Blockquote') { lineClass(doc, f, 'jj-quote', deco); return; }
          if (n === 'QuoteMark' || n === 'CodeInfo' || n === 'TableDelimiter' ||
              n === 'ListMark' || n === 'CodeMark') { markTo(deco, f, t, 'jj-dim'); return; }
          if (n === 'HorizontalRule') { lineClass(doc, f, 'jj-hr', deco); return; }
          if (n === 'TaskMarker') {
            if (!reveals(sel, doc, f, t)) {
              const done = /^\[[xX]\]/.test(doc.sliceString(f, f + 3));
              const w = Decoration.replace({ widget: new TaskBox(done, f) });
              deco.push(w.range(f, t));
              atomic.push(w.range(f, t));
              if (done) lineClass(doc, f, 'jj-done', deco);
            }
            return;
          }
          if (n === 'InlineCode') {
            markTo(deco, f + 1, t - 1, 'jj-codeinline');
            if (!reveals(sel, doc, f, t)) { hideBoth(f, f + 1); hideBoth(t - 1, t); }
            return false; // 标记已自行处理，不再下沉
          }
          if (n === 'Emphasis' || n === 'StrongEmphasis' || n === 'Strikethrough') {
            const ml = n === 'Emphasis' ? 1 : 2;
            markTo(deco, f + ml, t - ml, n === 'Emphasis' ? 'jj-em' : n === 'StrongEmphasis' ? 'jj-strong' : 'jj-del');
            if (!reveals(sel, doc, f, t)) { hideBoth(f, f + ml); hideBoth(t - ml, t); }
            return; // 下沉：嵌套强调仍要处理
          }
          if (n === 'Link') {
            if (reveals(sel, doc, f, t)) return false; // 光标行显示原始源码
            const kids = [];
            for (let c = node.node.firstChild; c; c = c.nextSibling) kids.push(c);
            const marks = kids.filter(k => k.name === 'LinkMark');
            const url = kids.find(k => k.name === 'URL');
            for (const k of marks) hideBoth(k.from, k.to);
            if (url) hideBoth(url.from, url.to);
            if (marks.length >= 2) markTo(deco, marks[0].to, marks[marks.length - 1].from, 'jj-link');
            return false;
          }
          if (n === 'URL') {
            const p = node.node.parent;
            if (!p || p.name !== 'Link') markTo(deco, f, t, 'jj-link'); // 自动链接/裸 URL
            return;
          }
          return;
        },
      });
    }

    // wikilink 扫描（lezer 不识别 [[..]]；跳过代码块行；观感对齐预览 .wikilink）
    const inFenced = (pos) => fenced.some(r => pos >= r[0] && pos < r[1]);
    for (const vis of view.visibleRanges) {
      for (let pos = vis.from; pos <= vis.to;) {
        const l = doc.lineAt(pos);
        if (!inFenced(l.from)) {
          const text = doc.sliceString(l.from, l.to);
          const re = /\[\[([^\[\]\n]+)\]\]/g;
          let m;
          while ((m = re.exec(text))) {
            const sf = l.from + m.index, se = sf + m[0].length;
            const link = parseWikiLink(m[1]);
            if (!link.title && !link.anchor) continue;
            const missing = !wikiTarget(link.title);
            markTo(deco, sf, se, missing ? 'jj-wikilink-missing' : 'jj-wikilink');
            if (!reveals(sel, doc, sf, sf + 2)) { hideBoth(sf, sf + 2); hideBoth(se - 2, se); }
          }
        }
        if (l.to >= vis.to) break;
        pos = l.to + 1;
      }
    }

    // Round42 六色高亮扫描（lezer 不识别 ==..== 与 mark 标签；跳代码块，观感对齐预览 mark）
    for (const vis of view.visibleRanges) {
      for (let pos = vis.from; pos <= vis.to;) {
        const l = doc.lineAt(pos);
        if (!inFenced(l.from)) {
          const text = doc.sliceString(l.from, l.to);
          const re = /==([^=\n]+)==|<mark class="(hl-c[1-6])">([\s\S]*?)<\/mark>/g;
          let m;
          while ((m = re.exec(text))) {
            const a = l.from + m.index, b = a + m[0].length;
            if (m[1] !== undefined) {
              // ==高亮==：两侧 == 隐藏，内容琥珀底
              markTo(deco, a + 2, b - 2, 'jj-hl');
              if (!reveals(sel, doc, a, b)) { hideBoth(a, a + 2); hideBoth(b - 2, b); }
            } else {
              // <mark class="hl-cN">六色</mark>：标签隐藏，内容带色底
              const openLen = m[0].indexOf('>') + 1;
              markTo(deco, a + openLen, b - 7, 'jj-hlc ' + m[2]);
              if (!reveals(sel, doc, a, b)) { hideBoth(a, a + openLen); hideBoth(b - 7, b); }
            }
          }
        }
        if (l.to >= vis.to) break;
        pos = l.to + 1;
      }
    }

    return { decos: Decoration.set(deco, true), atomics: Decoration.set(atomic, true) };
  }

  // 装饰集经 spec 显式提供（⚠️ @codemirror/view 6.40+ 废除实例属性约定，实测 6.43 静默丢装饰）；
  // atomics 供 atomicRanges 取用。语法解析是异步的：构造时树还空，解析推进（tree 换了对象）必须补一轮重建。
  const plugin = ViewPlugin.fromClass(class {
    constructor(view) {
      this.tree = syntaxTree(view.state);
      const b = build(view);
      this.decorations = b.decos; this.atomics = b.atomics;
    }
    update(u) {
      const tree = syntaxTree(u.state);
      if (u.docChanged || u.selectionSet || u.viewportChanged || u.geometryChanged || tree !== this.tree) {
        this.tree = tree;
        const b = build(u.view);
        this.decorations = b.decos; this.atomics = b.atomics;
      }
    }
  }, { decorations: (v) => v.decorations });

  const atomicExt = EditorView.atomicRanges.of((v) => {
    const p = v.plugin(plugin);
    return p ? p.atomics : Decoration.none;
  });

  return [plugin, atomicExt];
};
