import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:drift/drift.dart' show Value;
import 'package:drift/native.dart';
import 'package:jianji_mobile/core/api_client.dart';
import 'package:jianji_mobile/core/models.dart';
import 'package:jianji_mobile/core/tags.dart';
import 'package:jianji_mobile/data/app_database.dart';
import 'package:jianji_mobile/features/auth/providers.dart';
import 'package:jianji_mobile/features/notes/editor_screen.dart';
import 'package:jianji_mobile/sync/sync_engine.dart';

/// 编辑器防抖尾笔（M4）与历史/删除存在性解禁（L5）的小组件测试。

class _NoopApi extends JianjiApi {
  @override
  Future<SyncApplied> syncNotes({
    List<NoteDto> upsertNotes = const [],
    List<NotebookDto> upsertNotebooks = const [],
    List<String> deleteNoteIds = const [],
    Map<String, int> deleteNoteVersions = const {},
    List<String> deleteNotebookIds = const [],
  }) async =>
      SyncApplied(
        notebooks: upsertNotebooks.length,
        notes: upsertNotes.length,
        stale: 0,
        deletedNotebooks: 0,
        deletedNotes: 0,
        rejected: const [],
      );

  @override
  Future<({List<NotebookDto> notebooks, List<NoteDto> notes})> getNotes() async =>
      (notebooks: const <NotebookDto>[], notes: const <NoteDto>[]);
}

