/// AI 历史会话弹层（2026-11-25 自 ai_chat_screen.dart 拆出，守单文件 300 行规则）：
/// 列表 + 删除（确认），点击载入继续追问。
library;

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/relative_time.dart';

import 'ai_chat_controller.dart';

class AiHistorySheet extends ConsumerStatefulWidget {
  const AiHistorySheet({super.key});

  @override
  ConsumerState<AiHistorySheet> createState() => _AiHistorySheetState();
}

class _AiHistorySheetState extends ConsumerState<AiHistorySheet> {
  late Future<List<AiConversationItem>> _future;

  @override
  void initState() {
    super.initState();
    _future = ref.read(aiChatProvider.notifier).fetchConversations();
  }

  void _reload() => setState(() => _future = ref.read(aiChatProvider.notifier).fetchConversations());

  Future<void> _load(AiConversationItem c) async {
    // 弹层 pop 后自身 context 失效：失败提示改用预先抓取的根级 messenger（红线 10）
    final messenger = ScaffoldMessenger.of(context);
    Navigator.of(context).pop();
    try {
      await ref.read(aiChatProvider.notifier).loadConversation(c.id);
    } on ApiFailure catch (e) {
      messenger.showSnackBar(
          SnackBar(content: Text('载入会话失败：${e.message}'), duration: const Duration(seconds: 3)));
    }
  }

  Future<void> _delete(AiConversationItem c) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('删除会话'),
        content: Text('「${c.title.isEmpty ? '未命名会话' : c.title}」及其全部消息将被删除，不可恢复。确定？'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('取消')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('删除')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await ref.read(aiChatProvider.notifier).deleteConversation(c.id);
      _reload();
    } on ApiFailure catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text('删除失败：${e.message}'), duration: const Duration(seconds: 3)));
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return SafeArea(
      child: SizedBox(
        height: MediaQuery.sizeOf(context).height * 0.6,
        child: Column(
          children: [
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 20),
              child: Align(
                alignment: Alignment.centerLeft,
                child: Text('历史会话', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: scheme.onSurface)),
              ),
            ),
            Expanded(
              child: FutureBuilder<List<AiConversationItem>>(
                future: _future,
                builder: (ctx, snap) {
                  if (snap.connectionState != ConnectionState.done) {
                    return const Center(child: CircularProgressIndicator(strokeWidth: 2));
                  }
                  if (snap.hasError) {
                    return Center(
                      child: Text('载入失败：${snap.error}',
                          style: TextStyle(fontSize: 13, color: scheme.error), textAlign: TextAlign.center),
                    );
                  }
                  final items = snap.data ?? const <AiConversationItem>[];
                  if (items.isEmpty) {
                    return Center(child: Text('还没有历史会话', style: TextStyle(fontSize: 13, color: scheme.onSurfaceVariant)));
                  }
                  return ListView.builder(
                    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
                    itemCount: items.length,
                    itemBuilder: (ctx, i) {
                      final c = items[i];
                      return ListTile(
                        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                        leading: const Icon(Icons.chat_bubble_outline, size: 20),
                        title: Text(c.title.isEmpty ? '未命名会话' : c.title,
                            maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 14)),
                        subtitle: Text('${relativeTime(c.updatedAt)} · ${c.count} 条',
                            style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant)),
                        trailing: IconButton(
                          tooltip: '删除会话',
                          icon: const Icon(Icons.delete_outline, size: 20),
                          onPressed: () => _delete(c),
                        ),
                        onTap: () => _load(c),
                      );
                    },
                  );
                },
              ),
            ),
          ],
        ),
      ),
    );
  }
}