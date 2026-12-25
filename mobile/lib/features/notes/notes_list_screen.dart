import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/tags.dart';
import '../../core/theme.dart';
import '../../data/app_database.dart';
import '../../sync/sync_engine.dart';
import '../auth/providers.dart';
import '../search/search_screen.dart';
import 'drawer.dart';
import 'editor_screen.dart';
import 'notes_selection.dart';
import 'sync_status_views.dart';
import 'wide_detail.dart';

part 'notes_list_widgets.dart';

// Round36 C 第一批：列表「置顶」筛选——与标签筛选互斥的单选 chip 语义。
class PinnedOnly extends Notifier<bool> {
  @override
  bool build() => false;
  void set(bool v) => state = v;
}

final pinnedOnlyProvider = NotifierProvider<PinnedOnly, bool>(PinnedOnly.new);

class NotesListScreen extends ConsumerStatefulWidget {
  const NotesListScreen({super.key});

  @override
  ConsumerState<NotesListScreen> createState() => _NotesListScreenState();
}

class _NotesListScreenState extends ConsumerState<NotesListScreen> {
  bool _bannerDismissed = false; // 离线横幅会话级关闭（Round30 A2）

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      final engine = ref.read(syncEngineProvider);
      await engine.pullAndReconcile();
      // 冷启动必须回推离线积压的脏行（审计 H2）：只拉不推会让上次会话的改动
      // 无限滞留。无脏行时 push 内部查询后直接返回，不产生网络请求。
      await engine.push();
    });
  }

  void _openEditorWide(String? noteId) {
    final selection = ref.read(selectedNoteProvider.notifier);
    noteId == null ? selection.create() : selection.select(noteId);
  }

  void _openEditorNarrow(String? noteId) {
    Navigator.of(context).push(MaterialPageRoute(builder: (_) => EditorScreen(noteId: noteId)));
  }

  @override
  Widget build(BuildContext context) {
    final nbId = ref.watch(currentNotebookProvider);
    final tag = ref.watch(activeTagProvider);
    final width = MediaQuery.sizeOf(context).width;
    final wide = width >= 600;
    final threePane = width >= 840;

    // Round30 A2：选择模式（非空 = 激活）
    final selecting = ref.watch(noteSelectionProvider).isNotEmpty;
    // Round30 A2：离线横幅（离线且有待同步；× 会话级关闭）
    final status = ref.watch(syncStatusProvider).value ?? const SyncStatus(SyncPhase.idle);
    final showBanner = !_bannerDismissed && status.phase == SyncPhase.offline && status.pending > 0;

    final list = _NotesListPane(
      notebookId: nbId,
      tag: tag,
      wide: wide,
      onOpen: wide ? _openEditorWide : _openEditorNarrow,
    );

    return Scaffold(
      appBar: selecting
          ? _SelectionAppBar(
              onExit: () => ref.read(noteSelectionProvider.notifier).clear(),
            )
          : AppBar(
              leading: width >= 840
                  ? null
                  : Builder(builder: (c) => IconButton(tooltip: '笔记本与设置', icon: const Icon(Icons.menu), onPressed: () => Scaffold.of(c).openDrawer())),
              title: _HeaderTitle(notebookId: nbId, tag: tag),
              actions: [
                // Round36 C：搜索升为列表页显式搜索框（原 AppBar 图标入口退役）
                const SyncIndicator(),
                IconButton(tooltip: '刷新', icon: const Icon(Icons.sync),
                    onPressed: () => ref.read(syncEngineProvider).pullAndReconcile()),
              ],
            ),
      drawer: width >= 840 ? null : const JianjiDrawer(),
      body: Column(children: [
        if (showBanner)
          OfflineBanner(onDismiss: () => setState(() => _bannerDismissed = true)),
        Expanded(
          child: threePane
              ? Row(
                  children: [
                    SizedBox(width: 240, child: SafeArea(child: const DrawerBody(persistent: true))),
                    const VerticalDivider(width: 1),
                    SizedBox(width: 340, child: list),
                    const VerticalDivider(width: 1),
                    Expanded(child: const WideDetail()),
                  ],
                )
              : wide
                  ? Row(
                      children: [
                        SizedBox(width: 360, child: list),
                        const VerticalDivider(width: 1),
                        Expanded(child: const WideDetail()),
                      ],
                    )
                  : list,
        ),
      ]),
      floatingActionButton: selecting ? null : FloatingActionButton(
        tooltip: '新建笔记',
        onPressed: () => wide ? _openEditorWide(null) : _openEditorNarrow(null),
        child: const Icon(Icons.add),
      ),
      // Round30 A2：选择模式的批量操作条（窄屏时位于 HomeShell 底部导航之上）
      bottomNavigationBar: selecting ? const NoteBatchBar() : null,
    );
  }
}

