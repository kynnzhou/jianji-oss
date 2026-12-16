import 'dart:async';

import 'package:drift/drift.dart' show Value;
import 'package:drift/native.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/api_client.dart';
import 'package:jianji_mobile/core/models.dart';
import 'package:jianji_mobile/data/app_database.dart';
import 'package:jianji_mobile/features/auth/providers.dart';
import 'package:jianji_mobile/features/notes/editor_draft.dart';
import 'package:jianji_mobile/features/notes/editor_screen.dart';
import 'package:jianji_mobile/features/notes/wide_detail.dart';
import 'package:jianji_mobile/sync/sync_engine.dart';
import 'package:material_ui/material_ui.dart';

import 'sync_engine_test.dart' show FakeApi, dirtyNote;

void main() {
  late AppDatabase db;
  late FakeApi api;
  late SyncEngine engine;

  setUp(() {
    db = AppDatabase(NativeDatabase.memory());
    api = FakeApi();
    engine = SyncEngine(api, db);
  });
  tearDown(() async {
    engine.dispose();
    await db.close();
  });

  Future<void> show(WidgetTester tester, Widget home) async {
    await tester.pumpWidget(ProviderScope(overrides: [
      appDatabaseProvider.overrideWithValue(db),
      syncEngineProvider.overrideWithValue(engine),
    ], child: MaterialApp(home: home)));
    await tester.pump(const Duration(milliseconds: 50));
  }

  Future<void> close(WidgetTester tester) async {
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(milliseconds: 50));
    await tester.pump(const Duration(milliseconds: 50));
  }

  testWidgets('F05 搜索命中缺原文，加载中及失败均无编辑入口，重试成功后可编辑', (tester) async {
    final response = Completer<List<NoteDto>>();
    api.onPull = () => response.future;
    await show(tester, const EditorScreen(noteId: 'hit'));
    expect(find.byType(TextField), findsNothing);
    expect(find.byType(CircularProgressIndicator), findsOneWidget);
    response.completeError(ApiFailure('离线'));
    await tester.pumpAndSettle();
    expect(find.byType(TextField), findsNothing);
    expect(find.byTooltip('更多操作'), findsNothing);
    expect(find.text('未能加载笔记原文'), findsOneWidget);
    api.onPull = null;
    api.serverNotes = [NoteDto(id: 'hit', notebookId: 'other', title: '完整标题', content: '原文',
        tags: const [], createdAt: 5, updatedAt: 6)];
    await tester.tap(find.text('重新获取'));
    await tester.pumpAndSettle();
    expect(find.text('完整标题'), findsOneWidget);
    expect(find.text('原文'), findsOneWidget);
    await close(tester);
    expect(api.calls, isEmpty);
  });

  test('F05 缺失或已删除的旧笔记，直接调用草稿写入及销毁也不能用原 ID 新建', () async {
    await db.into(db.notes).insert(dirtyNote('gone', deleted: 1));
    for (final id in ['missing', 'gone']) {
      final draft = EditorDraft(engine: engine, db: db, nbAtOpen: 'wrong', existingNoteId: id);
      await draft.loadExisting();
      expect(draft.phase, DraftPhase.failed);
      draft.title.text = '误写';
      draft.addTag('误加');
      draft.scheduleSave();
      await draft.save();
      draft.dispose();
    }
    expect(api.calls, isEmpty);
    final only = await db.select(db.notes).getSingle();
    expect(only.deleted, 1);
    expect(only.title, 't');
  });

  testWidgets('F06 窄屏旧笔记无改动返回不提交，仍在非首本', (tester) async {
    await db.into(db.notebooks).insert(NotebooksCompanion.insert(id: 'first', name: '首本', createdAt: 1));
    await db.into(db.notes).insert(dirtyNote('n', dirty: 0, notebookId: 'other'));
    await show(tester, const EditorScreen(noteId: 'n'));
    await tester.tap(find.byTooltip('返回'));
    await tester.pumpAndSettle();
    await close(tester);
    expect(api.calls, isEmpty);
    expect((await db.select(db.notes).getSingle()).notebookId, 'other');
  });

  testWidgets('F06 宽屏跨笔记切换保留各自归属，旧新建回调不抢回焦点', (tester) async {
    for (final id in ['a', 'b']) {
      await db.into(db.notes).insert(dirtyNote(id, title: id, notebookId: 'book-$id', dirty: 0));
    }
    await show(tester, const WideDetail());
    final container = ProviderScope.containerOf(tester.element(find.byType(WideDetail)));
    final selection = container.read(selectedNoteProvider.notifier);
    selection.create();
    final fresh = container.read(selectedNoteProvider)!;
    selection.select('a');
    selection.created(fresh, 'late');
    await tester.pumpAndSettle();
    expect(find.text('a'), findsOneWidget);
    await tester.enterText(find.byType(TextField).first, '修改 a');
    selection.select('b');
    await tester.pumpAndSettle();
    expect(find.text('b'), findsOneWidget);
    await tester.enterText(find.byType(TextField).first, '修改 b');
    await tester.pump(const Duration(milliseconds: 500));
    await close(tester);
    final rows = {for (final n in await db.select(db.notes).get()) n.id: (n.title, n.notebookId)};
    expect(rows, {'a': ('修改 a', 'book-a'), 'b': ('修改 b', 'book-b')});
  });

  test('F06 编辑中主动移动后，草稿不能改回打开时的笔记本', () async {
    await db.into(db.notes).insert(dirtyNote('n', dirty: 0, notebookId: 'original'));
    final draft = EditorDraft(engine: engine, db: db, nbAtOpen: 'wrong', existingNoteId: 'n');
    await draft.loadExisting();
    await db.update(db.notes).write(const NotesCompanion(notebookId: Value('moved')));
    draft.title.text = '新标题';
    draft.scheduleSave();
    final done = engine.status.firstWhere((s) => s.phase == SyncPhase.idle);
    await draft.save();
    await done;
    expect(api.calls.single.notes.single.notebookId, 'moved');
    draft.dispose();
  });
}
