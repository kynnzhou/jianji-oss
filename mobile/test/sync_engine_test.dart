import 'dart:async';

import 'package:drift/drift.dart' show Value;
import 'package:drift/native.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/api_client.dart';
import 'package:jianji_mobile/core/models.dart';
import 'package:jianji_mobile/data/app_database.dart';
import 'package:jianji_mobile/sync/sync_engine.dart';

/// 纯 Dart 单测：内存 Drift + FakeApi（覆写网络方法），验证同步引擎的
/// 草稿保护（H1）、冲突早退清脏（M1）、预算分批（R4）、归属清库（H3）、
/// applied 守恒（M7）与非 ApiFailure 兜底（M2）。

typedef SyncCall = ({
  List<NoteDto> notes,
  List<NotebookDto> nbs,
  List<String> delNotes,
  Map<String, int> versions,
  List<String> delNbs,
});

class FakeApi extends JianjiApi {
  FakeApi();

  final List<SyncCall> calls = [];
  List<NoteDto> serverNotes = [];
  List<NotebookDto> serverNbs = [];
  /// 自定义本批 applied（默认诚实计数：全部应用）
  FutureOr<SyncApplied> Function(SyncCall call)? onSync;
  Future<List<NoteDto>> Function()? onPull;
  /// 置非空则 syncNotes 抛该异常（模拟非 ApiFailure 裸异常，审计 M2）
  Object? throwOnSync;

  @override
  Future<SyncApplied> syncNotes({
    List<NoteDto> upsertNotes = const [],
    List<NotebookDto> upsertNotebooks = const [],
    List<String> deleteNoteIds = const [],
    Map<String, int> deleteNoteVersions = const {},
    List<String> deleteNotebookIds = const [],
  }) async {
    if (throwOnSync != null) throw throwOnSync!;
    final call = (
      notes: upsertNotes,
      nbs: upsertNotebooks,
      delNotes: deleteNoteIds,
      versions: deleteNoteVersions,
      delNbs: deleteNotebookIds,
    );
    calls.add(call);
    return onSync?.call(call) ??
        SyncApplied(
          notebooks: upsertNotebooks.length,
          notes: upsertNotes.length,
          stale: 0,
          deletedNotebooks: deleteNotebookIds.length,
          deletedNotes: deleteNoteIds.length,
          rejected: const [],
        );
  }

  @override
  Future<({List<NotebookDto> notebooks, List<NoteDto> notes})> getNotes() async =>
      (notebooks: serverNbs, notes: await onPull?.call() ?? serverNotes);
}

