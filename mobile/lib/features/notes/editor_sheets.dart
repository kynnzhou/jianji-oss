import 'dart:io';

import 'package:material_ui/material_ui.dart';
import 'package:path_provider/path_provider.dart';
import 'package:share_plus/share_plus.dart';

import '../../core/api_client.dart';
import '../../core/theme.dart';

import 'editor_assist_sheet.dart';
import 'editor_share_sheet.dart';

/// 编辑页「更多操作」与配套 sheet（Round27 批2，design/round27-mobile-features.html）。
/// 2026-11-25 拆分（守单文件 300 行规则）：本文件留三个入口函数、更多操作菜单与导出；
/// 分享 / AI 摘要两个弹层的主体分别在 editor_share_sheet.dart / editor_assist_sheet.dart。

/// 更多操作 bottom sheet：行=图标+操作+一句话说明，触控目标 ≥48dp。
/// 各行动态可用性由调用方按审计 L5（存在性解禁）传入；点击即先关 sheet 再执行回调。
Future<void> showEditorMoreSheet(
  BuildContext context, {
  required bool pinned,
  required bool canServerOps, // 置顶/分享/AI/历史/删除：本地已落库
  required VoidCallback onPin,
  required VoidCallback onShare,
  required VoidCallback onExport,
  required VoidCallback onAssist,
  required VoidCallback onAsk,
  required VoidCallback onHistory,
  required VoidCallback onDelete,
  bool aiAllowed = true, // Round36：按用户 AI 授权——false 时隐藏两行 AI 入口
  bool aiExcluded = false,
  VoidCallback? onToggleAiExclude,
}) {
  final scheme = Theme.of(context).colorScheme;
  final isDark = Theme.of(context).brightness == Brightness.dark;
  final dangerText = isDark ? JianjiTokens.darkDanger : JianjiTokens.dangerText;

  Widget row({
    required IconData icon,
    required String title,
    required String desc,
    required VoidCallback? onTap,
    Color? tint,
    String? stateBadge,
  }) {
    final enabled = onTap != null;
    final color = tint ?? scheme.onSurfaceVariant;
    return InkWell(
      onTap: enabled
          ? () {
              Navigator.of(context).pop();
              onTap();
            }
          : null,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 13),
        child: Row(
          children: [
            Container(
              width: 38,
              height: 38,
              decoration: BoxDecoration(
                color: enabled ? (tint?.withValues(alpha: 0.10) ?? scheme.surfaceContainer) : scheme.surfaceContainer,
                borderRadius: BorderRadius.circular(10),
              ),
              child: Icon(icon, size: 19, color: enabled ? color : scheme.outline),
            ),
            const SizedBox(width: 14),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title,
                      style: TextStyle(
                          fontSize: 14,
                          fontWeight: FontWeight.w600,
                          color: tint ?? (enabled ? scheme.onSurface : scheme.outline))),
                  const SizedBox(height: 2),
                  Text(desc, style: TextStyle(fontSize: JianjiType.caption, color: scheme.onSurfaceVariant)),
                ],
              ),
            ),
            if (stateBadge != null)
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
                decoration: BoxDecoration(
                  color: scheme.primary.withValues(alpha: 0.10),
                  borderRadius: BorderRadius.circular(999),
                ),
                child: Text(stateBadge,
                    style: TextStyle(fontSize: JianjiType.caption, fontWeight: FontWeight.w700, color: scheme.primary)),
              ),
          ],
        ),
      ),
    );
  }

  return showModalBottomSheet<void>(
    context: context,
    showDragHandle: true,
    builder: (ctx) => SafeArea(
      // 七行内容在矮屏（含测试 600dp 视口）超过 sheet 默认高度上限：可滚动防溢出
      child: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
          row(
            icon: Icons.push_pin_outlined,
            title: '置顶',
            desc: '列表中排在最前，不影响时间轴',
            stateBadge: pinned ? '已置顶' : null,
            onTap: canServerOps ? onPin : null,
          ),
          divider(scheme),
          row(
            icon: Icons.share_outlined,
            title: '公开分享',
            desc: '生成只读链接，可复制或分享给其他应用',
            onTap: canServerOps ? onShare : null,
          ),
          row(
            icon: Icons.download_outlined,
            title: '导出 .md',
            desc: '保存到本机或分享给其他应用',
            onTap: onExport,
          ),
          if (aiAllowed)
            row(
              icon: Icons.auto_awesome_outlined,
              title: 'AI 摘要与标签',
              desc: '按需生成，采纳才写入',
              onTap: canServerOps ? onAssist : null,
            ),
          if (aiAllowed)
            row(
              icon: Icons.chat_bubble_outline,
              title: '问这篇笔记',
              desc: '跳转 AI 问答，带上本篇标题作检索锚点',
              onTap: onAsk,
            ),
          if (aiAllowed && onToggleAiExclude != null)
            row(
              icon: Icons.shield_outlined,
              title: aiExcluded ? '恢复参与 AI' : '不参与 AI',
              desc: aiExcluded ? '恢复后 AI 问答、摘要与外部应用可重新读取' : '设为不参与 AI 后，模型与开放接口不会读取本篇',
              stateBadge: aiExcluded ? '已排除' : null,
              onTap: canServerOps ? onToggleAiExclude : null,
            ),
          row(
            icon: Icons.history,
            title: '历史版本',
            desc: '每次保存自动留版，可回滚',
            onTap: canServerOps ? onHistory : null,
          ),
          divider(scheme),
          row(
            icon: Icons.delete_outline,
            title: '删除笔记',
            desc: '进入回收站，30 天内可恢复',
            tint: dangerText,
            onTap: canServerOps ? onDelete : null,
          ),
        ],
        ),
      ),
    ),
  );
}

