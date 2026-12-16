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

  testWidgets('M1 离线写→联网回写→服务器对账 + 陈旧冲突', (tester) async {
    final c = ProviderContainer();
    addTearDown(c.dispose);
    await tester.pumpWidget(UncontrolledProviderScope(container: c, child: const JianjiApp()));
    await tester.pump(const Duration(milliseconds: 300));

    // 登录（直接走控制器，无需驱动 UI）
    final err = await c
        .read(authControllerProvider.notifier)
        .login(serverUrl: serverUrl, name: testUser, password: testPass);
    expect(err, isNull, reason: '登录失败：$err');

    final engine = c.read(syncEngineProvider);
    final api = c.read(authRepositoryProvider).api;
    final db = c.read(appDatabaseProvider);

    await engine.pullAndReconcile();
    final notebooks = await db.select(db.notebooks).get();
    expect(notebooks, isNotEmpty, reason: '对账后应有笔记本');
    final nbId = notebooks.first.id;

    // —— 测试 A：离线新建笔记 → push → 服务器确实收到 ——
    final ts = DateTime.now().millisecondsSinceEpoch;
    final noteA = 'm1a$ts';
    await engine.upsertNoteLocal(
      id: noteA, notebookId: nbId, title: 'M1验证笔记', content: 'hello-m1-$ts',
      tags: const ['m1'], createdAt: ts,
    );
    final pushed = await engine.push();
    expect(pushed, isTrue, reason: 'push 应已发送');
    final remote = await api.getNotes();
    final onServer = remote.notes.where((n) => n.id == noteA).firstOrNull;
    expect(onServer, isNotNull, reason: '服务器应已落库该笔记');
    expect(onServer!.content, 'hello-m1-$ts', reason: '服务器内容应与本地一致');

    // —— 测试 B：制造陈旧冲突 ——
    // 1) 先用独立写入把服务端该笔记更新到较新版本（模拟网页端编辑）
    final noteB = 'm1b$ts';
    final tOld = ts - 100000;
    final tNew = ts - 50000;
    await api.syncNotes(upsertNotes: [
      NoteDto(id: noteB, notebookId: nbId, title: '服务端新版', content: 'server-new',
          tags: const [], createdAt: tOld, updatedAt: tNew),
    ]);
    // 2) 本地写入一份更旧时间戳的脏行（模拟离线期间的本机改动）
    await db.into(db.notes).insert(NotesCompanion.insert(
          id: noteB, notebookId: nbId, title: const Value('本机旧版'), content: const Value('local-old'),
          tags: const Value('[]'), createdAt: tOld, updatedAt: tOld, dirty: const Value(1),
        ));
    // 3) push → 服务端按 updated_at 守卫判陈旧 → 引擎存冲突副本 + 拉服务端版覆盖镜像
    await engine.push();

    final conflict = await (db.select(db.conflictNotes)..where((t) => t.id.equals(noteB))).getSingleOrNull();
    expect(conflict, isNotNull, reason: '陈旧写应触发冲突副本（绝不静默丢）');
    expect(conflict!.content, 'local-old', reason: '冲突副本应保留本机内容');

    final mirrorB = await (db.select(db.notes)..where((t) => t.id.equals(noteB))).getSingle();
    expect(mirrorB.content, 'server-new', reason: '镜像应被对账为服务端权威版');
    expect(mirrorB.dirty, 0, reason: '冲突处理后应清脏，停止重试风暴');
  });
}
