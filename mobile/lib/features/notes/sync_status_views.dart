/// Round30 A2：同步状态视图——顶栏四态图标 / 离线横幅 / 冲突警示卡。
/// 设计稿 design/round30-android-a2.html A/B 节；数据全部来自既有
/// syncStatusProvider / conflictCountProvider，不新增同步语义。
library;

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../auth/providers.dart';
import '../../sync/sync_engine.dart';
import '../sync/sync_panel.dart';
import '../../core/theme.dart';

/// 顶栏同步入口：syncing=旋转 · offline=琥珀云 · conflict=红点+徽标 ·
/// error=红叹号 · 干净=绿点。点开「同步与恢复」面板（入口行为与原 _SyncDot 一致）。
class SyncIndicator extends ConsumerStatefulWidget {
  const SyncIndicator({super.key});

  @override
  ConsumerState<SyncIndicator> createState() => _SyncIndicatorState();
}

class _SyncIndicatorState extends ConsumerState<SyncIndicator>
    with SingleTickerProviderStateMixin {
  late final AnimationController _spin =
      AnimationController(vsync: this, duration: const Duration(milliseconds: 1100));

  @override
  void dispose() {
    _spin.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final status = ref.watch(syncStatusProvider).value ?? const SyncStatus(SyncPhase.idle);
    final conflicts = ref.watch(conflictCountProvider).value ?? 0;

    // 相位切换时启停旋转
    if (status.phase == SyncPhase.syncing) {
      if (!_spin.isAnimating) _spin.repeat();
    } else if (_spin.isAnimating) {
      _spin.stop();
    }

    final accent = scheme.primary;
    final Widget child;
    switch (status.phase) {
      case SyncPhase.syncing:
        child = RotationTransition(
          turns: _spin,
          child: Icon(Icons.sync, size: 20, color: accent),
        );
      case SyncPhase.offline:
        child = const Icon(Icons.cloud_off_outlined, size: 20, color: Color(0xFFB45309));
      case SyncPhase.conflict:
        child = _DotWithBadge(color: scheme.error, count: conflicts > 0 ? conflicts : null);
      case SyncPhase.error:
        child = Icon(Icons.error_outline, size: 20, color: scheme.error);
      default:
        child = Container(width: 10, height: 10, decoration: BoxDecoration(color: const Color(0xFF34C759), shape: BoxShape.circle));
    }

    return Tooltip(
      message: '同步与恢复',
      child: InkWell(
        onTap: () => SyncPanel.show(context),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
          child: Center(widthFactor: 1, child: child),
        ),
      ),
    );
  }
}

class _DotWithBadge extends StatelessWidget {
  const _DotWithBadge({required this.color, this.count});

  final Color color;
  final int? count;

  @override
  Widget build(BuildContext context) {
    return Stack(
      clipBehavior: Clip.none,
      children: [
        Container(width: 10, height: 10, margin: const EdgeInsets.only(top: 3, right: 3), decoration: BoxDecoration(color: color, shape: BoxShape.circle)),
        if (count != null)
          Positioned(
            right: -6,
            top: -4,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 1),
              decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(999)),
              constraints: const BoxConstraints(minWidth: 14),
              child: Text('$count', textAlign: TextAlign.center, style: TextStyle(color: Theme.of(context).colorScheme.onError, fontSize: JianjiType.caption, height: 1.2)),
            ),
          ),
      ],
    );
  }
}

/// 离线且有待同步时显示的可关横幅（会话级：× 后本次会话不再出）。
/// 文案安抚是关键：「改动已存本地」——离线本来就能编辑，不能让用户以为丢了。
class OfflineBanner extends StatelessWidget {
  const OfflineBanner({super.key, required this.onDismiss});

  final VoidCallback onDismiss;

  @override
  Widget build(BuildContext context) {
    final dark = Theme.of(context).brightness == Brightness.dark;
    final bg = dark ? const Color(0xFF332B14) : const Color(0xFFFFF7E8);
    final fg = dark ? const Color(0xFFE8C878) : const Color(0xFF8A5A00);
    final line = dark ? const Color(0xFF4A3D1C) : const Color(0xFFF0E2C8);
    return Material(
      color: bg,
      child: Container(
        decoration: BoxDecoration(
          border: Border(top: BorderSide(color: line), bottom: BorderSide(color: line)),
        ),
        padding: const EdgeInsets.fromLTRB(12, 7, 4, 7),
        child: Row(
          children: [
            Icon(Icons.cloud_off, size: 14, color: fg),
            const SizedBox(width: 8),
            Expanded(child: Text('离线中，改动已存本地，联网后自动同步', style: TextStyle(fontSize: JianjiType.caption, color: fg))),
            IconButton(
              visualDensity: VisualDensity.compact,
              icon: Icon(Icons.close, size: 15, color: fg.withValues(alpha: .7)),
              tooltip: '暂不提示',
              onPressed: onDismiss,
            ),
          ],
        ),
      ),
    );
  }
}

/// 冲突警示卡：置顶在笔记列表上方，不翻面板也能发现冲突；点开同步面板处置。
class ConflictAlertCard extends ConsumerWidget {
  const ConflictAlertCard({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final conflicts = ref.watch(conflictCountProvider).value ?? 0;
    if (conflicts <= 0) return const SizedBox.shrink();
    final scheme = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(12, 10, 12, 2),
      child: Material(
        color: scheme.errorContainer.withValues(alpha: .55),
        borderRadius: BorderRadius.circular(14),
        child: InkWell(
          borderRadius: BorderRadius.circular(14),
          onTap: () => SyncPanel.show(context),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 13, vertical: 10),
            child: Row(
              children: [
                Icon(Icons.warning_amber_rounded, size: 20, color: scheme.error),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text('$conflicts 条冲突待处理', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: scheme.onErrorContainer)),
                    const SizedBox(height: 1),
                    Text('本机草稿已保留，点击逐条处置', style: TextStyle(fontSize: JianjiType.caption, color: scheme.onErrorContainer.withValues(alpha: .8))),
                  ]),
                ),
                Icon(Icons.chevron_right, size: 18, color: scheme.onErrorContainer.withValues(alpha: .7)),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
