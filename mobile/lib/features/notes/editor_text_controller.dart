import 'package:material_ui/material_ui.dart';

import '../../core/search_terms.dart';

/// 带搜索关键词高亮的文本控制器（复用 core/search_terms.dart 单源词表）。
class SearchHighlightController extends TextEditingController {
  String? _query;
  String? _scope;

  void setSearch(String? query, String? scope) {
    final nextQ = (query == null || query.trim().isEmpty) ? null : query.trim();
    final nextS = scope ?? 'all';
    if (_query == nextQ && _scope == nextS) return;
    _query = nextQ;
    _scope = nextS;
    notifyListeners();
  }

  @override
  TextSpan buildTextSpan({required BuildContext context, TextStyle? style, required bool withComposing}) {
    final text = value.text;
    final q = _query;
    if (q == null || text.isEmpty || (withComposing && value.isComposingRangeValid)) {
      return super.buildTextSpan(context: context, style: style, withComposing: withComposing);
    }
    final pattern = searchTermsPattern(q);
    if (pattern == null) return TextSpan(style: style, text: text);
    final scheme = Theme.of(context).colorScheme;
    final spans = <TextSpan>[];
    var cursor = 0;
    for (final m in pattern.allMatches(text)) {
      if (m.start > cursor) spans.add(TextSpan(text: text.substring(cursor, m.start)));
      spans.add(
        TextSpan(
          text: text.substring(m.start, m.end),
          style: TextStyle(
            backgroundColor: scheme.primary.withValues(alpha: 0.18),
            color: scheme.primary,
            fontWeight: FontWeight.w600,
          ),
        ),
      );
      cursor = m.end;
    }
    if (cursor < text.length) spans.add(TextSpan(text: text.substring(cursor)));
    return TextSpan(style: style, children: spans);
  }
}
