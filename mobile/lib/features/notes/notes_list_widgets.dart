part of 'notes_list_screen.dart';

/// 显式搜索框（视觉按 round36-android.css .search-button：描边容器+放大镜）。
class _SearchField extends StatelessWidget {
  const _SearchField({required this.onTap});

  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Material(
      color: scheme.surface,
      borderRadius: BorderRadius.circular(12),
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: onTap,
        child: Container(
          constraints: const BoxConstraints(minHeight: 48),
          padding: const EdgeInsets.symmetric(horizontal: 14),
          decoration: BoxDecoration(
            border: Border.all(color: scheme.outlineVariant),
            borderRadius: BorderRadius.circular(12),
          ),
          child: Row(
            children: [
              Icon(Icons.search, size: 20, color: scheme.onSurfaceVariant),
              const SizedBox(width: 10),
              Expanded(child: Text('搜索标题、正文、标签…', maxLines: 1, overflow: TextOverflow.ellipsis,
                  style: TextStyle(fontSize: 14, color: scheme.onSurfaceVariant))),
            ],
          ),
        ),
      ),
    );
  }
}

/// 筛选 chip 行：全部 | 置顶 | #标签（取最高频 6 个）。单选语义：
/// 置顶与标签互斥；标签点击沿用 activeTagProvider（标题/流查询管线不变）。
class _FilterChips extends ConsumerWidget {
  const _FilterChips();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final scheme = Theme.of(context).colorScheme;
    final tag = ref.watch(activeTagProvider);
    final pinnedOnly = ref.watch(pinnedOnlyProvider);
    final tags = (ref.watch(tagsCountProvider).value ?? const <String, int>{}).keys.take(6).toList();
    Widget chip(String label, {required bool active, VoidCallback? onTap, IconData? icon}) {
      return InkWell(
        borderRadius: BorderRadius.circular(10),
        onTap: onTap,
        child: Container(
          constraints: const BoxConstraints(minHeight: 36),
          padding: const EdgeInsets.symmetric(horizontal: 13),
          decoration: BoxDecoration(
            color: active ? scheme.primaryContainer : scheme.surfaceContainerLowest,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(
              color: active ? scheme.primaryContainer : scheme.outlineVariant,
            ),
          ),
          child: Row(mainAxisSize: MainAxisSize.min, children: [
            if (icon != null) ...[
              Icon(icon, size: 14, color: active ? scheme.primary : scheme.onSurfaceVariant),
              const SizedBox(width: 4),
            ],
            Text(label,
                style: TextStyle(
                    fontSize: 12,
                    fontWeight: active ? FontWeight.w600 : FontWeight.w400,
                    color: active ? scheme.primary : scheme.onSurfaceVariant)),
          ]),
        ),
      );
    }

    return SizedBox(
      height: 48 + (MediaQuery.textScalerOf(context).scale(12) - 12).clamp(0, 48) * 1.5,
      child: ListView(
        scrollDirection: Axis.horizontal,
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
        children: [
          chip('全部',
              active: tag == null && !pinnedOnly,
              onTap: () {
                ref.read(activeTagProvider.notifier).select(null);
                ref.read(pinnedOnlyProvider.notifier).set(false);
              }),
          const SizedBox(width: 8),
          chip('置顶',
              icon: Icons.push_pin,
              active: pinnedOnly,
              onTap: () {
                ref.read(pinnedOnlyProvider.notifier).set(true);
                ref.read(activeTagProvider.notifier).select(null);
              }),
          for (final t in tags) ...[
            const SizedBox(width: 8),
            chip('#$t',
                active: tag == t,
                onTap: () {
                  ref.read(pinnedOnlyProvider.notifier).set(false);
                  ref.read(activeTagProvider.notifier).select(tag == t ? null : t);
                }),
          ],
        ],
      ),
    );
  }
}

class _NoteTile extends ConsumerWidget {
  const _NoteTile({required this.note, required this.selected, required this.onTap});

