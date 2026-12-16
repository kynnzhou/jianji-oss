import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/features/notes/markdown_insert.dart';

void main() {
  const sel = TextSelection(baseOffset: 0, extentOffset: 0);

  group('wrapMarkdown（对齐 Web events.js wrapSelection：空选区光标落中间）', () {
    test('空选区：插入 ** **，光标在中间，无占位文案', () {
      final r = wrapMarkdown('abc', sel, '**', '**');
      expect(r.text, '****abc'); // 光标在开头：前缀+后缀整体插入，原文随其后
      expect(r.start, 2);
      expect(r.end, 2);
    });

    test('选中文字：前后包裹并选中原文', () {
      final r = wrapMarkdown('hello world',
          const TextSelection(baseOffset: 0, extentOffset: 5), '**', '**');
      expect(r.text, '**hello** world');
      expect(r.start, 2);
      expect(r.end, 7);
    });

    test('选区倒挂（extent < base）同样成立', () {
      final r = wrapMarkdown('hello',
          const TextSelection(baseOffset: 5, extentOffset: 0), '[[', ']]');
      expect(r.text, '[[hello]]');
      expect(r.start, 2);
      expect(r.end, 7);
    });

    test('中间片段包裹', () {
      final r = wrapMarkdown('ab_cd_ef',
          const TextSelection(baseOffset: 3, extentOffset: 5), '`', '`');
      expect(r.text, 'ab_`cd`_ef');
      expect(r.start, 4);
      expect(r.end, 6);
    });
  });

  group('insertTable（Web 同款模板，光标落第一个单元格）', () {
    test('空文本插入', () {
      final r = insertTable('', sel);
      expect(r.text, '\n| 事项 | 说明 |\n| --- | --- |\n|  |  |\n|  |  |\n');
      expect(r.start, 3);
    });

    test('有文本时在光标处插入', () {
      final r = insertTable('abc', const TextSelection(baseOffset: 3, extentOffset: 3));
      expect(r.text, 'abc\n| 事项 | 说明 |\n| --- | --- |\n|  |  |\n|  |  |\n');
      expect(r.start, 6);
    });
  });

  group('prefixLines（列表/任务，多行逐行加前缀）', () {
    test('单行加前缀', () {
      final r = prefixLines('hello', const TextSelection(baseOffset: 2, extentOffset: 2), '- ');
      expect(r.text, '- hello');
      expect(r.start, 0);
    });

    test('多行各加一次前缀（选区须触及最后一行，与 Web prefixLines 同语义）', () {
      final r = prefixLines('a\nb\nc',
          const TextSelection(baseOffset: 0, extentOffset: 6), '- [ ] ');
      expect(r.text, '- [ ] a\n- [ ] b\n- [ ] c');
    });
  });
}
