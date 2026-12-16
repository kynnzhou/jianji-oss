// CM6 库面出口（Round35 · B1 编辑器内核立项）。
// 只导出 frontend/cm6-*.js 实际用到的 API——esbuild 据此摇树，
// vendor 产物保持最小；增删导出后重跑 node tools/build-cm6.mjs 重建产物。
// 版本 pin 见 package.json devDependencies（--save-exact）。

export {
  Compartment,
  EditorSelection,
  EditorState,
  Prec,
  Range,
  RangeSet,
  StateEffect,
} from '@codemirror/state';

export {
  Decoration,
  EditorView,
  ViewPlugin,
  WidgetType,
  crosshairCursor,
  drawSelection,
  dropCursor,
  keymap,
  placeholder, // 6.43 起为具名导出（旧版曾是 EditorView.placeholder 静态）
  rectangularSelection,
} from '@codemirror/view';
// 注意：lineWrapping 是 EditorView 的静态属性（EditorView.lineWrapping），非具名导出。

export {
  indentUnit,
  syntaxTree,
} from '@codemirror/language';

export {
  defaultKeymap,
  history,
  historyKeymap,
  indentWithTab,
  redo,
  undo,
} from '@codemirror/commands';

export {
  deleteMarkupBackward,
  insertNewlineContinueMarkup,
  markdown,
  markdownLanguage,
} from '@codemirror/lang-markdown';

// GFM = [Table, TaskList, Strikethrough, Autolink]（@lezer/markdown 官方捆绑）
export { GFM } from '@lezer/markdown';
