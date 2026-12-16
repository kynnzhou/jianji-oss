// Round52：搜索多个词——查询串按空白拆成词，结果里每个词各亮各的。
// 此前整串当一个关键词：「项目 预算」只有摘要里真的连着写出「项目 预算」（带空格）才会亮。
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/search_terms.dart';

void main() {
  group('searchTerms', () {
    test('按空白拆词，首尾与多余空白不算', () {
      expect(searchTerms('  项目   预算 '), ['项目', '预算']);
      expect(searchTerms('项目'), ['项目']);
      expect(searchTerms(''), []);
      expect(searchTerms('   '), []);
    });
  });

  group('searchTermsPattern + splitBySearchTerms', () {
    List<(String, bool)> split(String text, String query) => splitBySearchTerms(text, searchTermsPattern(query))
        .map((p) => (p.text, p.isHit))
        .toList();

    test('每个词各亮各的，哪怕中间隔着别的字', () {
      expect(split('项目的预算还没批', '项目 预算'),
          [('项目', true), ('的', false), ('预算', true), ('还没批', false)]);
    });

    test('不分大小写；正则特殊字符按字面匹配', () {
      expect(split('完成 100% PROGRESS 顺利', 'progress 100%'),
          [('完成 ', false), ('100%', true), (' ', false), ('PROGRESS', true), (' 顺利', false)]);
      expect(split('a.b 与 axb', 'a.b'), [('a.b', true), (' 与 axb', false)]);
    });

    test('长的词在前：「项目」不会把「项目计划」只亮一半', () {
      expect(split('这是项目计划书', '项目 项目计划'), [('这是', false), ('项目计划', true), ('书', false)]);
    });

    test('没有词或一处都没命中：整段原样返回', () {
      expect(split('随便一段文字', ''), [('随便一段文字', false)]);
      expect(split('随便一段文字', '   '), [('随便一段文字', false)]);
      expect(split('随便一段文字', '项目'), [('随便一段文字', false)]);
      expect(split('', '项目'), [('', false)]);
    });
  });
}
