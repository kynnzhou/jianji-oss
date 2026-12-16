import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/note_outline.dart';

void main() {
  group('noteOutline', () {
    test('层级、缩进、制表分隔和尾标记，保留 C# 与重复标题', () {
      final outline = noteOutline(
        '# 概览\n  ## C# ###  \n###\t详情\n#### 详情\n##### 五\n   ###### 六',
      );
      expect(outline.map((h) => h.level), [1, 2, 3, 4, 5, 6]);
      expect(outline.map((h) => h.text), ['概览', 'C#', '详情', '详情', '五', '六']);
      expect(outline[2].start, lessThan(outline[3].start));
    });

    test('行号和整行范围对应原文，换行与非 BMP 字符不能导致偏移', () {
      const body = '𠮷\r\n\r\n  ## 说明 ##\r正文\n# 末节';
      final outline = noteOutline(body);
      expect(outline.first, (level: 2, text: '说明', line: 2, start: 6, end: 16));
      expect(outline.last.line, 4);
      expect(outline.last.end, body.length);
      expect(outline.map((h) => body.substring(h.start, h.end)), [
        '  ## 说明 ##',
        '# 末节',
      ]);
    });

    test('空白标题、标签、转义、引用、缩进代码和超长标记不入大纲', () {
      expect(noteOutline(''), isEmpty);
      expect(
        noteOutline('#\n##  \n# ###\n#标签\n\\# 标题\n> # 引用\n    # 代码\n####### 七'),
        isEmpty,
      );
    });

    test('围栏须同字符、长度足够且无尾随正文才闭合，未闭合时忽略至文末', () {
      const body = '''# 开头
  ````md
# 示例
```
## 仍在代码中
~~~~
```` not closed
### 仍在代码中
`````  
## 正文
~~~dart
# 示例
~~~
# 结尾
```
# 忽略''';
      expect(noteOutline(body).map((h) => h.text), ['开头', '正文', '结尾']);
    });

    test('光标在前言、标题起点、正文和文末时取所在章节', () {
      const body = '序\n# 同名\n说明\n## 同名\n末尾';
      final outline = noteOutline(body);
      expect(headingAt([], 0), isNull);
      expect(headingAt(outline, -1), isNull);
      expect(headingAt(outline, 1), isNull);
      expect(headingAt(outline, outline.last.start - 1), outline.first);
      expect(headingAt(outline, outline.last.start), outline.last);
      expect(headingAt(outline, body.length), outline.last);
    });
  });
}
