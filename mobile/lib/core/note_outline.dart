/// Markdown ATX 标题。行号从 0 起，范围是原文整行的 UTF-16 [start, end)，不含换行。
typedef NoteHeading = ({int level, String text, int line, int start, int end});

final _lineBreak = RegExp(r'\r\n?|\n');
final _heading = RegExp(r'^ {0,3}(#{1,6})(?=[ \t])');
final _closingHashes = RegExp(r'[ \t]+#+[ \t]*$');
final _fence = RegExp(r'^ {0,3}(`{3,}|~{3,})(.*)$');

/// 只扫描正文，不把笔记标题、#标签、缩进代码或围栏内部的示例加入大纲。
List<NoteHeading> noteOutline(String body) {
  final headings = <NoteHeading>[];
  String? fence;
  var start = 0;
  var line = 0;
  void scan(int end) {
    final source = body.substring(start, end);
    final marker = _fence.firstMatch(source);
    if (marker != null) {
      final run = marker[1]!;
      final rest = marker[2]!;
      final open = fence;
      if (open != null) {
        if (run.startsWith(open) && rest.trim().isEmpty) fence = null;
      } else if (run[0] != '`' || !rest.contains('`')) {
        fence = run;
      }
      return;
    }
    if (fence != null) return;
    final match = _heading.firstMatch(source);
    if (match == null) return;
    final text = source
        .substring(match.end)
        .replaceFirst(_closingHashes, '')
        .trim();
    if (text.isEmpty) return;
    headings.add((
      level: match[1]!.length,
      text: text,
      line: line,
      start: start,
      end: end,
    ));
  }

  for (final separator in _lineBreak.allMatches(body)) {
    scan(separator.start);
    line++;
    start = separator.end;
  }
  if (start < body.length) scan(body.length);
  return List.unmodifiable(headings);
}

/// 取光标或视口顶部之前最后一节。前言和空大纲没有当前章节。
NoteHeading? headingAt(List<NoteHeading> headings, int offset) {
  var lo = 0;
  var hi = headings.length;
  while (lo < hi) {
    final mid = (lo + hi) ~/ 2;
    if (headings[mid].start <= offset) {
      lo = mid + 1;
    } else {
      hi = mid;
    }
  }
  return lo == 0 ? null : headings[lo - 1];
}
