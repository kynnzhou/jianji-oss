import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/relative_time.dart';
import '../../core/theme.dart';
import '../../sync/sync_engine.dart';
import '../auth/providers.dart';
import '../sync/sync_panel.dart';
import 'editor_draft.dart';

/// 元信息行（Round36 C 两段保存态）：更新于 X · 本机段 · 同步段 · N 字。
/// 本机段=防抖/落库窗口（保存中… / 已存本机）；同步段=SyncPhase 四态，
/// 冲突/失败可点开「同步与恢复」面板。
class EditorMetaLine extends ConsumerWidget {
  const EditorMetaLine({super.key, required this.draft});

  final EditorDraft draft;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final scheme = Theme.of(context).colorScheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final dangerText = isDark ? JianjiTokens.darkDanger : JianjiTokens.dangerText;
    final ok = isDark ? JianjiTokens.darkOk : JianjiTokens.ok;
    final muted = scheme.onSurfaceVariant;

    return Padding(
      padding: const EdgeInsets.only(top: 5, bottom: 10),
      child: Wrap(
        crossAxisAlignment: WrapCrossAlignment.center,
        runSpacing: 4,
        children: [
          ValueListenableBuilder<int>(
            valueListenable: draft.version,
            builder: (_, _, _) => Text('更新于 ${draft.updatedAt == 0 ? '刚刚' : relativeTime(draft.updatedAt)}',
                style: TextStyle(fontSize: JianjiType.caption, color: muted)),
          ),
          _dot(scheme),
          // 本机段：改动是否已安全落到本机库（与网络无关）
          ValueListenableBuilder<bool>(
            valueListenable: draft.localSaved,
            builder: (_, saved, _) => Text(
              saved ? '已存本机' : '保存中…',
              style: TextStyle(
                  fontSize: JianjiType.caption, fontWeight: FontWeight.w600, color: saved ? ok : scheme.primary),
            ),
          ),
          _dot(scheme),
          // 同步段：与服务器的一致性（冲突/失败可点开面板处置）
          _SyncSegment(dangerText: dangerText, muted: muted),
          _dot(scheme),
          ValueListenableBuilder<TextEditingValue>(
            valueListenable: draft.content,
            builder: (_, v, _) => Text('${v.text.length} 字',
                style: TextStyle(fontSize: JianjiType.caption, color: muted)),
          ),
        ],
      ),
    );
  }
}

class _SyncSegment extends ConsumerWidget {
  const _SyncSegment({required this.dangerText, required this.muted});

  final Color dangerText;
  final Color muted;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final scheme = Theme.of(context).colorScheme;
    final phase = ref.watch(syncStatusProvider).value?.phase ?? SyncPhase.idle;
    final (label, color, tap) = switch (phase) {
      SyncPhase.syncing => ('同步中', scheme.primary, null),
      SyncPhase.offline => ('待同步', scheme.primary, () => SyncPanel.show(context)),
      SyncPhase.conflict => ('有冲突', dangerText, () => SyncPanel.show(context)),
      SyncPhase.error => ('同步失败', dangerText, () => SyncPanel.show(context)),
      SyncPhase.idle => ('已同步', muted, null),
    };
    final text = Text(label,
        style: TextStyle(fontSize: JianjiType.caption, fontWeight: FontWeight.w600, color: color));
    if (tap == null) return text;
    return GestureDetector(onTap: tap, behavior: HitTestBehavior.opaque, child: text);
  }
}

Widget _dot(ColorScheme scheme) => Container(
      width: 3,
      height: 3,
      margin: const EdgeInsets.symmetric(horizontal: 6),
      decoration: BoxDecoration(
        color: scheme.onSurfaceVariant.withValues(alpha: 0.7),
        shape: BoxShape.circle,
      ),
    );
