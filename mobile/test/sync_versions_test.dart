import 'dart:async';

import 'package:drift/drift.dart' show Value;
import 'package:drift/native.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/api_client.dart';
import 'package:jianji_mobile/core/models.dart';
import 'package:jianji_mobile/data/app_database.dart';
import 'package:jianji_mobile/sync/sync_engine.dart';

import 'sync_engine_test.dart' show FakeApi, dirtyNote;

NoteDto _server(String id, int version) => NoteDto(
  id: id, notebookId: 'nb2', title: '其他设备的版本', content: '原文',
  tags: const [], createdAt: 1000, updatedAt: version,
);

SyncApplied _ack({Map<String, int> versions = const {}, List<String> stale = const []}) =>
    SyncApplied(notebooks: 0, notes: versions.length, stale: stale.length,
        deletedNotebooks: 0, deletedNotes: 0, rejected: const [],
        noteVersions: versions, staleDeleteNoteIds: stale);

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

  Future<Note> row() => db.select(db.notes).getSingle();
  Future<SyncStatus> until(SyncPhase phase) => engine.status.firstWhere((s) => s.phase == phase);

  test('F02 已确认服务端版本用于删除，回包丢失后仍重放原版本，恢复后主动删除才换版本', () async {
    await db.into(db.notes).insert(dirtyNote('n'));
    api.onSync = (_) => _ack(versions: {'n': 2500});
    await engine.push();
    expect((await row()).updatedAt, 2500);
    api.onSync = (_) => throw ApiFailure('响应丢失');
    final offline = until(SyncPhase.offline);
    await engine.markNoteDeleted('n');
    await offline;
    expect((await row()).deleteVersion, 2500);
    expect(api.calls.last.versions, {'n': 2500});

    engine.dispose();
    engine = SyncEngine(api, db);
    api.serverNotes = [_server('n', 3000)];
    api.onSync = (_) => _ack(stale: ['n']);
    await engine.push();
    expect(api.calls.last.versions, {'n': 2500});
    expect((await row()).deleted, 0);
    expect((await row()).updatedAt, 3000);
    expect((await row()).deleteVersion, isNull);
    expect(await engine.watchConflicts(), isEmpty);
    api.onSync = null;
    final idle = until(SyncPhase.idle);
    await engine.markNoteDeleted('n');
    await idle;
    expect(api.calls.last.versions, {'n': 3000});
    expect(await db.select(db.notes).get(), isEmpty);
  });

  test('F02 过期删除对账失败时保留原墓碑，成功后按服务器缺失清除', () async {
    await db.into(db.notes).insert(dirtyNote('n', dirty: 0));
    api.onSync = (_) => _ack(stale: ['n']);
    api.onPull = () async => throw ApiFailure('断网');
    final offline = until(SyncPhase.offline);
    await engine.markNoteDeleted('n');
    await offline;
    expect((await row()).deleteVersion, 2000);
    expect((await row()).dirty, 1);
    api.onPull = null;
    await engine.push();
    expect(await db.select(db.notes).get(), isEmpty);
  });

  test('F02 旧删除对账等待期间新墓碑不能被清除，同批正常保存不产生冲突', () async {
    await db.into(db.notes).insert(dirtyNote('n', deleted: 1).copyWith(deleteVersion: const Value(123)));
    await db.into(db.notes).insert(dirtyNote('ok'));
    api.onSync = (_) => _ack(versions: {'ok': 2500}, stale: ['n']);
    final started = Completer<void>();
    final response = Completer<List<NoteDto>>();
    api.onPull = () {
      started.complete();
      return response.future;
    };
    final pushing = engine.push();
    await started.future;
    await (db.update(db.notes)..where((t) => t.id.equals('n'))).write(
        const NotesCompanion(updatedAt: Value(4000), deleteVersion: Value(3000)));
    response.complete([_server('n', 3000), _server('ok', 2500)]);
    await pushing;
    final current = await (db.select(db.notes)..where((t) => t.id.equals('n'))).getSingle();
    expect(current.dirty, 1);
    expect(current.deleted, 1);
    expect(current.deleteVersion, 3000);
    expect(await engine.watchConflicts(), isEmpty);
  });

  test('F02 批量删除保留各自的删除前版本', () async {
    await db.into(db.notebooks).insert(NotebooksCompanion.insert(id: 'nb1', name: '本', createdAt: 1));
    await db.into(db.notes).insert(dirtyNote('a', dirty: 0));
    await db.into(db.notes).insert(dirtyNote('b', dirty: 0).copyWith(updatedAt: const Value(3000)));
    final idle = until(SyncPhase.idle);
    await engine.deleteNotebookLocal('nb1');
    await idle;
    expect(api.calls.single.versions, {'a': 2000, 'b': 3000});
  });

  test('F02 在途保存校准版本只更新依赖该版的删除，不清除墓碑', () async {
    await db.into(db.notes).insert(dirtyNote('n'));
    final started = Completer<void>();
    final response = Completer<SyncApplied>();
    api.onSync = (batch) {
      if (batch.delNotes.isNotEmpty) return _ack();
      started.complete();
      return response.future;
    };
    final pushing = engine.push();
    await started.future;
    await engine.markNoteDeleted('n');
    final idle = until(SyncPhase.idle);
    response.complete(_ack(versions: {'n': 2200}));
    await pushing;
    await idle;
    expect(api.calls.last.versions, {'n': 2200});
  });

  test('F07 旧快照晚于推送回执，不回退更新、不丢新行、不复活删除', () async {
    final response = Completer<List<NoteDto>>();
    api.onPull = () => response.future;
    final pulling = engine.pullAndReconcile();
    await db.into(db.notes).insert(dirtyNote('edit', content: '本地改动'));
    await db.into(db.notes).insert(dirtyNote('new'));
    await db.into(db.notes).insert(dirtyNote('gone', deleted: 1));
    api.onSync = (_) => _ack(versions: {'edit': 2500, 'new': 2501});
    await engine.push();
    response.complete([_server('edit', 1000), _server('gone', 1000)]);
    await pulling;
    final notes = {for (final n in await db.select(db.notes).get()) n.id: n};
    expect(notes.keys, unorderedEquals(['edit', 'new']));
    expect(notes['edit']!.content, '本地改动');
    expect(notes['edit']!.updatedAt, 2500);
    expect(notes['new']!.dirty, 0);
  });

  test('F07 更早的拉取晚到不覆盖新一轮快照', () async {
    final response = Completer<List<NoteDto>>();
    api.onPull = () => response.future;
    final earlier = engine.pullAndReconcile();
    api.onPull = () async => [_server('n', 4000)];
    await engine.pullAndReconcile();
    response.complete([]);
    await earlier;
    expect((await row()).updatedAt, 4000);
  });

  test('F07 同毫秒的二次编辑不被第一次回执改版本或清脏', () async {
    await db.into(db.notes).insert(dirtyNote('n'));
    api.onSync = (_) async {
      await db.update(db.notes).write(const NotesCompanion(content: Value('新内容')));
      return _ack(versions: {'n': 3000});
    };
    await engine.push();
    expect((await row()).dirty, 1);
    expect((await row()).updatedAt, 2000);
    expect((await row()).content, '新内容');
  });
}
