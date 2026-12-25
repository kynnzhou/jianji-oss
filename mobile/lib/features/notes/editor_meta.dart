import 'package:material_ui/material_ui.dart';

import '../../core/relative_time.dart';
import '../../core/theme.dart';
import '../../sync/sync_engine.dart';
import '../sync/sync_panel.dart';
import 'editor_draft.dart';

/// 完整纸面、紧凑标题和纯正文态共用保存反馈；本机与同步异常可同时处理。
class EditorMetaLine extends StatelessWidget {
  const EditorMetaLine({
    super.key,
    required this.draft,
    required this.status,
    this.compact = false,
    this.issuesOnly = false,
  });

  final EditorDraft draft;
  final SyncStatus status;
  final bool compact;
  final bool issuesOnly;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final muted = TextStyle(fontSize: JianjiType.caption, color: scheme.onSurfaceVariant);
    final parts = <Widget>[
      if (!compact) Text('更新于 ${draft.updatedAt == 0 ? '刚刚' : relativeTime(draft.updatedAt)}', style: muted),
      if (!issuesOnly || draft.saveFailed) _local(scheme),
      if (!compact || status.hasIssue) _sync(context, scheme),
      if (!compact) Text('${draft.content.text.length} 字', style: muted),
    ];
    if (parts.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: compact ? EdgeInsets.zero : const EdgeInsets.only(top: 5, bottom: 10),
      child: Wrap(
        crossAxisAlignment: WrapCrossAlignment.center,
        runSpacing: 4,
        children: [
          for (var i = 0; i < parts.length; i++) ...[if (i != 0) _dot(scheme), parts[i]],
        ],
      ),
    );
  }

  Widget _local(ColorScheme scheme) {
    final saved = draft.localSaved.value;
    if (draft.saveFailed) {
      return Tooltip(message: '本机保存失败，请先复制保留内容，点按重试', child: _segment('保存失败 · 重试', scheme.error, draft.save));
    }
    return _segment(saved ? '已存本机' : '保存中…', saved ? scheme.successInk : scheme.primary, null);
  }

  Widget _sync(BuildContext context, ColorScheme scheme) {
    final (label, color) = switch (status.phase) {
      SyncPhase.syncing => ('同步中', scheme.primary),
      SyncPhase.offline => ('待同步', scheme.primary),
      SyncPhase.conflict => ('有冲突', scheme.error),
      SyncPhase.error => ('同步失败', scheme.error),
      SyncPhase.idle => ('已同步', scheme.onSurfaceVariant),
    };
    return _segment(label, color, status.hasIssue ? () => SyncPanel.show(context) : null);
  }

  Widget _segment(String label, Color color, VoidCallback? onTap) {
    final text = Text(
      label,
      style: TextStyle(fontSize: JianjiType.caption, fontWeight: FontWeight.w600, color: color),
    );
    if (onTap == null) return text;
    return Semantics(
      button: true,
      liveRegion: true,
      child: InkWell(onTap: onTap, child: text),
    );
  }
}

Widget _dot(ColorScheme scheme) => Container(
  width: 3,
  height: 3,
  margin: const EdgeInsets.symmetric(horizontal: 6),
  decoration: BoxDecoration(color: scheme.onSurfaceVariant.withValues(alpha: 0.7), shape: BoxShape.circle),
);
