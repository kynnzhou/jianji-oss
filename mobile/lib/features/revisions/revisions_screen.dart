import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/models.dart';
import '../auth/providers.dart';
import '../../core/theme.dart';

/// 版本历史：左列表（每篇最多 20 版）+ 右预览 + 回滚（二次确认，回滚前服务端自动存当前版）。
class RevisionsScreen extends ConsumerStatefulWidget {
  const RevisionsScreen({super.key, required this.noteId, this.noteTitle = ''});

  final String noteId;
  final String noteTitle;

  @override
  ConsumerState<RevisionsScreen> createState() => _RevisionsScreenState();
}

class _RevisionsScreenState extends ConsumerState<RevisionsScreen> {
  late Future<List<Revision>> _list;
  RevisionDetail? _preview;
  int? _previewId;
  String? _error;

  @override
  void initState() {
    super.initState();
    _list = ref.read(syncEngineProvider).getRevisions(widget.noteId);
  }

  void _showErr(String m) => setState(() => _error = m);

  Future<void> _openPreview(Revision r) async {
    try {
      final d = await ref.read(syncEngineProvider).getRevision(widget.noteId, r.id);
      if (mounted) setState(() => _preview = d);
    } on ApiFailure catch (e) {
      if (mounted) _showErr(e.message);
    }
  }

  Future<void> _restore(Revision r) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('回滚到此版本'),
        content: Text('将用 ${_fmt(r.createdAt)} 的版本覆盖当前内容。\n当前内容会先自动存为一版，可再次回滚撤销。'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('取消')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('回滚')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await ref.read(syncEngineProvider).restoreRevision(widget.noteId, r.id);
      if (!mounted) return;
      // 审计 L7：提示必须先于 pop——对已弹出路由的 context 调 ScaffoldMessenger
      // 会把提示丢进死路由（失败/成功都可能不可见）
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('已回滚')));
      Navigator.pop(context, true); // 通知上一页刷新
    } on ApiFailure catch (e) {
      _showErr(e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Scaffold(
      appBar: AppBar(title: Text('历史版本 · ${widget.noteTitle.isEmpty ? widget.noteId : widget.noteTitle}')),
      body: Column(
        children: [
          if (_error != null)
            Padding(padding: const EdgeInsets.all(12), child: Text(_error!, style: TextStyle(color: scheme.error))),
          Expanded(
            child: FutureBuilder(
              future: _list,
              builder: (ctx, snap) {
                if (snap.connectionState != ConnectionState.done) {
                  return const Center(child: CircularProgressIndicator());
                }
                if (snap.hasError) return Center(child: Text('加载失败：${snap.error}'));
                final items = snap.data!;
                if (items.isEmpty) {
                  return const Center(child: Text('还没有历史版本（每次保存自动留版）'));
                }
                return ListView(
                  padding: const EdgeInsets.only(top: 4, bottom: 16),
                  children: [
                    for (final r in items) _RevCard(
                      revision: r,
                      index: items.length - items.indexOf(r),
                      total: items.length,
                      selected: _previewId == r.id,
                      onTap: () {
                        _previewId = r.id;
                        _openPreview(r);
                        setState(() {});
                      },
                      onRestore: () => _restore(r),
                    ),
                  ],
                );
              },
            ),
          ),
          if (_preview != null)
            Container(
              height: 220,
              width: double.infinity,
              color: scheme.surfaceContainerLow,
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('预览 · ${_preview!.title}', style: const TextStyle(fontWeight: FontWeight.w700)),
                  const SizedBox(height: 6),
                  Expanded(
                    child: SingleChildScrollView(
                      child: SelectableText(_preview!.content.isEmpty ? '（空）' : _preview!.content,
                          style: const TextStyle(fontSize: 13, height: 1.6)),
                    ),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }

  String _fmt(int ms) {
    final d = DateTime.fromMillisecondsSinceEpoch(ms);
    String two(int v) => v.toString().padLeft(2, '0');
    return '${d.month}-${d.day} ${two(d.hour)}:${two(d.minute)}';
  }
}

/// 版本卡（v2）：版本号 + 时间 + 字数；当前预览版本带 accent 左缘；预览/回滚按钮。
class _RevCard extends StatelessWidget {
  const _RevCard({
    required this.revision,
    required this.index,
    required this.total,
    required this.selected,
    required this.onTap,
    required this.onRestore,
  });

  final Revision revision;
  final int index;
  final int total;
  final bool selected;
  final VoidCallback onTap;
  final VoidCallback onRestore;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      child: Material(
        color: scheme.surfaceContainerLowest,
        borderRadius: BorderRadius.circular(12),
        child: InkWell(
          borderRadius: BorderRadius.circular(12),
          onTap: onTap,
          child: Container(
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(12),
              border: Border(left: BorderSide(color: selected ? scheme.primary : Colors.transparent, width: 3)),
            ),
            padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 11),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Text('版本 $index',
                        style: TextStyle(
                            fontSize: 14,
                            fontWeight: FontWeight.w700,
                            color: selected ? scheme.primary : scheme.onSurface)),
                    const SizedBox(width: 8),
                    if (selected)
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 1),
                        decoration: BoxDecoration(
                          color: scheme.primary.withValues(alpha: 0.10),
                          borderRadius: BorderRadius.circular(5),
                        ),
                        child: Text('当前预览',
                            style: TextStyle(fontSize: JianjiType.caption, fontWeight: FontWeight.w700, color: scheme.primary)),
                      ),
                    const Spacer(),
                    Text('共 $total 版', style: TextStyle(fontSize: JianjiType.caption, color: scheme.outline)),
                  ],
                ),
                const SizedBox(height: 3),
                Text('${_fmtT(revision.createdAt)} · ${revision.charLen} 字',
                    style: TextStyle(fontSize: JianjiType.caption, color: scheme.outline)),
                const SizedBox(height: 9),
                Row(
                  children: [
                    Expanded(
                      child: OutlinedButton(
                        style: OutlinedButton.styleFrom(
                          minimumSize: const Size.fromHeight(34),
                          padding: EdgeInsets.zero,
                          textStyle: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
                        ),
                        onPressed: onTap,
                        child: const Text('预览'),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: FilledButton.tonal(
                        style: FilledButton.styleFrom(
                          minimumSize: const Size.fromHeight(34),
                          padding: EdgeInsets.zero,
                          backgroundColor: scheme.primary.withValues(alpha: 0.10),
                          foregroundColor: scheme.primary,
                          textStyle: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
                        ),
                        onPressed: onRestore,
                        child: const Text('回滚到此版'),
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  String _fmtT(int ms) {
    final d = DateTime.fromMillisecondsSinceEpoch(ms);
    String two(int v) => v.toString().padLeft(2, '0');
    return '${d.year}-${two(d.month)}-${two(d.day)} ${two(d.hour)}:${two(d.minute)}';
  }
}
