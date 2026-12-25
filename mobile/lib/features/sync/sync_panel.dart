import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/app_database.dart';
import '../../sync/sync_engine.dart';
import '../auth/providers.dart';
import '../../core/theme.dart';

/// 同步与恢复面板（对齐设计稿 1E）：状态摘要 + 待同步明细 + 冲突副本三选项 + 立即重试。
class SyncPanel extends ConsumerWidget {
  const SyncPanel({super.key});

  static Future<void> show(BuildContext context) {
    return showModalBottomSheet(
      context: context,
      showDragHandle: true,
      isScrollControlled: true,
      builder: (_) => const SyncPanel(),
    );
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final scheme = Theme.of(context).colorScheme;
    final status = ref.watch(syncStatusProvider).value ?? const SyncStatus(SyncPhase.idle);
    final conflicts = ref.watch(conflictCountProvider).value ?? 0;
    final pendingNotes = ref.watch(pendingNotesProvider).value ?? const <Note>[];

    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 0, 16, 20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('同步与恢复', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: scheme.onSurface)),
            const SizedBox(height: 4),
            Text(_summary(status, conflicts, pendingNotes.length),
                style: TextStyle(fontSize: 13, color: scheme.onSurfaceVariant)),
            const SizedBox(height: 12),
            if (conflicts > 0) ...[
              Text('冲突（$conflicts）', style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
              const SizedBox(height: 4),
              Flexible(child: _ConflictList()),
              const SizedBox(height: 12),
            ],
            if (pendingNotes.isNotEmpty) ...[
              Text('待同步（${pendingNotes.length}）', style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
              for (final n in pendingNotes.take(6))
                ListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  title: Text(n.title.isEmpty ? '无标题笔记' : n.title, maxLines: 1, overflow: TextOverflow.ellipsis),
                  subtitle: Text(n.deleted == 1 ? '待删除' : '等待网络', style: const TextStyle(fontSize: JianjiType.caption)),
                ),
            ],
            const SizedBox(height: 8),
            Row(
              children: [
                FilledButton.icon(
                  onPressed: () => ref.read(syncEngineProvider).push(),
                  icon: const Icon(Icons.sync, size: 18),
                  label: const Text('立即重试'),
                ),
                const SizedBox(width: 10),
                TextButton(onPressed: () => Navigator.pop(context), child: const Text('关闭')),
              ],
            ),
          ],
        ),
      ),
    );
  }

  String _summary(SyncStatus s, int conflicts, int pending) {
    if (conflicts > 0) return '存在 $conflicts 条冲突，本机草稿已保留，请逐条处置。';
    if (s.phase == SyncPhase.syncing) return '正在同步…';
    if (pending > 0) return '$pending 项待同步。';
    return '所有改动均已写入服务器。';
  }
}

class _ConflictList extends ConsumerWidget {
  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final conflicts = ref.watch(conflictsProvider).value ?? const <ConflictNote>[];
    return ListView(
      shrinkWrap: true,
      children: [
        for (final c in conflicts)
          Card(
            child: Padding(
              padding: const EdgeInsets.fromLTRB(12, 10, 12, 6),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(c.title.isEmpty ? '无标题笔记' : c.title, style: const TextStyle(fontWeight: FontWeight.w600)),
                  const SizedBox(height: 4),
                  // Round30 A2：两版对照（冲突副本=本机被拒快照，notes 镜像=服务器权威版）
                  _ConflictCompare(conflict: c),
                  Wrap(
                    spacing: 4,
                    children: [
                      TextButton(onPressed: () => ref.read(syncEngineProvider).resolveConflictKeepBoth(c.id), child: const Text('保留两份')),
                      TextButton(onPressed: () => ref.read(syncEngineProvider).overwriteConflictWithLocal(c.id), child: const Text('用我的覆盖')),
                      TextButton(
                        onPressed: () {
                          ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('已丢弃本机版')));
                          ref.read(syncEngineProvider).dismissConflict(c.id);
                        },
                        child: const Text('丢弃本机版'),
                      ),
                    ],
                  ),
                ],
              ),
            ),
          ),
      ],
    );
  }
}

/// 两版对照：左右各一栏（本机版/服务器版），各取正文前 8 行，可上下滚动细看。
class _ConflictCompare extends ConsumerStatefulWidget {
  const _ConflictCompare({required this.conflict});

  final ConflictNote conflict;

  @override
  ConsumerState<_ConflictCompare> createState() => _ConflictCompareState();
}

class _ConflictCompareState extends ConsumerState<_ConflictCompare> {
  String? _serverText;

  @override
  void initState() {
    super.initState();
    _loadServer();
  }

  Future<void> _loadServer() async {
    // 冲突产生后 pull 已用服务器权威版覆盖镜像：notes 表同 id 行即服务器版
    final row = await (ref.read(appDatabaseProvider).select(ref.read(appDatabaseProvider).notes)
          ..where((t) => t.id.equals(widget.conflict.id)))
        .getSingleOrNull();
    if (mounted) setState(() => _serverText = row?.content ?? '（笔记已在服务器删除）');
  }

  static String _head(String text) {
    final lines = text.split('\n').where((l) => l.trim().isNotEmpty).take(8).join('\n');
    return lines.isEmpty ? '（空）' : lines;
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    Widget pane(String label, String text, Color labelColor) {
      return Expanded(
        child: Container(
          height: 118,
          padding: const EdgeInsets.all(8),
          decoration: BoxDecoration(
            color: scheme.surfaceContainerHighest.withValues(alpha: .5),
            borderRadius: BorderRadius.circular(9),
            border: Border.all(color: scheme.outlineVariant.withValues(alpha: .5)),
          ),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(label, style: TextStyle(fontSize: JianjiType.caption, fontWeight: FontWeight.w700, color: labelColor)),
            const SizedBox(height: 3),
            Expanded(
              child: SingleChildScrollView(
                child: Text(_head(text), style: TextStyle(fontSize: JianjiType.caption, height: 1.55, color: scheme.onSurfaceVariant)),
              ),
            ),
          ]),
        ),
      );
    }

    return Row(children: [
      pane('本机版（你的改动）', widget.conflict.content, scheme.primary),
      const SizedBox(width: 8),
      pane('服务器版', _serverText ?? '读取中…', scheme.onSurfaceVariant),
    ]);
  }
}

// 待同步笔记 + 冲突副本的流（供面板订阅）。
final pendingNotesProvider = StreamProvider<List<Note>>((ref) {
  final db = ref.watch(appDatabaseProvider);
  return (db.select(db.notes)..where((t) => t.dirty.equals(1))).watch();
});

final conflictsProvider = StreamProvider<List<ConflictNote>>((ref) {
  final db = ref.watch(appDatabaseProvider);
  return db.select(db.conflictNotes).watch();
});
