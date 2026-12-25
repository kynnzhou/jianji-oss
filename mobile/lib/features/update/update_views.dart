import 'package:material_ui/material_ui.dart';

import 'update_check.dart';
import '../../core/theme.dart';

/// 安卓升级前确认与恢复边界（Round63，设计稿 round59-update-safety.html）。
const List<String> kAndroidUpgradeSafetyPoints = [
  '覆盖安装会保留当前登录态与未同步草稿，但应用内不提供自动降级回滚。',
  '建议升级前先下拉同步一次全部笔记，并在「设置」中导出一份 ZIP 备份留存。',
  '如新版本出现异常，可卸载后安装历史版本 APK 并重新登录同步。',
];

/// 安卓升级下载/安装阶段进度视图（自 update_dialog.dart 拆分，遵守单文件 300 行上限）。
class UpdateProgressView extends StatelessWidget {
  const UpdateProgressView({
    super.key,
    required this.stage,
    required this.progress,
    required this.done,
    required this.error,
  });

  final String stage;
  final double? progress;
  final bool done;
  final String? error;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final doneNode = stage.startsWith('✓') || done;
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(stage,
            style: TextStyle(
                fontWeight: FontWeight.w700,
                color: doneNode ? scheme.primary : null)),
        const SizedBox(height: 10),
        if (progress != null)
          LinearProgressIndicator(value: progress, minHeight: doneNode ? 6 : null)
        else
          const LinearProgressIndicator(),
        if (progress != null && !done) ...[
          const SizedBox(height: 6),
          Text('${(progress! * 100).toStringAsFixed(0)}%',
              style: const TextStyle(fontSize: 12)),
        ],
        if (done) ...[
          const SizedBox(height: 6),
          Text('安装包已就绪并通过校验',
              style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant)),
        ],
        if (error != null) ...[
          const SizedBox(height: 8),
          Text(error!, style: TextStyle(fontSize: 12, color: scheme.error)),
        ],
      ],
    );
  }
}

/// 安卓发现新版本时的更新详情、升级前安全提示与操作视图。
class UpdateAvailableView extends StatelessWidget {
  const UpdateAvailableView({
    super.key,
    required this.current,
    required this.serverVersion,
    required this.updateAvailable,
    required this.info,
    required this.notesExpanded,
    required this.onToggleNotes,
    required this.installError,
    required this.onInstall,
    required this.autoInstall,
    required this.onAutoInstallChanged,
  });

  final String current;
  final String? serverVersion;
  final bool updateAvailable;
  final UpdateInfo info;
  final bool notesExpanded;
  final VoidCallback onToggleNotes;
  final String? installError;
  final VoidCallback onInstall;
  final bool autoInstall;
  final ValueChanged<bool> onAutoInstallChanged;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    const notesStyle = TextStyle(fontSize: 13, height: 1.5);
    return SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Text(info.latest,
                  style: const TextStyle(
                      fontSize: 22, fontWeight: FontWeight.w700, letterSpacing: .2)),
              const SizedBox(width: 8),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
                decoration: BoxDecoration(
                  color: scheme.primary.withValues(alpha: .10),
                  borderRadius: BorderRadius.circular(999),
                ),
                child: Text('新版本',
                    style: TextStyle(
                        fontSize: JianjiType.caption, fontWeight: FontWeight.w600, color: scheme.primary)),
              ),
            ],
          ),
          if (info.publishedAt != null) ...[
            const SizedBox(height: 3),
            Text('${info.publishedAt} 发布 · 当前 $current',
                style: TextStyle(fontSize: JianjiType.caption, color: scheme.onSurfaceVariant)),
          ],
          if (serverVersion != null &&
              serverVersion!.isNotEmpty &&
              serverVersion != current) ...[
            const SizedBox(height: 2),
            Text('服务器 $serverVersion${updateAvailable ? '（安装本更新后一致）' : ''}',
                style: TextStyle(fontSize: JianjiType.caption, color: scheme.onSurfaceVariant)),
          ],
          if (info.notes.trim().isNotEmpty) ...[
            const SizedBox(height: 10),
            if (notesExpanded)
              ConstrainedBox(
                constraints: const BoxConstraints(maxHeight: 168),
                child: SingleChildScrollView(
                  child: Text(info.notes.trim(), style: notesStyle),
                ),
              )
            else
              Text(info.notes.trim(),
                  style: notesStyle, maxLines: 2, overflow: TextOverflow.ellipsis),
            TextButton(
              onPressed: onToggleNotes,
              style: TextButton.styleFrom(
                padding: const EdgeInsets.symmetric(horizontal: 0, vertical: 2),
                minimumSize: const Size(0, 0),
                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                textStyle: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(notesExpanded ? '收起' : '展开全部说明'),
                  Icon(notesExpanded ? Icons.expand_less : Icons.expand_more, size: 16),
                ],
              ),
            ),
          ],
          if (installError != null) ...[
            const SizedBox(height: 10),
            Text(installError!, style: TextStyle(fontSize: 12, color: scheme.error)),
          ],
          const SizedBox(height: 8),
          Container(
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              color: scheme.surfaceContainerHighest.withValues(alpha: .55),
              borderRadius: BorderRadius.circular(8),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('升级前确认与恢复说明',
                    style: TextStyle(fontSize: JianjiType.caption, fontWeight: FontWeight.w700)),
                const SizedBox(height: 4),
                for (final pt in kAndroidUpgradeSafetyPoints)
                  Padding(
                    padding: const EdgeInsets.only(top: 2),
                    child: Text('• $pt',
                        style: TextStyle(
                            fontSize: JianjiType.caption, height: 1.45, color: scheme.onSurfaceVariant)),
                  ),
              ],
            ),
          ),
          const SizedBox(height: 12),
          FilledButton.icon(
            icon: const Icon(Icons.system_update_alt, size: 18),
            label: const Text('下载并安装'),
            onPressed: onInstall,
          ),
          const SizedBox(height: 6),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            dense: true,
            title: const Text('自动升级', style: TextStyle(fontSize: 14)),
            subtitle: const Text('发现新版本后自动下载并拉起安装（保留一次确认）',
                style: TextStyle(fontSize: JianjiType.caption)),
            value: autoInstall,
            onChanged: onAutoInstallChanged,
          ),
        ],
      ),
    );
  }
}
