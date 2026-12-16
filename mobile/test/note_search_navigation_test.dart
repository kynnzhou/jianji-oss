import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/note_search_navigation.dart';
import 'package:jianji_mobile/core/search_terms.dart';

void main() {
  NoteSearchNavigation search(String body, [String query = '预算']) =>
      NoteSearchNavigation(query: query, body: body);

  test('守卫：命中范围与搜索卡逐词高亮完全一致，偏移保留 CRLF 与代理对', () {
    const body = '𠮷\r\n项目计划 A.B axb 项目预算预算';
    const query = ' 项目 项目计划 a.b 预算 预算 ';
    final state = search(body, query);
    final segments = splitBySearchTerms(body, searchTermsPattern(query));
    expect(
      state.hits.map((h) => body.substring(h.start, h.end)),
      segments.where((s) => s.isHit).map((s) => s.text),
    );
    expect(state.hits.first.start, 4);
    expect(state.hits.length, 5);
    expect(state.hits.last.end, body.length);
  });

  test('整句优先，分散命中按查询词序选择首落点，前后切换按原文顺序', () {
    final phrase = search('乙 甲，甲 乙', '甲 乙');
    expect(phrase.current!.start, 4);
    expect(phrase.step(-1).current!.start, 2);
    expect(search('乙在前，甲在后', '甲 乙').current!.start, 4);
    expect(search('只有乙', '甲 乙').current!.start, 2);
  });

  test('全部范围沿用标题、标签、正文排序，单字段范围不串位', () {
    NoteSearchNavigation scoped(String scope) => NoteSearchNavigation(
      scope: scope,
      title: '总预算',
      tags: ['工作', '年预算'],
      body: '月预算',
      query: '预算',
    );
    final all = scoped('all');
    expect(all.hits.map((h) => h.field), HitField.values);
    expect(all.step(1).current, (
      field: HitField.tag,
      tagIndex: 1,
      start: 1,
      end: 3,
    ));
    for (final field in HitField.values) {
      expect(scoped(field.name).hits.single.field, field);
    }
    expect(
      NoteSearchNavigation(query: '预算', scope: 'tag', body: '预算').hits,
      isEmpty,
    );
  });

  test('空查询、正文无匹配与已过期的结果均不生成虚假选区', () {
    for (final s in [search('预算', ' \t\n'), search(''), search('换了内容')]) {
      expect(s.hits, isEmpty);
      expect(s.index, -1);
      expect(s.leaveHit().canReturn, isFalse);
      expect(s.step(-1).returnToHit().current, isNull);
    }
  });

  test('跨章、反复离开后仍回到第二处，前后循环且不修改旧状态', () {
    final first = search('预算\n# 第二节\n预算\n# 第三节\n预算');
    final second = first.step(1);
    final away = second.leaveHit().leaveHit();
    expect(away.canReturn, isTrue);
    expect(away.returnToHit().current, second.current);
    expect(away.returnToHit().canReturn, isFalse);
    expect(away.step(1).canReturn, isFalse);
    expect(first.step(-1).index, 2);
    expect(first.step(-1).step(1).index, 0);
    expect(first.index, 0);
    expect(() => first.hits.clear(), throwsUnsupportedError);
  });

  test('末尾追加相同关键词保留当前位置，前插同词则跟随原文', () {
    final before = search('项目预算');
    int at(String text) =>
        before.refresh(body: text, title: '', tags: []).current!.start;
    expect(at('项目预算，年度预算'), 2);
    expect(at('年度预算，项目预算'), 7);
  });

  test('正文前方新增同词或删除前文后，回到原命中', () {
    const old = '预算 / 预算 / 预算';
    final before = search(old).step(1).leaveHit();
    final inserted = before.refresh(body: '预算 / $old', title: '', tags: []);
    expect(inserted.returnToHit().index, 2);
    final deleted = inserted.refresh(body: '预算 / 预算', title: '', tags: []);
    expect(deleted.returnToHit().index, 0);
    expect(deleted.canReturn, isTrue);
  });

  test('原命中删除后回退到邻近结果，全部删除后取消返回入口', () {
    final before = search('预算、预算与预算。').step(1).leaveHit();
    final changed = before.refresh(body: '预算、与预算。', title: '', tags: []);
    expect(changed.current!.start, 4);
    final empty = changed.refresh(body: '无', title: '', tags: []);
    expect(empty.canReturn, isFalse);
    expect(empty.current, isNull);
  });
}