  final Note note;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final scheme = Theme.of(context).colorScheme;
    final tags = decodeTags(note.tags); // 容错解码（审计 M2 收口：统一走 decodeTags）
    final snippet = note.content.split('\n').where((l) => l.trim().isNotEmpty).skip(1).firstOrNull ??
        note.content.split('\n').firstWhere((l) => l.trim().isNotEmpty, orElse: () => '');
    // Round30 A2：选择模式——长按进入并勾中，勾选态点按切换；拖删在选择态禁用
    final selNotifier = ref.watch(noteSelectionProvider.notifier);
    final selecting = ref.watch(noteSelectionProvider).isNotEmpty;
    final checked = ref.watch(noteSelectionProvider).contains(note.id);
    final highlighted = selected || checked;
    return Dismissible(
      key: ValueKey('dismiss-${note.id}'),
      direction: selecting ? DismissDirection.none : DismissDirection.endToStart,
      background: Container(
        alignment: Alignment.centerRight,
        padding: const EdgeInsets.only(right: 20),
        margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
        decoration: BoxDecoration(color: scheme.error, borderRadius: BorderRadius.circular(14)),
        child: Icon(Icons.delete_outline, color: scheme.onError),
      ),
      confirmDismiss: (_) async {
        // messenger/engine 在 await 前抓取：tile 随流重建随时销毁，撤销回调里
        // 原来用已销毁 tile 的 context 判 mounted，点撤销时必为 false → 失败静默（红线 10）
        final messenger = ScaffoldMessenger.of(context);
        final engine = ref.read(syncEngineProvider);
        await engine.markNoteDeleted(note.id);
        if (!context.mounted) return false;
        messenger.showSnackBar(SnackBar(
          content: Text('已移入回收站：${note.title.isEmpty ? '无标题笔记' : note.title}'),
          duration: const Duration(seconds: 4),
          action: SnackBarAction(
            label: '撤销',
            onPressed: () async {
              // 撤销走网络（restoreFromTrash）：离线/失败必须可见（审计 M3）
              try {
                await engine.restoreFromTrash(note.id);
              } on ApiFailure catch (e) {
                messenger.showSnackBar(
                    SnackBar(content: Text('撤销失败：${e.message}'), duration: const Duration(seconds: 3)));
              }
            },
          ),
        ));
        return false; // 列表由 Drift 流自动更新，不让 Dismissible 自行移除动画收尾
      },
      child: Card(
        margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
        color: highlighted ? scheme.secondaryContainer : null,
        clipBehavior: Clip.antiAlias,
        child: DecoratedBox(
          decoration: BoxDecoration(border: Border(left: BorderSide(
            width: 3, color: highlighted ? scheme.primary : Colors.transparent))),
          child: ListTile(
            contentPadding: const EdgeInsets.fromLTRB(14, 4, 6, 4),
            leading: selecting
                ? Checkbox(value: checked, onChanged: (_) => selNotifier.toggle(note.id))
                : null,
            onTap: selecting ? () => selNotifier.toggle(note.id) : onTap,
            onLongPress: () =>
                selecting ? selNotifier.toggle(note.id) : selNotifier.enterWith(note.id),
            title: Row(
              children: [
                Expanded(
                  child: Text(note.title.isEmpty ? '无标题笔记' : note.title,
                      maxLines: 1, overflow: TextOverflow.ellipsis, style: Theme.of(context).textTheme.titleMedium),
                ),
                if (note.dirty == 1)
                  Tooltip(message: '等待同步', child: Icon(Icons.cloud_upload_outlined, size: 16, color: scheme.warningInk)),
              ],
            ),
            subtitle: tags.isEmpty
                ? Text(snippet, maxLines: 1, overflow: TextOverflow.ellipsis)
                : Text('#${tags.first}${snippet.isEmpty ? '' : ' · $snippet'}',
                    maxLines: 1, overflow: TextOverflow.ellipsis),
            // Round30 A2：置顶改常驻图标（原长按入口让位多选）；有标签时标签挪到副标题
            trailing: IconButton(
              tooltip: note.pinned == 1 ? '取消置顶' : '置顶',
              icon: Icon(
                note.pinned == 1 ? Icons.push_pin : Icons.push_pin_outlined,
                size: 18,
                color: note.pinned == 1 ? scheme.primary : scheme.onSurfaceVariant,
              ),
              onPressed: () => _confirmPin(context, ref),
            ),
          ),
        ),
      ),
    );
  }

  Future<void> _confirmPin(BuildContext context, WidgetRef ref) async {
    final to = note.pinned != 1;
    try {
      await ref.read(syncEngineProvider).togglePin(note.id, to);
      if (!context.mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(to ? '已置顶' : '已取消置顶'),
        duration: const Duration(seconds: 2),
      ));
    } on ApiFailure catch (e) {
      // 真实原因透传（1.0.27 实机问询：曾一律弹「需联网」，会话过期被误导成网络问题）
      if (!context.mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text('置顶失败：${e.message}'),
        duration: const Duration(seconds: 3),
      ));
    }
  }
}
