import 'package:material_ui/material_ui.dart' show ThemeMode;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:jianji_mobile/features/auth/auth_controller.dart';
import 'package:jianji_mobile/features/auth/providers.dart';
import 'package:jianji_mobile/main.dart';
import 'package:shared_preferences/shared_preferences.dart';

const testUser = String.fromEnvironment('TUSER');
const testPass = String.fromEnvironment('TPASS');
const serverUrl = 'http://10.0.2.2:8008';

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('M2 笔记本CRUD / 搜索 / 标签 / 置顶 / 深色持久化', (tester) async {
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

    // —— 1) 笔记本：新建 → 服务端可见 ——
    final nbId = 'm2nb$ts';
    await engine.upsertNotebookLocal(id: nbId, name: 'M2测试本$ts');
    await engine.push();
    var remote = await api.getNotes();
    expect(remote.notebooks.any((n) => n.id == nbId), isTrue, reason: '新建笔记本应同步到服务端');

    // 重命名
    await engine.renameNotebookLocal(nbId, 'M2改名$ts');
    await engine.push();
    remote = await api.getNotes();
    expect(remote.notebooks.firstWhere((n) => n.id == nbId).name, 'M2改名$ts', reason: '重命名应同步');

    // 在该本下建一篇笔记，随后删本 → 笔记应进回收站（服务端不再返回）
    final noteId = 'm2note$ts';
    await engine.upsertNoteLocal(
        id: noteId, notebookId: nbId, title: '待随本删除', content: 'zzdel$ts body',
        tags: const [], createdAt: ts);
    await engine.push();

    // —— 2) 搜索：唯一串命中 ——
    final hits = await engine.search('zzdel$ts');
    expect(hits.any((h) => h.id == noteId), isTrue, reason: '全文搜索应命中唯一串笔记');

    // —— 3) 标签筛选：行内 #标签 + 精确匹配 ——
    final tagNote = 'm2tag$ts';
    await engine.upsertNoteLocal(
        id: tagNote, notebookId: nbId, title: '带标签', content: '正文 #m2tag$ts 标记',
        tags: const [], createdAt: ts);
    await engine.push();
    final tagged = await engine.watchNotes(null, tag: 'm2tag$ts').first;
    expect(tagged.any((n) => n.id == tagNote), isTrue, reason: '行内 #标签 应被标签筛选命中');

    // —— 4) 置顶：切换后服务端反映 ——
    await engine.togglePin(noteId, true);
    remote = await api.getNotes();
    expect(remote.notes.firstWhere((n) => n.id == noteId).pinned, isTrue, reason: '置顶应写入服务端');
    final mirror = await (db.select(db.notes)..where((t) => t.id.equals(noteId))).getSingle();
    expect(mirror.pinned, 1, reason: '本地镜像 pinned 应同步更新');

    // —— 5) 删除笔记本 → 其下笔记移出存活视图 ——
    await engine.deleteNotebookLocal(nbId);
    await engine.push();
    remote = await api.getNotes();
    expect(remote.notebooks.any((n) => n.id == nbId), isFalse, reason: '笔记本应已从服务端删除');
    expect(remote.notes.any((n) => n.id == noteId || n.id == tagNote), isFalse,
        reason: '笔记本下笔记应移入回收站（不再出现在存活列表）');

    // —— 6) 深色三态持久化 ——
    await c.read(themeModeProvider.notifier).set(ThemeMode.dark);
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getString('jianji.themeMode'), 'dark', reason: '主题偏好应持久化');
    expect(c.read(themeModeProvider), ThemeMode.dark);

    // 清理本次造的笔记残留（笔记本已连带删除，tagNote/noteId 已随本删除）——
    final leftover = {for (final n in remote.notes) if (n.id == noteId || n.id == tagNote) n.id: n.updatedAt};
    if (leftover.isNotEmpty) {
      await api.syncNotes(deleteNoteIds: leftover.keys.toList(), deleteNoteVersions: leftover);
    }
  });
}
