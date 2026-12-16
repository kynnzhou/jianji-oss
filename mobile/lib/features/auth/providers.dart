import 'package:material_ui/material_ui.dart' show ThemeMode;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../core/api_client.dart';
import '../../core/tags.dart';
import '../../data/app_database.dart';
import '../../sync/sync_engine.dart';
import '../auth/auth_controller.dart';

final appDatabaseProvider = Provider<AppDatabase>((ref) {
  final db = AppDatabase();
  ref.onDispose(db.close);
  return db;
});

/// 复用 authRepository 的 JianjiApi 实例（Round29 A1 收口：捕获/转写等新域统一取用）。
final apiClientProvider = Provider<JianjiApi>((ref) => ref.watch(authRepositoryProvider).api);

/// 复用 authRepository 的 JianjiApi 实例（token 已随登录注入）。
final syncEngineProvider = Provider<SyncEngine>((ref) {
  final engine = SyncEngine(
    ref.watch(authRepositoryProvider).api,
    ref.watch(appDatabaseProvider),
  );
  // 运行中 401（会话过期）：清凭据回登录页，不残留「已登录」假象（审计 R4）。
  // 本地镜像保留——同一用户重新登录后 pullAndReconcile 会对账。
  engine.onUnauthenticated = () =>
      ref.read(authControllerProvider.notifier).forceSignOut();
  ref.onDispose(engine.dispose);
  return engine;
});

/// family 参数：笔记本 id + 标签筛选。
final notesStreamProvider =
    StreamProvider.family<List<Note>, ({String? nb, String? tag})>((ref, sel) =>
        ref.watch(syncEngineProvider).watchNotes(sel.nb, tag: sel.tag));

final notebooksStreamProvider =
    StreamProvider<List<Notebook>>((ref) => ref.watch(syncEngineProvider).watchNotebooks());

final syncStatusProvider =
    StreamProvider<SyncStatus>((ref) => ref.watch(syncEngineProvider).status);

final conflictCountProvider =
    StreamProvider<int>((ref) => ref.watch(syncEngineProvider).watchConflictCount());

/// 当前选中笔记本（null=全部笔记）。
class CurrentNotebook extends Notifier<String?> {
  @override
  String? build() => null;
  void select(String? id) => state = id;
}

final currentNotebookProvider =
    NotifierProvider<CurrentNotebook, String?>(CurrentNotebook.new);

/// 当前标签筛选（null=未筛选）。
class ActiveTag extends Notifier<String?> {
  @override
  String? build() => null;
  void select(String? tag) => state = tag;
}

final activeTagProvider = NotifierProvider<ActiveTag, String?>(ActiveTag.new);

/// 宽屏未选中=null，新建=id 为空。首存后绑定真实 id，保持编辑器和光标不变。
typedef EditorTarget = ({Object key, String? id});

class SelectedNote extends Notifier<EditorTarget?> {
  @override
  EditorTarget? build() => null;
  void create() => state = (key: Object(), id: null);
  void select(String id) => state = (key: id, id: id);
  void close() => state = null;
  void created(EditorTarget target, String id) {
    if (state == target) state = (key: target.key, id: id);
  }
}

final selectedNoteProvider = NotifierProvider<SelectedNote, EditorTarget?>(SelectedNote.new);

/// 底部 Tab / 宽屏侧边栏当前页（0=笔记 1=AI 2=设置，Round36 C）：
/// 编辑页「问这篇」等跨页跳转的载体。
class HomeTab extends Notifier<int> {
  @override
  int build() => 0;
  void select(int i) => state = i;
}

final homeTabProvider = NotifierProvider<HomeTab, int>(HomeTab.new);

/// AI 问答页的预填问题（「问这篇」跳转时播种，消费即清）。
class AiSeed extends Notifier<String?> {
  @override
  String? build() => null;
  void plant(String q) => state = q;
  void consume() => state = null;
}

final aiSeedProvider = NotifierProvider<AiSeed, String?>(AiSeed.new);

/// 全部标签 → 出现次数（含正文行内 #标签），按次数降序、名称升序。
final tagsCountProvider = StreamProvider<Map<String, int>>((ref) {
  final db = ref.watch(appDatabaseProvider);
  return db.select(db.notes).watch().map((rows) {
    final map = <String, int>{};
    for (final n in rows) {
      if (n.deleted == 1) continue;
      for (final t in noteTagsOf(n)) {
        map[t] = (map[t] ?? 0) + 1;
      }
    }
    final entries = map.entries.toList()
      ..sort((a, b) => b.value != a.value ? b.value.compareTo(a.value) : a.key.compareTo(b.key));
    return {for (final e in entries) e.key: e.value};
  });
});

/// 主题三态：跟随系统 / 浅色 / 深色，持久化到 shared_preferences。
class ThemeModeController extends Notifier<ThemeMode> {
  static const _key = 'jianji.themeMode';

  @override
  ThemeMode build() {
    Future.microtask(() async {
      final prefs = await SharedPreferences.getInstance();
      final v = prefs.getString(_key);
      if (v == null) return;
      final m = ThemeMode.values.cast<ThemeMode?>().firstWhere((e) => e!.name == v, orElse: () => null);
      if (m != null) state = m;
    });
    return ThemeMode.system;
  }

  Future<void> set(ThemeMode mode) async {
    state = mode;
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_key, mode.name);
  }
}

final themeModeProvider =
    NotifierProvider<ThemeModeController, ThemeMode>(ThemeModeController.new);
