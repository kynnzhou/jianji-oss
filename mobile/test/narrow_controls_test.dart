import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/theme.dart';
import 'package:jianji_mobile/features/notes/editor_toolbar.dart';
import 'package:jianji_mobile/features/search/search_screen.dart';
import 'package:material_ui/material_ui.dart';

void main() {
  Future<void> narrow(WidgetTester tester, Widget home) async {
    tester.view.physicalSize = const Size(320, 568);
    tester.view.devicePixelRatio = 1;
    tester.platformDispatcher.textScaleFactorTestValue = 1.4;
    addTearDown(tester.view.reset);
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    await tester.pumpWidget(
      ProviderScope(
        child: MaterialApp(theme: jianjiLightTheme(), home: home),
      ),
    );
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  }

  testWidgets('窄屏大字：搜索范围可以换行，每一项都可选择', (tester) async {
    await narrow(tester, const SearchScreen());
    for (final name in ['标题', '标签', '正文', '全部']) {
      final chip = find.widgetWithText(ChoiceChip, name);
      await tester.tap(chip);
      await tester.pumpAndSettle();
      expect(tester.widget<ChoiceChip>(chip).selected, isTrue);
      expect(tester.getRect(chip).right, lessThanOrEqualTo(320));
      expect(tester.takeException(), isNull);
    }
  });

  testWidgets('窄屏大字：插入和撤销都可点，底板可滚动选中表格', (tester) async {
    var undo = false;
    var table = false;
    await narrow(
      tester,
      Scaffold(
        bottomNavigationBar: EditorToolbar(
          canUndo: true,
          canRedo: false,
          uploading: false,
          onUndo: () => undo = true,
          onRedo: () {},
          onWrap: (_, _) {},
          onStrike: () {},
          onWikilink: () {},
          onImage: () {},
          onTable: () => table = true,
        ),
      ),
    );
    await tester.tap(find.byTooltip('撤销'));
    expect(undo, isTrue);
    expect(tester.getRect(find.text('插入')).right, lessThanOrEqualTo(320));
    await tester.tap(find.text('插入'));
    await tester.pumpAndSettle();
    expect(find.text('插入两列表格模板'), findsOneWidget);
    await tester.ensureVisible(find.text('表格'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('表格'));
    await tester.pumpAndSettle();
    expect(table, isTrue);
    expect(tester.takeException(), isNull);
  });
}
