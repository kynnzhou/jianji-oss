/// Round30 A2：笔记多选状态与批量操作（设计稿 round30-android-a2.html C 节）。
/// 长按进选择模式 → 底部批量条：置顶 / 标签 / 移动 / 删除。
/// 全部动作走既有 sync_engine 增量链（本地库 + dirty + 自动推送），离线进队列。
library;

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../auth/providers.dart';
import '../../core/api_client.dart';
import '../../core/theme.dart';

/// 当前勾选的笔记 id 集合；非空即处于选择模式。
class NoteSelection extends Notifier<Set<String>> {
  @override
  Set<String> build() => {};

  bool get active => state.isNotEmpty;

  void enterWith(String id) => state = {id};

  void toggle(String id) {
    final s = {...state};
    if (!s.remove(id)) s.add(id);
    state = s;
  }

  void selectAll(List<String> ids) => state = {...ids};

  void clear() => state = {};
}

final noteSelectionProvider = NotifierProvider<NoteSelection, Set<String>>(NoteSelection.new);

/// 批量操作条：选择模式下挂在列表页 Scaffold bottomNavigationBar（窄屏时
/// 位于 HomeShell 底部导航之上）。
class NoteBatchBar extends ConsumerWidget {
  const NoteBatchBar({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final scheme = Theme.of(context).colorScheme;
    final sel = ref.watch(noteSelectionProvider);
    if (sel.isEmpty) return const SizedBox.shrink();

    Widget act(IconData icon, String label, {required VoidCallback onTap, Color? color}) {
      return InkWell(
        borderRadius: BorderRadius.circular(10),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Icon(icon, size: 19, color: color ?? scheme.onPrimary),
            const SizedBox(height: 2),
            Text(label, style: TextStyle(fontSize: JianjiType.caption, color: color ?? scheme.onPrimary)),
          ]),
        ),
      );
    }

    return Material(
      color: scheme.primary,
      elevation: 6,
      child: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 4),
          child: Row(children: [
            Padding(
              padding: const EdgeInsets.only(left: 8),
              child: Text('已选 ${sel.length}', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: scheme.onPrimary)),
            ),
            const Spacer(),
            act(Icons.push_pin_outlined, '置顶', onTap: () => _pin(context, ref)),
            act(Icons.sell_outlined, '标签', onTap: () => _addTag(context, ref)),
            act(Icons.folder_outlined, '移动', onTap: () => _move(context, ref)),
            act(Icons.delete_outline, '删除', color: scheme.brightness == Brightness.light ? const Color(0xFFFFD7D4) : const Color(0xFF691913), onTap: () => _delete(context, ref)),
          ]),
        ),
      ),
    );
  }

  Set<String> _ids(WidgetRef ref) => ref.read(noteSelectionProvider);

  void _done(BuildContext context, WidgetRef ref) => ref.read(noteSelectionProvider.notifier).clear();

  Future<void> _pin(BuildContext context, WidgetRef ref) async {
    final ids = _ids(ref).toList();
    final engine = ref.read(syncEngineProvider);
    // 置顶状态以库为准（stream family 缓存不保证有值）：有未置顶→全部置顶，否则全部取消
    final db = ref.read(appDatabaseProvider);
    final rows = await (db.select(db.notes)..where((t) => t.id.isIn(ids))).get();
    final to = rows.any((r) => r.pinned != 1);
    var ok = 0;
    String? err;
    for (final id in ids) {
      try {
        await engine.togglePin(id, to);
        ok++;
      } on ApiFailure catch (e) {
        err ??= e.message;
        if (e.isUnauthenticated) break; // 会话失效：余下必然同因，别逐篇刷错
      }
    }
    if (!context.mounted) return;
    final done = to ? '已置顶 $ok 篇' : '已取消置顶 $ok 篇';
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
      // 真实原因透传（1.0.27 实机问询：曾一律弹「需联网」）
      content: Text(err == null ? done : (ok > 0 ? '$done，其余失败：$err' : '置顶失败：$err')),
      duration: const Duration(seconds: 3),
    ));
    _done(context, ref);
  }

  Future<void> _addTag(BuildContext context, WidgetRef ref) async {
    final ids = _ids(ref).toList();
    final controller = TextEditingController();
    final name = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('为 ${ids.length} 篇笔记加标签'),
        content: TextField(
          controller: controller,
          autofocus: true,
          decoration: const InputDecoration(labelText: '标签名', hintText: '回车确认'),
          onSubmitted: (v) => Navigator.pop(ctx, v.trim()),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('取消')),
          FilledButton(onPressed: () => Navigator.pop(ctx, controller.text.trim()), child: const Text('添加')),
        ],
      ),
    );
    if (name == null || name.isEmpty || !context.mounted) return;
    final n = await ref.read(syncEngineProvider).addTagToNotes(ids, name);
    if (!context.mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(n > 0 ? '已为 $n 篇笔记添加 #$name' : '所选笔记均已带该标签'), duration: const Duration(seconds: 2)));
    _done(context, ref);
  }

  Future<void> _move(BuildContext context, WidgetRef ref) async {
    final ids = _ids(ref).toList();
    final notebooks = ref.read(notebooksStreamProvider).value ?? const [];
    final target = await showModalBottomSheet<String>(
      context: context,
      builder: (ctx) => SafeArea(
        child: ListView(shrinkWrap: true, children: [
          const Padding(padding: EdgeInsets.all(14), child: Text('移动到笔记本', style: TextStyle(fontWeight: FontWeight.w700))),
          for (final nb in notebooks)
            ListTile(title: Text(nb.name), onTap: () => Navigator.pop(ctx, nb.id)),
        ]),
      ),
    );
    if (target == null || !context.mounted) return;
    final n = await ref.read(syncEngineProvider).moveNotesTo(ids, target);
    if (!context.mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(n > 0 ? '已移动 $n 篇' : '所选笔记已在该笔记本'), duration: const Duration(seconds: 2)));
    _done(context, ref);
  }

  Future<void> _delete(BuildContext context, WidgetRef ref) async {
    final ids = _ids(ref).toList();
    final engine = ref.read(syncEngineProvider);
    // messenger 先抓：确认弹窗 await 后本条 context 可能已随选择态重建（红线 10）
    final messenger = ScaffoldMessenger.of(context);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('删除 ${ids.length} 篇笔记？'),
        content: const Text('将移入回收站，30 天内可在「库 → 回收站」恢复。'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('取消')),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: Theme.of(ctx).colorScheme.error),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('删除'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    for (final id in ids) {
      await engine.markNoteDeleted(id);
    }
    messenger.showSnackBar(SnackBar(
      content: Text('已移入回收站 ${ids.length} 篇 · 30 天内可恢复'),
      duration: const Duration(seconds: 3),
    ));
    ref.read(noteSelectionProvider.notifier).clear();
  }
}