/// 选择模式 AppBar：蓝底「已选 N」+ 全选 + 退出。
class _SelectionAppBar extends ConsumerWidget implements PreferredSizeWidget {
  const _SelectionAppBar({required this.onExit});

  final VoidCallback onExit;

  @override
  Size get preferredSize => const Size.fromHeight(kToolbarHeight);

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final scheme = Theme.of(context).colorScheme;
    final count = ref.watch(noteSelectionProvider).length;
    return AppBar(
      backgroundColor: scheme.primary,
      foregroundColor: scheme.onPrimary,
      leading: IconButton(icon: const Icon(Icons.close), tooltip: '退出选择', onPressed: onExit),
      title: Text('已选 $count', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w600, color: scheme.onPrimary)),
      actions: [
        TextButton(
          onPressed: () {
            final notes = ref.read(notesStreamProvider((nb: ref.read(currentNotebookProvider), tag: ref.read(activeTagProvider)))).value;
            if (notes != null) ref.read(noteSelectionProvider.notifier).selectAll(notes.map((n) => n.id).toList());
          },
          child: Text('全选', style: TextStyle(color: scheme.onPrimary)),
        ),
      ],
    );
  }
}

// 搜索屏见 features/search/search_screen.dart。

class _HeaderTitle extends ConsumerWidget {
  const _HeaderTitle({required this.notebookId, required this.tag});

  final String? notebookId;
  final String? tag;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final notebooks = ref.watch(notebooksStreamProvider).value ?? const <Notebook>[];
    final nb = notebooks.where((n) => n.id == notebookId).firstOrNull;
    final base = nb?.name ?? '全部笔记';
    return Text(tag != null ? '$base · #$tag' : base,
        style: JianjiType.heading.copyWith(color: Theme.of(context).colorScheme.onSurface));
  }
}

class _NotesListPane extends ConsumerWidget {
  const _NotesListPane({required this.notebookId, required this.tag, required this.wide, required this.onOpen});

  final String? notebookId;
  final String? tag;
  final bool wide;
  final void Function(String?) onOpen;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final notes = ref.watch(notesStreamProvider((nb: notebookId, tag: tag)));
    final selected = ref.watch(selectedNoteProvider);
    final pinnedOnly = ref.watch(pinnedOnlyProvider);
    return Column(
      children: [
        // Round36 C 第一批：显式搜索框（点按进独立搜索页，保留现有搜索能力）
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
          child: _SearchField(
            onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const SearchScreen())),
          ),
        ),
        // Round36 C 第一批：筛选 chip 行（全部/置顶/#标签；标签沿用 activeTag 管线）
        const _FilterChips(),
        // Round30 A2：冲突置顶警示卡（0 条时内部自隐藏）
        const ConflictAlertCard(),
        Expanded(
          child: notes.when(
            loading: () => const Center(child: CircularProgressIndicator()),
            error: (e, _) => Center(child: Text('加载失败：$e')),
            data: (list) {
              final filtered = pinnedOnly ? list.where((n) => n.pinned == 1).toList() : list;
              return RefreshIndicator(
                onRefresh: () => ref.read(syncEngineProvider).pullAndReconcile(),
                child: filtered.isEmpty
                    ? ListView(
                        children: [
                          const SizedBox(height: 200),
                          Center(
                            child: Text(
                              pinnedOnly ? '没有置顶的笔记' : '还没有笔记',
                              style: TextStyle(color: Theme.of(context).colorScheme.onSurfaceVariant),
                            ),
                          ),
                        ],
                      )
                    : ListView.builder(
                        padding: EdgeInsets.only(bottom: wide ? 12 : 96),
                        itemCount: filtered.length,
                        itemBuilder: (ctx, i) => _NoteTile(
                          note: filtered[i],
                          selected: wide && selected?.id == filtered[i].id,
                          onTap: () => onOpen(filtered[i].id),
                        ),
                      ),
              );
            },
          ),
        ),
      ],
    );
  }
}
