/// 搜索词（Web core.js searchTerms 的移动端镜像；搜索结果卡的高亮用）。
/// 查询串按空白拆成词。多个词 = 每个词都要出现——匹配本身在服务端做（/api/search），
/// 网页、安卓、外部应用走同一个口径；这里只负责把结果里出现的那几个词亮出来。
library;

/// 查询串按空白拆成的词（首尾与多余空白不算）。
List<String> searchTerms(String q) =>
    q.trim().split(RegExp(r'\s+')).where((t) => t.isNotEmpty).toList();

/// 这些词的正则（命中任一词即算，不分大小写）。长的词在前：「项目」不会抢在「项目计划」
/// 前面把后者只亮一半。没有词时返回 null。
RegExp? searchTermsPattern(String q) {
  final parts = searchTerms(q)..sort((a, b) => b.length - a.length);
  if (parts.isEmpty) return null;
  return RegExp(parts.map(RegExp.escape).join('|'), caseSensitive: false);
}

/// 把文本按搜索词切开：命中的片段 isHit = true（给调用方上色），其余原样。
/// 没有词或一处都没命中时，整段文本作为一个非命中片段返回。
List<({String text, bool isHit})> splitBySearchTerms(String text, RegExp? pattern) {
  if (pattern == null || text.isEmpty) return [(text: text, isHit: false)];
  final out = <({String text, bool isHit})>[];
  var last = 0;
  for (final m in pattern.allMatches(text)) {
    if (m.start > last) out.add((text: text.substring(last, m.start), isHit: false));
    out.add((text: m.group(0)!, isHit: true));
    last = m.end;
  }
  if (last < text.length) out.add((text: text.substring(last), isHit: false));
  return out;
}
