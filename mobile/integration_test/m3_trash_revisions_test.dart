import 'package:drift/drift.dart' show Value;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:jianji_mobile/core/models.dart';
import 'package:jianji_mobile/data/app_database.dart';
import 'package:jianji_mobile/features/auth/auth_controller.dart';
import 'package:jianji_mobile/features/auth/providers.dart';
import 'package:jianji_mobile/main.dart';

const testUser = String.fromEnvironment('TUSER');
const testPass = String.fromEnvironment('TPASS');
const serverUrl = 'http://10.0.2.2:8008';

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('M3 回收站 / 版本历史回滚 / 冲突处置', (tester) async {
    final c = ProviderContainer();
    addTearDown(c.dispose);
    await tester.pumpWidget(UncontrolledProviderScope(container: c, child: const JianjiApp()));
    await tester.pump(const Duration(milliseconds: 300));

    final err = await c
        .read(authControllerProvider.notifier)
        .login(serverUrl: serverUrl, name: testUser, password: testPass);
    expect(err, isNull, reason: '登录失败：$err');

    final engine = c.read(syncEngineProvider);
    final api = c.read(authRepositoryProvider).api;
    final db = c.read(appDatabaseProvider);
    final ts = DateTime.now().millisecondsSinceEpoch;
    await engine.pullAndReconcile();
    final nbId = (await db.select(db.notebooks).get()).first.id;

    // —— 1) 回收站：删除 → 回收站可见 → 恢复 → 镜像回来 ——
    final tn = 'm3trash$ts';
    await engine.upsertNoteLocal(id: tn, notebookId: nbId, title: '回收站测试', content: 'x', tags: const [], createdAt: ts);
    await engine.push();
    await engine.markNoteDeleted(tn);
    await engine.push();
    var trash = await api.getTrash();
    expect(trash.items.any((t) => t.id == tn), isTrue, reason: '删除后应在回收站');
    await engine.restoreFromTrash(tn);
    trash = await api.getTrash();
    expect(trash.items.any((t) => t.id == tn), isFalse, reason: '恢复后应离开回收站');
    final mirrorAlive = await (db.select(db.notes)..where((t) => t.id.equals(tn))).getSingleOrNull();
    expect(mirrorAlive, isNotNull, reason: '恢复后镜像应重新有该笔记');

    // —— 2) 版本历史：两次改动留版 → 回滚到旧版 ——
    final rn = 'm3rev$ts';
    await engine.upsertNoteLocal(id: rn, notebookId: nbId, title: '版本测试', content: 'v1-$ts', tags: const [], createdAt: ts);
    await engine.push();
    await engine.upsertNoteLocal(id: rn, notebookId: nbId, title: '版本测试', content: 'v2-$ts', tags: const [], createdAt: ts);
    await engine.push();
    final revs = await engine.getRevisions(rn);
    expect(revs, isNotEmpty, reason: '改动后应有历史版本');
    final oldRev = revs.firstWhere((r) => r.id == revs.map((e) => e.id).reduce((a, b) => a < b ? a : b));
    final detail = await engine.getRevision(rn, oldRev.id);
    expect(detail.content, contains('v1-$ts'), reason: '最旧版内容应为 v1');
    await engine.restoreRevision(rn, oldRev.id);
    final remote2 = await api.getNotes();
    expect(remote2.notes.firstWhere((n) => n.id == rn).content, contains('v1-$ts'),
        reason: '回滚后服务端内容应为 v1');

    // —— 3) 冲突处置：制造陈旧 → 冲突副本 → 用我的覆盖 ——
    final cn = 'm3conf$ts';
    final tOld = ts - 100000, tNew = ts - 50000;
    await api.syncNotes(upsertNotes: [
      NoteDto(id: cn, notebookId: nbId, title: '服务端版', content: 'server-$ts', tags: const [], createdAt: tOld, updatedAt: tNew),
    ]);
    await db.into(db.notes).insert(NotesCompanion.insert(
          id: cn, notebookId: nbId, title: const Value('本机版'), content: Value('local-$ts'),
          tags: const Value('[]'), createdAt: tOld, updatedAt: tOld, dirty: const Value(1),
        ));
    await engine.push();
    var conflict = await (db.select(db.conflictNotes)..where((t) => t.id.equals(cn))).getSingleOrNull();
    expect(conflict, isNotNull, reason: '陈旧写应生成冲突副本');
    await engine.overwriteConflictWithLocal(cn);
    conflict = await (db.select(db.conflictNotes)..where((t) => t.id.equals(cn))).getSingleOrNull();
    expect(conflict, isNull, reason: '覆盖后冲突副本应清除');
    final remote3 = await api.getNotes();
    expect(remote3.notes.firstWhere((n) => n.id == cn).content, 'local-$ts',
        reason: '用我的覆盖后服务端应为本机内容');

    // —— 清理本次测试数据 ——
    final versions = {for (final n in remote3.notes) if ([tn, rn, cn].contains(n.id)) n.id: n.updatedAt};
    await api.syncNotes(deleteNoteIds: versions.keys.toList(), deleteNoteVersions: versions);
    final t2 = await api.getTrash();
    for (final id in [tn, rn, cn]) {
      if (t2.items.any((e) => e.id == id)) await api.purgeTrash(id);
    }
  });
}