Widget divider(ColorScheme scheme) => Container(height: 1, margin: const EdgeInsets.symmetric(horizontal: 20), color: scheme.outline.withValues(alpha: 0.14));

/// 公开分享 sheet：状态即开即用（GET share），开关=POST/DELETE，链接={baseUrl}/share.html?t={token}。
Future<void> showShareSheet(BuildContext context, JianjiApi api, String noteId, String title) {
  final messenger = ScaffoldMessenger.of(context);
  return showModalBottomSheet<void>(
    context: context,
    showDragHandle: true,
    isDismissible: false,
    builder: (ctx) {
      return ShareSheetBody(api: api, noteId: noteId, title: title, messenger: messenger);
    },
  );
}

/// AI 摘要与标签 sheet：POST /api/ai/assist → 摘要一行 + 建议 chips（前两个预选，与 Web 同语义）；
/// 采纳=把选中标签并入笔记；插入=摘要以引用行插入正文（Web「把摘要插入正文」同语义）。
Future<void> showAiAssistSheet(
  BuildContext context,
  JianjiApi api,
  String noteId,
  {
    required void Function(List<String> tags) onAdoptTags,
    required void Function(String summary) onInsertSummary,
  }
) {
  return showModalBottomSheet<void>(
    context: context,
    showDragHandle: true,
    isDismissible: false,
    builder: (ctx) => AssistSheetBody(api: api, noteId: noteId, onAdoptTags: onAdoptTags, onInsertSummary: onInsertSummary),
  );
}

/// 导出 .md：写临时文件后拉起系统分享面板（Share sheet），文件名=标题.md。
Future<void> exportNoteMd(String title, String content, {required ScaffoldMessengerState messenger}) async {
  try {
    final dir = await getTemporaryDirectory();
    final safe = title.trim().isEmpty ? '无标题笔记' : title.trim().replaceAll(RegExp(r'[\\/:*?"<>|]'), '_');
    final file = File('${dir.path}/$safe.md');
    await file.writeAsString(content, flush: true);
    await SharePlus.instance.share(ShareParams(files: [XFile(file.path, mimeType: 'text/markdown')], subject: safe));
  } catch (e) {
    messenger.showSnackBar(SnackBar(content: Text('导出失败：$e'), duration: const Duration(seconds: 3)));
  }
}