NotesCompanion dirtyNote(
  String id, {
  String notebookId = 'nb1',
  String title = 't',
  String content = 'c',
  String tags = '["x"]',
  int deleted = 0,
  int dirty = 1,
}) =>
    NotesCompanion.insert(
      id: id,
      notebookId: notebookId,
      title: Value(title),
      content: Value(content),
      tags: Value(tags),
      createdAt: 1000,
      updatedAt: 2000,
      deleted: Value(deleted),
      dirty: Value(dirty),
    );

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

  Future<List<Note>> allNotes() => db.select(db.notes).get();
  Future<List<Notebook>> allNbs() => db.select(db.notebooks).get();

  group('H1 冲突「用我的覆盖」', () {
    test('镜像行已被 reconcile 删除时，快照仍完整写回并回推', () async {
      // notes 表刻意无 n1 行（旧实现 update 命中 0 行 → no-op → 草稿销毁）
      await db.into(db.conflictNotes).insert(ConflictNotesCompanion.insert(
            id: 'n1',
            notebookId: 'nb-c',
            title: '本机草稿',
            content: '绝版内容',
            tags: const Value('["a","b"]'),
            localUpdatedAt: 5000,
            serverUpdatedAt: 0,
            savedAt: 6000,
          ));

      await engine.overwriteConflictWithLocal('n1');

      // 1) 镜像行被 upsert 重建：内容来自快照，notebookId 从快照补齐
      final rows = await allNotes();
      expect(rows, hasLength(1));
      expect(rows.single.id, 'n1');
      expect(rows.single.title, '本机草稿');
      expect(rows.single.content, '绝版内容');
      expect(rows.single.notebookId, 'nb-c');
      expect(rows.single.deleted, 0);
      // 2) push 真正回推了该内容（而非 0 脏行静默）
      expect(api.calls, hasLength(1));
      expect(api.calls.single.notes.single.title, '本机草稿');
      expect(api.calls.single.notes.single.tags, ['a', 'b']);
      // 3) 快照已消费删除，服务端确认后脏标记清除
      expect(await db.select(db.conflictNotes).get(), isEmpty);
      expect((await allNotes()).single.dirty, 0);
    });

    test('镜像行仍在时，保留其 createdAt/pinned 不漂移', () async {
      await db.into(db.notes).insert(dirtyNote('n1',
          notebookId: 'nb-old',
          title: '旧版',
          deleted: 1,
          ));
      await db.into(db.conflictNotes).insert(ConflictNotesCompanion.insert(
            id: 'n1',
            notebookId: 'nb-c',
            title: '本机草稿',
            content: 'c2',
            localUpdatedAt: 5000,
            serverUpdatedAt: 0,
            savedAt: 6000,
          ));

      await engine.overwriteConflictWithLocal('n1');

      final row = (await allNotes()).single;
      expect(row.createdAt, 1000); // 沿用镜像行 createdAt，不重置为当前时间
      expect(row.deleted, 0); // 墓碑被复活覆盖
      expect(row.title, '本机草稿');
    });
  });

  group('M1 冲突早退不滞留已应用行', () {
    test('冲突批中的删除笔记/笔记本行在 return 前被清脏', () async {
      await db.into(db.notes).insert(dirtyNote('u1', title: '被冲突的 upsert'));
      await db.into(db.notes).insert(dirtyNote('d1', deleted: 1));
      await db.into(db.notebooks).insert(
          NotebooksCompanion.insert(id: 'dnb', name: '删我', createdAt: 1, dirty: const Value(1), deleted: const Value(1)));
      // 服务端对 upsert 判 stale → hasConflict 早退分支
      api.onSync = (call) => SyncApplied(
          notebooks: call.nbs.length,
          notes: 0,
          stale: call.notes.length,
          deletedNotebooks: call.delNbs.length,
          deletedNotes: call.delNotes.length,
          rejected: const []);

      await engine.push();

      // 旧行为：早退不清 → d1/dnb 永远脏。新行为：墓碑行随批清脏并从镜像移除
      final dirtyNotes = await (db.select(db.notes)..where((t) => t.dirty.equals(1))).get();
      final dirtyNbs = await (db.select(db.notebooks)..where((t) => t.dirty.equals(1))).get();
      expect(dirtyNotes, isEmpty);
      expect(dirtyNbs, isEmpty);
      expect((await allNotes()).map((n) => n.id), isNot(contains('d1')));
      // upsert 行按「绝不静默丢」留了冲突快照
      expect((await db.select(db.conflictNotes).get()).map((c) => c.id), contains('u1'));
      // 本批确实只发了 1 次
      expect(api.calls, hasLength(1));
    });
  });

  group('预算分批（离线积压 > 单批 500 上限）', () {
    test('600 脏笔记拆为 500+100 两批，全部清脏', () async {
      for (var i = 0; i < 600; i++) {
        await db.into(db.notes).insert(dirtyNote('n$i'));
      }

      final sent = await engine.push();
      expect(sent, isTrue);

      expect(api.calls.map((c) => c.notes.length), [500, 100]);
      final remain = await (db.select(db.notes)..where((t) => t.dirty.equals(1))).get();
      expect(remain, isEmpty);
      expect(await allNotes(), hasLength(600));
    });
  });

  group('H3 镜像归属', () {
    test('owner 不符 → 三张镜像表全清并改写 owner', () async {
      await engine.bindAccount('user-A');
      await db.into(db.notes).insert(dirtyNote('a1')); // A 的未回写脏行
      await db.into(db.notebooks).insert(
          NotebooksCompanion.insert(id: 'nb1', name: 'A的本子', createdAt: 1, dirty: const Value(1)));
      await db.into(db.conflictNotes).insert(ConflictNotesCompanion.insert(
            id: 'a1', notebookId: 'nb1', title: 't', content: 'c',
            localUpdatedAt: 1, serverUpdatedAt: 2, savedAt: 3,
          ));

      // B 登录：A 的脏行若保留会以 B 身份回推——必须先全清
      await engine.bindAccount('user-B');

      expect(await allNotes(), isEmpty);
      expect(await allNbs(), isEmpty);
      expect(await db.select(db.conflictNotes).get(), isEmpty);
    });

    test('同账号重登 → 镜像与脏行保留（离线改动续传）', () async {
      await engine.bindAccount('user-A');
      await db.into(db.notes).insert(dirtyNote('a1'));

      await engine.bindAccount('user-A');
      expect(await allNotes(), hasLength(1));
    });

    test('pending_wipe 标记 → 即便同账号也补做全清', () async {
      await engine.bindAccount('user-A');
      await db.into(db.notes).insert(dirtyNote('a1'));
      await engine.markPendingWipe(); // 模拟登出清库失败

      await engine.bindAccount('user-A');
      expect(await allNotes(), isEmpty);
    });
  });

  group('M7 applied 守恒', () {
    test('计数多计（超出批次规模）→ 不清脏 + error 状态', () async {
      await db.into(db.notes).insert(dirtyNote('n1', title: '未落库内容'));
      // 服务端「notes:5」而本批只有 1 条 upsert：响应与批次不符
      api.onSync = (call) => SyncApplied(
          notebooks: 0, notes: 5, stale: 0, deletedNotebooks: 0, deletedNotes: 0, rejected: const []);

      await engine.push();

      expect(engine.current.phase, SyncPhase.error);
      final rows = await allNotes();
      expect(rows.single.dirty, 1); // 未被误清脏，下轮重试
    });

    test('少计（id 属他人被服务端静默跳过）不触发守恒分支', () async {
      await db.into(db.notes).insert(dirtyNote('n1'));
      api.onSync = (call) => SyncApplied(
          notebooks: 0, notes: 0, stale: 0, deletedNotebooks: 0, deletedNotes: 0, rejected: const []);

      await engine.push();

      expect(engine.current.phase, isNot(SyncPhase.error));
      // 少计是合法差额（无法本地区分他人 id）：照常清脏，残余差异由下次
      // pullAndReconcile 拉权威版收敛，不清脏反而会让该行无限重试
      expect((await allNotes()).single.dirty, 0);
    });
  });

  group('M2 非 ApiFailure 异常与坏 tags', () {
    test('syncNotes 抛裸异常 → 状态可见为 error，脏标记保留', () async {
      await db.into(db.notes).insert(dirtyNote('n1'));
      api.throwOnSync = StateError('意外炸了');

      await engine.push(); // 不得再抛出未处理异常

      expect(engine.current.phase, SyncPhase.error);
      expect(engine.current.message, contains('意外炸了'));
      final remain = await (db.select(db.notes)..where((t) => t.dirty.equals(1))).get();
      expect(remain, hasLength(1));
    });

    test('tags 列损坏 → decodeTags 容错为空表，整批照常发送', () async {
      await db.into(db.notes).insert(dirtyNote('n1', tags: '不是JSON{{'));

      await engine.push();

      expect(api.calls, hasLength(1));
      expect(api.calls.single.notes.single.tags, isEmpty);
      expect(engine.current.phase, isNot(SyncPhase.error));
    });
  });
}
