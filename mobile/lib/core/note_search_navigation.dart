import 'search_terms.dart';

/// 各自字段内的 UTF-16 半开区间。标签范围相对于第 tagIndex 个标签。
enum HitField { title, tag, body }

typedef NoteHit = ({HitField field, int? tagIndex, int start, int end});

/// 每次从搜索结果打开一篇笔记时创建。来源查询、范围保持不变，
/// 点击大纲、手动移开或切换预览不改变所记住的那一次命中。
class NoteSearchNavigation {
  final String query;
  final String scope;
  final List<NoteHit> hits;
  final int index;
  final bool away;
  final String _body;

  NoteSearchNavigation._(
    this.query,
    this.scope,
    this.hits,
    this.index,
    this.away,
    this._body,
  );

  NoteHit? get current => index < 0 ? null : hits[index];
  bool get canReturn => away && current != null;

  /// 以本地最新原文重新核实，不能把服务端裁剪、折行后的 snippet 当成偏移。
  /// 全部范围沿用搜索卡的标题、标签、正文优先级；限定范围不跨字段跳转。
  factory NoteSearchNavigation({
    required String query,
    required String body,
    String title = '',
    List<String> tags = const [],
    String scope = 'all',
  }) {
    final pattern = searchTermsPattern(query);
    final hits = <NoteHit>[];
    void collect(HitField field, String text, [int? tagIndex]) {
      if (pattern == null || (scope != 'all' && scope != field.name)) return;
      for (final match in pattern.allMatches(text)) {
        hits.add((
          field: field,
          tagIndex: tagIndex,
          start: match.start,
          end: match.end,
        ));
      }
    }

    collect(HitField.title, title);
    for (var i = 0; i < tags.length; i++) {
      collect(HitField.tag, tags[i], i);
    }
    collect(HitField.body, body);

    // 正文首落点跟随服务端摘要：优先完整查询，再按输入顺序找词。
    var index = hits.isEmpty ? -1 : 0;
    if (hits.isNotEmpty && hits.first.field == HitField.body) {
      final terms = searchTerms(query);
      if (terms.length > 1) {
        for (final term in [query.trim(), ...terms]) {
          final match = RegExp(
            RegExp.escape(term),
            caseSensitive: false,
          ).firstMatch(body);
          if (match == null) continue;
          // 短词可能落在一个已高亮的长词内部。
          index = hits.indexWhere((hit) => hit.end > match.start);
          break;
        }
      }
    }
    return NoteSearchNavigation._(
      query,
      scope,
      List.unmodifiable(hits),
      index,
      false,
      body,
    );
  }

  NoteSearchNavigation _select(int position, {bool away = false}) =>
      NoteSearchNavigation._(query, scope, hits, position, away, _body);

  NoteSearchNavigation step(int delta) =>
      hits.isEmpty ? this : _select((index + delta) % hits.length);

  NoteSearchNavigation leaveHit() =>
      current == null || away ? this : _select(index, away: true);
  NoteSearchNavigation returnToHit() => canReturn ? _select(index) : this;

  /// 正文修改或同步后重新查找。单次连续编辑前后的未变区间可以准确映射，
  /// 被改写的命中则退到最近的有效结果。无结果时清空锚点。
  NoteSearchNavigation refresh({
    required String body,
    required String title,
    required List<String> tags,
  }) {
    final next = NoteSearchNavigation(
      query: query,
      scope: scope,
      body: body,
      title: title,
      tags: tags,
    );
    final old = current;
    if (old == null || next.hits.isEmpty) return next;
    var target = old.start;
    if (old.field == HitField.body && _body != body) {
      // 原文后追加同词时，后缀也可能恰好相同。仅前插或删除前文才平移。
      final shift = body.length - _body.length;
      final appended = body.startsWith(_body) && !body.endsWith(_body);
      if (!appended &&
          target + shift >= 0 &&
          body.endsWith(_body.substring(target))) {
        target += shift;
      }
    }
    var nearest = next.index;
    int? distance;
    for (var i = 0; i < next.hits.length; i++) {
      final hit = next.hits[i];
      if (hit.field != old.field || hit.tagIndex != old.tagIndex) continue;
      final d = (hit.start - target).abs();
      if (distance == null || d < distance) {
        nearest = i;
        distance = d;
      }
    }
    return next._select(nearest, away: away);
  }
}
