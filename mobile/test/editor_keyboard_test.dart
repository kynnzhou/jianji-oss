import 'package:drift/native.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/editor_layout.dart';
import 'package:jianji_mobile/core/theme.dart';
import 'package:jianji_mobile/data/app_database.dart';
import 'package:jianji_mobile/features/auth/providers.dart';
import 'package:jianji_mobile/features/notes/editor_screen.dart';
import 'package:jianji_mobile/features/notes/editor_toolbar.dart';
import 'package:jianji_mobile/features/notes/editor_widgets.dart';
import 'package:jianji_mobile/features/notes/sync_status_views.dart';
import 'package:jianji_mobile/sync/sync_engine.dart';
import 'package:material_ui/material_ui.dart';

import 'sync_engine_test.dart' show FakeApi, dirtyNote;

void main() {
  late AppDatabase db;
  late SyncEngine engine;
  final body = find.byWidgetPredicate((w) => w is TextField && w.expands);
  final title = find.byWidgetPredicate((w) => w is TextField && w.decoration?.hintText == '标题');
  final tag = find.descendant(of: find.byType(EditorTagRow), matching: find.byType(TextField));
  const original = '沿着北山街向西，穿过一排梧桐。';
  final row = dirtyNote('lake', title: '沿着西湖，慢慢走', content: original, tags: '["lake","散步"]');

  setUp(() {
    db = AppDatabase(NativeDatabase.memory());
    engine = SyncEngine(FakeApi(), db);
  });
  tearDown(() async {
    engine.dispose();
    await db.close();
  });

  Future<void> show(
    WidgetTester tester, {
    double scale = 1.4,
    bool search = false,
    bool fresh = false,
    SyncPhase phase = SyncPhase.idle,
  }) async {
    tester.view.physicalSize = const Size(320, 568);
    tester.view.devicePixelRatio = 1;
    tester.view.padding = const FakeViewPadding(top: 32);
    tester.platformDispatcher.textScaleFactorTestValue = scale;
    addTearDown(tester.view.reset);
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    if (!fresh) await db.into(db.notes).insert(row);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          appDatabaseProvider.overrideWithValue(db),
          syncEngineProvider.overrideWithValue(engine),
          syncStatusProvider.overrideWith((_) => Stream.value(SyncStatus(phase))),
        ],
        child: MaterialApp(
          theme: jianjiLightTheme(),
          home: EditorScreen(noteId: fresh ? null : 'lake', initialSearchQuery: search ? '沿着' : null),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  Future<void> keyboard(WidgetTester tester, [double bottom = 283]) async {
    tester.view.viewInsets = FakeViewPadding(bottom: bottom);
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  }

  void visible(WidgetTester tester, double minHeight) {
    final box = tester.getRect(body);
    expect(box.height, greaterThanOrEqualTo(minHeight));
    expect(box.bottom, lessThanOrEqualTo(tester.getRect(find.byType(EditorToolbar)).top));
    expect(tester.widget<TextField>(body).focusNode!.hasFocus, isTrue);
  }

  Future<void> close(WidgetTester tester) async {
    await tester.pump(const Duration(milliseconds: 550));
    await tester.pumpAndSettle();
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(milliseconds: 100));
  }

  test('纸面按实际余高切换；标题在编辑时保留，关闭键盘恢复全部控件', () {
    EditorLayout layout(double h, {bool input = true, bool editing = false}) =>
        editorLayout(height: h, scale: 1.4, keyboard: input, editingHeader: editing);
    expect(layout(91), EditorLayout.writing);
    expect(layout(91, editing: true), EditorLayout.compact);
    expect(layout(140), EditorLayout.compact);
    expect(layout(400), EditorLayout.full);
    expect(layout(140, input: false), EditorLayout.full);
  });

  for (final scale in [1.0, 1.4]) {
    testWidgets('320×568 字号 $scale：正文、选区和焦点跨键盘开合保留', (tester) async {
      await show(tester, scale: scale);
      await tester.showKeyboard(body);
      final controller = tester.widget<TextField>(body).controller!;
      const selection = TextSelection(baseOffset: 2, extentOffset: 6);
      controller.selection = selection;
      await keyboard(tester);
      visible(tester, 75);
      expect(title, findsOneWidget);
      expect(find.text('已存本机'), findsOneWidget);
      expect(tag, findsNothing);
      expect(controller.selection, selection);
      await keyboard(tester, 0);
      expect(tester.widget<TextField>(body).controller, same(controller));
      expect(controller.selection, selection);
      expect(tag, findsOneWidget);
      await close(tester);
    });
  }

  testWidgets('定位栏保留；格式插入、撤销和结束定位共享选区', (tester) async {
    await show(tester, search: true);
    await tester.showKeyboard(body);
    await keyboard(tester);
    visible(tester, 65);
    expect(title, findsNothing);
    final controller = tester.widget<TextField>(body).controller!;
    controller.selection = const TextSelection(baseOffset: 2, extentOffset: 5);
    await tester.tap(find.byTooltip('加粗'));
    await tester.pumpAndSettle();
    expect(controller.text, startsWith('沿着**北山街**'));
    await tester.tap(find.byTooltip('撤销'));
    await tester.pumpAndSettle();
    expect(controller.text, original);
    final before = controller.value;
    await tester.tap(find.byTooltip('结束定位'));
    await tester.pumpAndSettle();
    expect(tester.widget<TextField>(body).controller!.value, before);
    expect(title, findsOneWidget);
    visible(tester, 75);
    await close(tester);
  });

  testWidgets('新建可直接点教学页，清空最后一字不丢焦点', (tester) async {
    await show(tester, fresh: true);
    await tester.tap(find.text('从这里开始写'));
    await tester.pumpAndSettle();
    await keyboard(tester);
    visible(tester, 75);
    await tester.enterText(body, '湖');
    await tester.pump();
    expect(find.text('保存中…'), findsOneWidget);
    await tester.enterText(body, '');
    await keyboard(tester, 0);
    visible(tester, 75);
    await close(tester);
  });

  testWidgets('搜索入口极矮纸面，标题与标签输入焦点和未提交文字保留', (tester) async {
    await show(tester, search: true);
    for (final field in [title, tag]) {
      await tester.enterText(field, '湖山');
      final controller = tester.widget<TextField>(field).controller!;
      await keyboard(tester);
      expect(tester.widget<TextField>(field).focusNode!.hasFocus, isTrue);
      expect(tester.widget<TextField>(field).controller, same(controller));
      expect(tester.getRect(field).bottom, lessThan(tester.getRect(find.byType(EditorToolbar)).top));
      await keyboard(tester, 0);
      expect(tester.widget<TextField>(field).controller!.text, '湖山');
    }
    await close(tester);
  });

  for (final entry in {
    SyncPhase.offline: '待同步',
    SyncPhase.error: '同步失败',
    SyncPhase.conflict: '有冲突',
  }.entries) {
    testWidgets('定位与${entry.value}同时出现，仍可编辑并打开同步面板', (tester) async {
      await show(tester, search: true, phase: entry.key);
      await tester.showKeyboard(body);
      await keyboard(tester);
      visible(tester, 40);
      expect(find.byType(OfflineBanner), findsNothing);
      await tester.tap(find.text(entry.value));
      await tester.pumpAndSettle();
      expect(find.text('同步与恢复'), findsOneWidget);
      await close(tester);
    });
  }

  testWidgets('键盘动画跨过完整纸面临界点时，保留至少一行正文与内边距', (tester) async {
    await show(tester);
    await tester.showKeyboard(body);
    for (final inset in [25, 49, 70, 90, 110, 130, 190, 280, 304, 325]) {
      await keyboard(tester, inset.toDouble());
      final height = tester.getSize(body).height;
      final requiredHeight = find.byType(EditorTagRow).evaluate().isEmpty ? 40 : 68;
      expect(height, greaterThanOrEqualTo(requiredHeight), reason: 'inset = $inset');
    }
    await close(tester);
  });

  testWidgets('常规手机可保留完整纸面，很多标签也不挤掉正文', (tester) async {
    await show(tester);
    tester.view.physicalSize = const Size(360, 800);
    await tester.pumpAndSettle();
    for (var i = 0; i < 8; i++) {
      await tester.enterText(tag, '湖山系列很长很长的标签要能放得下$i');
      await tester.testTextInput.receiveAction(TextInputAction.done);
      await tester.pump();
    }
    await tester.showKeyboard(body);
    await keyboard(tester, 310);
    expect(tag, findsOneWidget);
    visible(tester, 69);
    await close(tester);
  });

  testWidgets('本机写入失败不被同步异常覆盖，重试成功后才清除', (tester) async {
    await show(tester, search: true, phase: SyncPhase.error);
    await tester.showKeyboard(body);
    await keyboard(tester);
    await db.delete(db.notes).go();
    await tester.enterText(body, '要保留的文字');
    await tester.pump(const Duration(milliseconds: 500));
    await tester.pumpAndSettle();
    expect(find.text('保存失败 · 重试'), findsOneWidget);
    expect(find.text('同步失败'), findsOneWidget);
    visible(tester, 40);
    await db.into(db.notes).insert(row);
    await tester.tap(find.text('保存失败 · 重试'));
    await tester.pumpAndSettle();
    expect(find.text('保存失败 · 重试'), findsNothing);
    expect((await db.select(db.notes).getSingle()).content, '要保留的文字');
    await close(tester);
  });
}
