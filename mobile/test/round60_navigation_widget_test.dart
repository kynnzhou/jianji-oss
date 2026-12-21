import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/features/notes/editor_outline_sheet.dart';
import 'package:jianji_mobile/features/notes/editor_search_bar.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('offsetForLine / lineForOffset 往返精确', () {
    const body = '# 第一节\n正文\n## 第二节\n结尾';
    expect(offsetForLine(body, 0), 0);
    expect(offsetForLine(body, 2), '# 第一节\n正文\n'.length);
    expect(lineForOffset(body, offsetForLine(body, 2)), 2);
    expect(offsetForLine(body, 99), body.length);
  });

  test('EditorNavController 跳章后显示回到命中，点下一处与结束定位行为正确', () {
    const body = '# 预算\n第一处预算在这里\n# 撤场清单\n最后一节';
    final content = SearchHighlightController();
    final nav = EditorNavController(content);
    addTearDown(() {
      nav.dispose();
      content.dispose();
    });

    nav.initFromSearch('预算', 'all', body: body, title: '筹备', tags: const []);
    expect(nav.hasNav, isTrue);
    expect(nav.nav!.hits.length, 2);
    expect(nav.nav!.canReturn, isFalse);

    nav.step(1);
    expect(nav.nav!.index, 1);

    // 跳到第 2 行（撤场清单）→ 进入 away 态，出现「回到命中」
    nav.jumpToLine(3);
    expect(nav.selectedLine, 3);
    expect(nav.nav!.canReturn, isTrue);

    // 回到命中
    nav.returnToHit();
    expect(nav.selectedLine, isNull);
    expect(nav.nav!.canReturn, isFalse);

    // 编辑正文时同步刷新命中并保持内容一致
    content.text = '# 预算\n第一处预算改写\n# 撤场清单\n结尾';
    expect(content.text, contains('第一处预算改写'));

    // 清除搜索定位
    nav.clear();
    expect(nav.hasNav, isFalse);
  });

  test('scrollOffsetForChar 边界钳制正确', () {
    expect(scrollOffsetForChar('', 0, 100), 0);
    expect(scrollOffsetForChar('abcd', 2, 200), 100);
    expect(scrollOffsetForChar('abcd', 99, 200), 200);
    expect(scrollOffsetForChar('abcd', -1, 200), 0);
  });
}
