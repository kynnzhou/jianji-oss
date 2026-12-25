import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../auth/auth_controller.dart';
import '../auth/providers.dart';
import 'agent_sheet.dart';
import 'ai_chat_controller.dart';
import 'ai_chat_history_sheet.dart';
import 'ai_chat_widgets.dart';

/// AI 问答页（Round27 甲方案底 Tab；交互稿 §三：SSE 流式 + 会话 + 引用卡）。
/// 2026-11-25 拆分（守单文件 300 行规则）：展示部件在 ai_chat_widgets.dart，
/// 历史会话弹层在 ai_chat_history_sheet.dart。
class AiChatScreen extends ConsumerStatefulWidget {
  const AiChatScreen({super.key});

  @override
  ConsumerState<AiChatScreen> createState() => _AiChatScreenState();
}

class _AiChatScreenState extends ConsumerState<AiChatScreen> {
  final _input = TextEditingController();

  void _send(String text) {
    final q = text.trim();
    if (q.isEmpty) return;
    ref.read(aiChatProvider.notifier).send(q);
    _input.clear();
  }

  Future<void> _openHistory() async {
    await showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      builder: (_) => const AiHistorySheet(),
    );
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(aiChatProvider);
    final scheme = Theme.of(context).colorScheme;
    // Round36：按用户 AI 授权——未开通用户就地空态（输入区一并收起；后端亦有 403 门）
    final user = ref.watch(authControllerProvider);
    final aiDenied = user is AuthAuthenticated && !user.user.aiEnabled && user.user.role != 'admin';
    // 「问这篇」跳转载体：编辑页播种 → 切到本 Tab 时预填输入框并聚焦（消费即清）
    ref.listen(aiSeedProvider, (prev, next) {
      if (next == null) return;
      _input.text = next;
      _input.selection = TextSelection.collapsed(offset: next.length);
      ref.read(aiSeedProvider.notifier).consume();
      FocusScope.of(context).requestFocus();
    });
    return Scaffold(
      appBar: AppBar(
        title: const Text('AI 助手', style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700)),
        actions: [
          IconButton(
            tooltip: 'AI 动手整理（出提案，批准后执行）',
            icon: const Icon(Icons.bolt),
            onPressed: () => showAgentSheet(context),
          ),
          IconButton(
            tooltip: '开始一个新会话',
            icon: const Icon(Icons.add_comment_outlined),
            onPressed: state.streaming ? null : () => ref.read(aiChatProvider.notifier).newConversation(),
          ),
          IconButton(
            tooltip: '历史会话',
            icon: const Icon(Icons.history),
            onPressed: _openHistory,
          ),
          const SizedBox(width: 4),
        ],
      ),
      body: Column(
        children: [
          Expanded(
            child: aiDenied
                ? ListView(
                    children: [
                      SizedBox(
                        height: MediaQuery.sizeOf(context).height * 0.42,
                        child: Column(
                          mainAxisAlignment: MainAxisAlignment.center,
                          children: [
                            Icon(Icons.smart_toy_outlined, size: 44, color: scheme.onSurfaceVariant.withValues(alpha: 0.55)),
                            const SizedBox(height: 14),
                            Text('AI 未对你开通', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: scheme.onSurface)),
                            const SizedBox(height: 6),
                            Text('管理员未为你开通 AI 助手。\n如需使用，请联系管理员开通。',
                                textAlign: TextAlign.center,
                                style: TextStyle(fontSize: 13, height: 1.7, color: scheme.onSurfaceVariant)),
                          ],
                        ),
                      ),
                    ],
                  )
                : state.messages.isEmpty
                    ? AiEmptyState(
                        onExample: _send,
                      )
                    : ListView.builder(
                        reverse: true,
                        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                        itemCount: state.messages.length,
                        itemBuilder: (ctx, i) {
                          final m = state.messages[state.messages.length - 1 - i];
                          return AiMessageBubble(message: m);
                        },
                      ),
          ),
          if (!aiDenied)
            _InputArea(
              controller: _input,
              streaming: state.streaming,
              onSend: _send,
              onStop: () => ref.read(aiChatProvider.notifier).stop(),
            ),
        ],
      ),
    );
  }
}

class _InputArea extends StatelessWidget {
  const _InputArea({required this.controller, required this.streaming, required this.onSend, required this.onStop});

  final TextEditingController controller;
  final bool streaming;
  final void Function(String) onSend;
  final VoidCallback onStop;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return SafeArea(
      top: false,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(12, 6, 12, 8),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.end,
          children: [
            Expanded(
              child: TextField(
                controller: controller,
                minLines: 1,
                maxLines: 5,
                keyboardType: TextInputType.multiline,
                textInputAction: TextInputAction.newline,
                style: const TextStyle(fontSize: 14, height: 1.5),
                decoration: InputDecoration(
                  hintText: '基于你的笔记提问…',
                  hintStyle: TextStyle(fontSize: 13, color: scheme.onSurfaceVariant),
                  contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
                  filled: true,
                  fillColor: scheme.surfaceContainerLowest,
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(999), borderSide: BorderSide.none),
                  enabledBorder: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(999),
                      borderSide: BorderSide(color: scheme.outline.withValues(alpha: 0.3))),
                  // 聚焦不加蓝：常驻胶囊描边不变色，焦点表达交给光标
                  focusedBorder: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(999),
                      borderSide: BorderSide(color: scheme.outline.withValues(alpha: 0.3))),
                ),
              ),
            ),
            const SizedBox(width: 8),
            streaming
                ? IconButton.filled(
                    tooltip: '停止生成',
                    onPressed: onStop,
                    style: IconButton.styleFrom(backgroundColor: scheme.primary, foregroundColor: scheme.onPrimary),
                    icon: const Icon(Icons.close, size: 20),
                  )
                : ValueListenableBuilder<TextEditingValue>(
                    valueListenable: controller,
                    builder: (ctx, v, _) => IconButton.filled(
                      tooltip: '发送',
                      onPressed: v.text.trim().isEmpty ? null : () => onSend(v.text),
                      style: IconButton.styleFrom(
                        backgroundColor: scheme.primary,
                        disabledBackgroundColor: scheme.surfaceContainer,
                        foregroundColor: scheme.onPrimary,
                      ),
                      icon: const Icon(Icons.send_rounded, size: 19),
                    ),
                  ),
          ],
        ),
      ),
    );
  }
}