void main() {
  test('decodeTags 损坏容错（对齐后端 _tags_of）', () {
    expect(decodeTags('["a","b"]'), ['a', 'b']);
    expect(decodeTags('不是JSON'), isEmpty);
    expect(decodeTags(''), isEmpty);
    expect(decodeTags('"字符串而非数组"'), isEmpty);
    expect(decodeTags('[1,null,"x"]'), ['1', 'null', 'x']); // 非字符串元素转字符串不抛
  });

  group('编辑器', () {
    late AppDatabase db;
    late SyncEngine engine;

    Future<void> pumpEditor(WidgetTester tester, {String? noteId}) async {
      await tester.pumpWidget(ProviderScope(
        overrides: [
          appDatabaseProvider.overrideWithValue(db),
          syncEngineProvider.overrideWithValue(engine),
        ],
        child: MaterialApp(home: EditorScreen(noteId: noteId)),
      ));
      await tester.pump(const Duration(milliseconds: 50)); // 让 _load 完成
    }

    setUp(() {
      db = AppDatabase(NativeDatabase.memory());
      engine = SyncEngine(_NoopApi(), db);
    });
    tearDown(() async {
      engine.dispose();
      await db.close();
    });

    testWidgets('M4: dispose 时未触发防抖的编辑立即落本地写', (tester) async {
      await pumpEditor(tester); // 新建：noteId=null
      await tester.enterText(find.byType(TextField).first, '尾笔标题');
      await tester.pump(const Duration(milliseconds: 100)); // <400ms，防抖未响
      // 模拟返回手势销毁页面：dispose 应补一次本地写
      await tester.pumpWidget(const SizedBox());
      // fake-async 区用 pump 排空微任务链（内存 Drift 写入不依赖真实计时器）
      await tester.pump();
      await tester.pump();

      final rows = await db.select(db.notes).get();
      expect(rows, hasLength(1));
      expect(rows.single.title, '尾笔标题');
    });

    testWidgets('M4: 无改动时 dispose 不产生多余写入', (tester) async {
      await pumpEditor(tester);
      await tester.pumpWidget(const SizedBox());
      await tester.pump();
      await tester.pump();
      expect(await db.select(db.notes).get(), isEmpty);
    });

    testWidgets('L5: 显式新建 → 首存前历史/删除菜单保持禁用', (tester) async {
      await pumpEditor(tester);
      await tester.tap(find.byTooltip('更多操作'));
      await tester.pumpAndSettle();
      InkWell rowTap(String label) => tester.widget<InkWell>(
          find.ancestor(of: find.text(label), matching: find.byType(InkWell)).first);
      expect(rowTap('删除笔记').onTap, isNull);
      expect(rowTap('历史版本').onTap, isNull);
      await tester.tapAt(const Offset(20, 20)); // 点遮罩关 sheet
      await tester.pumpAndSettle();

      // 编辑一笔后本地落库 → 解禁
      await tester.enterText(find.byType(TextField).first, '首存');
      await tester.pump(const Duration(milliseconds: 500)); // 防抖触发 _save
      await tester.tap(find.byTooltip('更多操作'));
      await tester.pumpAndSettle();
      expect(rowTap('删除笔记').onTap, isNotNull);
      expect(rowTap('历史版本').onTap, isNotNull);

      // 收尾三连：关掉还开着的 sheet → 显式卸载 → 带时长排空。首存触发的镜像行
      // watch 在 dispose 取消时，drift 会用 Timer.run 发关闭回执（零时长定时器）——
      // 不主动以非零时长排掉会挂上「无悬挂定时器」不变量（其余用例未触发首存不受影响）
      await tester.tapAt(const Offset(20, 20));
      await tester.pumpAndSettle();
      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(milliseconds: 50));
      await tester.pump(const Duration(milliseconds: 50));
    });

    testWidgets('L5: 本地已存在的笔记 → 菜单直接可用', (tester) async {
      await db.into(db.notes).insert(NotesCompanion.insert(
            id: 'real',
            notebookId: 'nb1',
            title: const Value('有'),
            content: const Value(''),
            tags: const Value('[]'),
            createdAt: 1,
            updatedAt: 2,
          ));
      await pumpEditor(tester, noteId: 'real');
      await tester.tap(find.byTooltip('更多操作'));
      await tester.pumpAndSettle();
      final rowTap = tester.widget<InkWell>(
          find.ancestor(of: find.text('删除笔记'), matching: find.byType(InkWell)).first);
      expect(rowTap.onTap, isNotNull);

      // 收尾排空：loadExisting 订阅的镜像行 watch 在 dispose 取消时，drift 以
      // Timer.run 发关闭回执（零时长），不主动排掉会挂上「无悬挂定时器」不变量
      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(milliseconds: 50));
      await tester.pump(const Duration(milliseconds: 50));
    });

    testWidgets('空新笔记：返回箭头（无条件 _save 路径）不产生垃圾行', (tester) async {
      // 真机反馈 2026-10-01：误点 FAB + 返回箭头 = 每次一条「无标题笔记」
      await pumpEditor(tester);
      expect(find.byIcon(Icons.chevron_left), findsOneWidget);
      await tester.tap(find.byIcon(Icons.chevron_left));
      await tester.pump();
      await tester.pump();
      expect(await db.select(db.notes).get(), isEmpty);
    });

    testWidgets('有标题的新笔记：返回箭头正常落库（守卫不误伤）', (tester) async {
      await pumpEditor(tester);
      await tester.enterText(find.byType(TextField).first, '真实笔记');
      await tester.pump(const Duration(milliseconds: 500)); // 防抖落库
      await tester.tap(find.byIcon(Icons.chevron_left));
      await tester.pump();
      await tester.pump();
      final rows = await db.select(db.notes).get();
      expect(rows, hasLength(1));
      expect(rows.single.title, '真实笔记');
      // 收尾排空（同上：首存后 watch 的关闭回执零时长定时器）
      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(milliseconds: 50));
      await tester.pump(const Duration(milliseconds: 50));
    });

    testWidgets('首存后再改一笔、400ms 内删除：防抖取消，墓碑随推送清理', (tester) async {
      // 更多菜单有 L5 门禁（未落库禁用），竞态只能发生在已首存后的追加编辑上。
      // 删除后 push 走通 → _clearPushed 按设计物理清除本地墓碑行；
      // 若防抖未被取消，dispose 补写会在墓碑清除后重建出 dirty 行（复活）。
      await pumpEditor(tester);
      await tester.enterText(find.byType(TextField).first, '秒删');
      await tester.pump(const Duration(milliseconds: 500)); // 首存落库、菜单解禁
      await tester.enterText(find.byType(TextField).first, '秒删改'); // 第二笔：防抖挂起中
      await tester.pump(const Duration(milliseconds: 50));
      await tester.tap(find.byTooltip('更多操作'));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('删除笔记'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('删除笔记'));
      await tester.pumpAndSettle();
      await tester.tap(find.widgetWithText(FilledButton, '删除'));
      await tester.pump(const Duration(milliseconds: 50)); // 删除执行、防抖被取消、push 清墓碑
      await tester.pump(const Duration(seconds: 1)); // 观察窗口：复活行会在此出现
      expect(await db.select(db.notes).get(), isEmpty);
      // 收尾排空（同上）
      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(milliseconds: 50));
      await tester.pump(const Duration(milliseconds: 50));
    });
  });
}
