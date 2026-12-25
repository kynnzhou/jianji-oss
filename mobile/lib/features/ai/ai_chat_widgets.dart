/// AI 助手页的展示部件（2026-11-25 自 ai_chat_screen.dart 拆出，守单文件 300 行规则）：
/// 空态教学示例、消息气泡（用户 / 助手 / 出错三态）、引用卡、流式光标。
/// 全部由入参驱动，不持有业务状态；点引用卡直达对应笔记的编辑页。
library;

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/attachment_open_feedback.dart';
import '../../core/markdown_media.dart';
import '../../core/safe_link.dart';
import '../../core/theme.dart';
import '../auth/auth_controller.dart';
import '../notes/editor_screen.dart';

import 'ai_chat_controller.dart';

/// 空态教学示例（可点直接发问，见交互稿 §三）。
const aiChatExamples = [
  '帮我总结「工作」笔记本这个月的要点',
  '我写过哪些关于备份的笔记？',
  '把「周会纪要」整理成任务清单',
];

/// 空态=教学示例（交互稿 §三：可点直接发问）。
class AiEmptyState extends ConsumerWidget {
  const AiEmptyState({super.key, required this.onExample});

  final void Function(String) onExample;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final scheme = Theme.of(context).colorScheme;
    return ListView(
      children: [
        SizedBox(
          height: MediaQuery.sizeOf(context).height * 0.42,
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Icon(Icons.smart_toy_outlined, size: 44, color: scheme.onSurfaceVariant),
              const SizedBox(height: 14),
              Text('基于你的笔记提问', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: scheme.onSurface)),
              const SizedBox(height: 6),
              Text('自动检索最相关的笔记片段\n回答逐字流式生成，支持多轮追问',
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 13, height: 1.7, color: scheme.onSurfaceVariant)),
            ],
          ),
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 0),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (final e in aiChatExamples)
                Padding(
                  padding: const EdgeInsets.only(bottom: 8),
                  child: AiExampleChip(text: e, onTap: () => onExample(e)),
                ),
            ],
          ),
        ),
      ],
    );
  }
}

class AiExampleChip extends StatelessWidget {
  const AiExampleChip({super.key, required this.text, required this.onTap});

  final String text;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Material(
      color: scheme.surfaceContainerLowest,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(10),
        side: BorderSide(color: scheme.outline.withValues(alpha: 0.35)),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(10),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          child: Text(text, style: const TextStyle(fontSize: 13, height: 1.5)),
        ),
      ),
    );
  }
}

class AiMessageBubble extends StatelessWidget {
  const AiMessageBubble({super.key, required this.message});

  final AiChatMessage message;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    if (message.role == 'user') {
      return Align(
        alignment: Alignment.centerRight,
        child: Container(
          margin: const EdgeInsets.symmetric(vertical: 6),
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
          constraints: BoxConstraints(maxWidth: MediaQuery.sizeOf(context).width * 0.78),
          decoration: BoxDecoration(
            color: scheme.primary,
            borderRadius: const BorderRadius.only(
              topLeft: Radius.circular(14),
              topRight: Radius.circular(14),
              bottomLeft: Radius.circular(14),
              bottomRight: Radius.circular(4),
            ),
          ),
          child: Text(message.content,
              style: TextStyle(fontSize: 14, height: 1.57, color: scheme.onPrimary)),
        ),
      );
    }
    if (message.role == 'error') {
      final isDark = Theme.of(context).brightness == Brightness.dark;
      final dangerText = isDark ? JianjiTokens.darkDanger : JianjiTokens.dangerText;
      return Container(
        margin: const EdgeInsets.symmetric(vertical: 6),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
        decoration: BoxDecoration(
          color: scheme.error.withValues(alpha: 0.08),
          borderRadius: BorderRadius.circular(10),
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(Icons.warning_amber_rounded, size: 16, color: dangerText),
            const SizedBox(width: 8),
            Expanded(
              child: Text(message.content,
                  style: TextStyle(fontSize: 13, height: 1.6, color: dangerText)),
            ),
          ],
        ),
      );
    }
    return Align(
      alignment: Alignment.centerLeft,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (message.sources.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: AiSourceChips(sources: message.sources),
            ),
          Container(
            margin: const EdgeInsets.symmetric(vertical: 6),
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
            constraints: BoxConstraints(maxWidth: MediaQuery.sizeOf(context).width * 0.86),
            decoration: BoxDecoration(
              color: scheme.surfaceContainerLowest,
              borderRadius: const BorderRadius.only(
                topLeft: Radius.circular(4),
                topRight: Radius.circular(14),
                bottomLeft: Radius.circular(14),
                bottomRight: Radius.circular(14),
              ),
              boxShadow: [BoxShadow(color: scheme.shadow.withValues(alpha: 0.05), blurRadius: 2, offset: const Offset(0, 1))],
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (message.content.isEmpty && message.streaming)
                  const AiStreamingCaret()
                else
                  // 自己服务器上的附件链接走应用内打开（带登录态下载 + 提示），不进系统浏览器
                  Builder(builder: (context) {
                    final api = apiOf(context);
                    return JianjiMarkdown(
                      data: message.content,
                      config: safeMarkdownConfig(context, Theme.of(context).brightness == Brightness.dark,
                          api: api, openAttachment: attachmentOpenerFor(context, api)),
                      api: api,
                    );
                  }),
                if (message.content.isNotEmpty && message.streaming) ...[
                  const SizedBox(height: 4),
                  const AiStreamingCaret(),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// 引用卡（参考笔记，点击直达编辑页；对齐 Web source-chip）。
class AiSourceChips extends StatelessWidget {
  const AiSourceChips({super.key, required this.sources});

  final List<AiSource> sources;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Wrap(
      spacing: 6,
      runSpacing: 6,
      children: [
        for (final s in sources)
          ActionChip(
            label: Text(s.title.isEmpty ? '笔记' : s.title, style: TextStyle(fontSize: JianjiType.caption, color: scheme.primary)),
            backgroundColor: scheme.primary.withValues(alpha: 0.10),
            side: BorderSide.none,
            visualDensity: VisualDensity.compact,
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(builder: (_) => EditorScreen(noteId: s.id)),
            ),
          ),
      ],
    );
  }
}

/// 流式光标（状态动效：120ms 呼吸，不承载数据）。
class AiStreamingCaret extends StatefulWidget {
  const AiStreamingCaret({super.key});

  @override
  State<AiStreamingCaret> createState() => _AiStreamingCaretState();
}

class _AiStreamingCaretState extends State<AiStreamingCaret> with SingleTickerProviderStateMixin {
  late final AnimationController _c =
      AnimationController(vsync: this, duration: const Duration(milliseconds: 1100))..repeat();

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return FadeTransition(
      opacity: Tween<double>(begin: 1, end: 0).animate(CurvedAnimation(parent: _c, curve: Curves.easeInOut)),
      child: Container(
        width: 2,
        height: 14,
        color: Theme.of(context).colorScheme.primary,
      ),
    );
  }
}