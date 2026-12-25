import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/models.dart';
import '../../core/theme.dart';
import '../auth/providers.dart';

class TrashScreen extends ConsumerStatefulWidget {
  const TrashScreen({super.key});

  @override
  ConsumerState<TrashScreen> createState() => _TrashScreenState();
}

class _TrashScreenState extends ConsumerState<TrashScreen> {
  late Future<({List<TrashItem> items, int ttlDays})> _future;

  @override
  void initState() {
    super.initState();
    _future = ref.read(syncEngineProvider).getTrash();
  }

  Future<void> _reload() async {
    setState(() {
      _future = ref.read(syncEngineProvider).getTrash();
    });
  }

  Future<void> _restore(TrashItem it) async {
    try {
      await ref.read(syncEngineProvider).restoreFromTrash(it.id);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('已恢复「${it.title}」')));
      await _reload();
    } on ApiFailure catch (e) {
      _showErr(e.message);
    }
  }

  Future<void> _purge(TrashItem it) async {
    final ok = await _confirm(context, '彻底删除', '「${it.title}」将无法恢复。确定？');
    if (ok != true) return;
    try {
      await ref.read(syncEngineProvider).purgeTrashNote(it.id);
      await _reload();
    } on ApiFailure catch (e) {
      _showErr(e.message);
    }
  }

  Future<void> _empty() async {
    final ok = await _confirm(context, '清空回收站', '所有已删除笔记将彻底移除，无法恢复。确定？');
    if (ok != true) return;
    try {
      await ref.read(syncEngineProvider).emptyTrash();
      await _reload();
    } on ApiFailure catch (e) {
      _showErr(e.message);
    }
  }

  void _showErr(String m) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(m)));
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('回收站'),
        actions: [
          IconButton(tooltip: '清空回收站', icon: const Icon(Icons.delete_forever_outlined), onPressed: _empty),
        ],
      ),
      body: FutureBuilder(
        future: _future,
        builder: (ctx, snap) {
          if (snap.connectionState != ConnectionState.done) {
            return const Center(child: CircularProgressIndicator());
          }
          if (snap.hasError) {
            return Center(child: Text('加载失败：${snap.error}', textAlign: TextAlign.center));
          }
          final data = snap.data!;
          if (data.items.isEmpty) {
            return const Center(child: Text('回收站是空的'));
          }
          return RefreshIndicator(
            onRefresh: _reload,
            child: ListView(
              padding: const EdgeInsets.only(top: 4, bottom: 16),
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(22, 2, 22, 10),
                  child: Text('删除的笔记保留 ${data.ttlDays} 天，到期自动彻底删除。',
                      style: TextStyle(color: Theme.of(context).colorScheme.onSurfaceVariant, fontSize: 12)),
                ),
                for (final it in data.items)
                  _TrashCard(
                    item: it,
                    ttlDays: data.ttlDays,
                    onRestore: () => _restore(it),
                    onPurge: () => _purge(it),
                  ),
              ],
            ),
          );
        },
      ),
    );
  }

}

/// 回收站条目卡（v2）：剩余天数徽标（<15 天转警示）+ 明确的恢复/彻底删除按钮。
class _TrashCard extends StatelessWidget {
  const _TrashCard({required this.item, required this.ttlDays, required this.onRestore, required this.onPurge});

  final TrashItem item;
  final int ttlDays;
  final VoidCallback onRestore;
  final VoidCallback onPurge;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final elapsed = DateTime.now().millisecondsSinceEpoch - item.deletedAt;
    final remainDays = (ttlDays - (elapsed / 86400000)).ceil();
    final urgent = remainDays < 15;
    final d = DateTime.fromMillisecondsSinceEpoch(item.deletedAt);
    String two(int v) => v.toString().padLeft(2, '0');
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
        decoration: BoxDecoration(
          color: scheme.surfaceContainerLowest,
          borderRadius: BorderRadius.circular(12),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(item.title.isEmpty ? '无标题笔记' : item.title,
                      maxLines: 1, overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600)),
                ),
                const SizedBox(width: 6),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 1),
                  decoration: BoxDecoration(
                    color: (urgent ? scheme.warningInk : scheme.successInk).withValues(alpha: .09),
                    borderRadius: BorderRadius.circular(5),
                  ),
                  child: Text(remainDays > 0 ? '剩 $remainDays 天' : '即将清除',
                      style: TextStyle(
                          fontSize: JianjiType.caption,
                          fontWeight: FontWeight.w700,
                          color: urgent ? scheme.warningInk : scheme.successInk)),
                ),
              ],
            ),
            const SizedBox(height: 4),
            Text('移入于 ${d.year}-${two(d.month)}-${two(d.day)} · ${item.charLen} 字',
                style: TextStyle(fontSize: JianjiType.caption, color: scheme.outline)),
            const SizedBox(height: 10),
            Row(
              children: [
                Expanded(
                  child: _pill(context, label: '恢复', icon: Icons.restore,
                      bg: scheme.primary.withValues(alpha: 0.10), fg: scheme.primary, onTap: onRestore),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: _pill(context, label: '彻底删除', icon: Icons.delete_outline,
                      bg: scheme.error.withValues(alpha: 0.08), fg: scheme.error, onTap: onPurge),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _pill(BuildContext context,
      {required String label, required IconData icon, required Color bg, required Color fg, required VoidCallback onTap}) {
    return Material(
      color: bg,
      borderRadius: BorderRadius.circular(8),
      child: InkWell(
        borderRadius: BorderRadius.circular(8),
        onTap: onTap,
        child: SizedBox(
          height: 34,
          child: Row(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Icon(icon, size: 14, color: fg),
              const SizedBox(width: 5),
              Text(label, style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: fg)),
            ],
          ),
        ),
      ),
    );
  }
}

Future<bool?> _confirm(BuildContext context, String title, String body) {
  return showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: Text(title),
      content: Text(body),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('取消')),
        FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('确定')),
      ],
    ),
  );
}
