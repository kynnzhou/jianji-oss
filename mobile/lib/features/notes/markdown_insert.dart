import 'package:flutter/widgets.dart' show TextSelection;

/// 编辑器工具条的纯插入逻辑（与 Web events.js execFormat 语义逐条对齐）：
/// 包裹类命令无占位文案（空选区=光标落中间），表格模板与 Web 同款、光标落首格。
({String text, int start, int end}) wrapMarkdown(
    String text, TextSelection sel, String before, String after) {
  final base = sel.baseOffset.clamp(0, text.length);
  final extent = sel.extentOffset.clamp(0, text.length);
  final s = base <= extent ? base : extent;
  final e = base <= extent ? extent : base;
  final selText = text.substring(s, e);
  final newText = text.substring(0, s) + before + selText + after + text.substring(e);
  final cursor = s + before.length;
  return (text: newText, start: cursor, end: cursor + selText.length);
}

/// 表格模板（Web 同款）：光标处整段插入，光标落第一个单元格。
({String text, int start, int end}) insertTable(String text, TextSelection sel) {
  final at = sel.baseOffset.clamp(0, text.length);
  const tpl = '\n| 事项 | 说明 |\n| --- | --- |\n|  |  |\n|  |  |\n';
  final newText = text.substring(0, at) + tpl + text.substring(at);
  final cursor = at + 3; // '\n| ' 之后
  return (text: newText, start: cursor, end: cursor);
}

/// 列表/任务：选区内每行行首加前缀（Web prefixLines 同款，支持多行）。
({String text, int start, int end}) prefixLines(
    String text, TextSelection sel, String prefix) {
  final base = sel.baseOffset.clamp(0, text.length);
  final extent = sel.extentOffset.clamp(0, text.length);
  final s = base <= extent ? base : extent;
  final e = base <= extent ? extent : base;
  final from = s == 0 ? 0 : text.lastIndexOf('\n', s - 1) + 1;
  var to = text.indexOf('\n', e);
  if (to < 0) to = text.length;
  final lines = text.substring(from, to).split('\n').map((l) => prefix + l).join('\n');
  final newText = text.substring(0, from) + lines + text.substring(to);
  return (text: newText, start: from, end: from + lines.length);
}
