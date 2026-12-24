import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/brand_mark.dart';
import '../../core/logout_warning.dart';
import '../../core/tags.dart';
import '../../data/app_database.dart';
import '../auth/auth_controller.dart';
import '../auth/providers.dart';
import '../settings/settings_screen.dart'; // Round36 复核修正：手机设置回归抽屉（平板 rail 保留常驻入口）
import '../trash/trash_screen.dart';

/// 抽屉内容，可复用：抽屉（persistent=false，选中后 pop）与平板三栏左栏（persistent=true）。
class DrawerBody extends ConsumerWidget {
  const DrawerBody({super.key, this.persistent = false});

  final bool persistent;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final scheme = Theme.of(context).colorScheme;
    final notebooks = ref.watch(notebooksStreamProvider).value ?? const <Notebook>[];
    final tags = ref.watch(tagsCountProvider).value ?? const <String, int>{};
    final curNb = ref.watch(currentNotebookProvider);
    final activeTag = ref.watch(activeTagProvider);
    final user = ref.watch(authControllerProvider);
    final themeMode = ref.watch(themeModeProvider);

    void afterSelect(VoidCallback fn) {
      fn();
      if (!persistent && context.mounted) Navigator.of(context).pop();
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 8),
          child: Row(
            children: [
              const BrandMark(size: 24),
              const SizedBox(width: 8),
              Text('简记', style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: scheme.onSurface)),
            ],
          ),
        ),
        Expanded(
          child: ListView(
            padding: EdgeInsets.zero,
            children: [
              ListTile(
                leading: const Icon(Icons.book_outlined),
                title: const Text('全部笔记'),
                selected: curNb == null && activeTag == null,
                onTap: () => afterSelect(() {
                  ref.read(currentNotebookProvider.notifier).select(null);
                  ref.read(activeTagProvider.notifier).select(null);
                }),
              ),
              _SectionTitle('笔记本', action: IconButton(
                tooltip: '新建笔记本', icon: const Icon(Icons.add, size: 18),
                onPressed: () => _newNotebook(context, ref),
              )),
              for (final nb in notebooks)
                ListTile(
                  leading: const Icon(Icons.folder_outlined),
                  title: Text(nb.name, maxLines: 1, overflow: TextOverflow.ellipsis),
                  selected: curNb == nb.id,
                  onTap: () => afterSelect(() {
                    ref.read(currentNotebookProvider.notifier).select(nb.id);
                    ref.read(activeTagProvider.notifier).select(null);
                  }),
                  trailing: PopupMenuButton<String>(
                    tooltip: '笔记本操作',
                    onSelected: (v) => v == 'rename'
                        ? _renameNotebook(context, ref, nb)
                        : _deleteNotebook(context, ref, nb),
                    itemBuilder: (_) => const [
                      PopupMenuItem(value: 'rename', child: Text('重命名')),
                      PopupMenuItem(value: 'delete', child: Text('删除')),
                    ],
                  ),
                ),
              const _SectionTitle('库'),
              ListTile(
                leading: const Icon(Icons.delete_outline),
                title: const Text('回收站'),
                onTap: () {
                  if (persistent) {
                    Navigator.of(context).push(MaterialPageRoute(builder: (_) => const TrashScreen()));
                  } else {
                    Navigator.of(context)
                      ..pop()
                      ..push(MaterialPageRoute(builder: (_) => const TrashScreen()));
                  }
                },
              ),
              const _SectionTitle('标签'),
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
                child: Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: [
                    for (final e in tags.entries)
                      _TagChip(
                        tag: e.key,
                        count: e.value,
                        selected: activeTag == e.key,
                        onTap: () => afterSelect(() {
                          ref.read(activeTagProvider.notifier).select(activeTag == e.key ? null : e.key);
                          ref.read(currentNotebookProvider.notifier).select(null);
                        }),
                      ),
                    if (tags.isEmpty)
                      Text('暂无标签', style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant)),
                  ],
                ),
              ),
            ],
          ),
        ),
        // Round36 复核修正：设置回归抽屉（1.0.32 实机反馈：手机设置低频，
        // 不占底部黄金位；平板 rail 设置入口保留）
        ListTile(
          leading: const Icon(Icons.settings_outlined),
          title: const Text('设置'),
          onTap: () {
            // 检查更新已迁入设置页（Round27 批4）；此入口不关抽屉，压栈展示
            Navigator.of(context).push(MaterialPageRoute(builder: (_) => const SettingsScreen()));
          },
        ),
        const Divider(height: 1),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
          child: Row(
            children: [
              Expanded(
                child: Text(
                  // Round41：显示名优先，未设置回退登录名
                  user is AuthAuthenticated ? (user.user.displayName?.trim().isNotEmpty == true ? user.user.displayName! : user.user.name) : '',
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontWeight: FontWeight.w600),
                ),
              ),
              IconButton(
                tooltip: '外观：跟随系统 / 浅色 / 深色',
                icon: Icon(_themeIcon(themeMode)),
                onPressed: () {
                  final next = ThemeMode.values[(themeMode.index + 1) % ThemeMode.values.length];
                  ref.read(themeModeProvider.notifier).set(next);
                },
              ),
              IconButton(
                tooltip: '退出登录',
                icon: const Icon(Icons.logout),
                onPressed: () => _logout(context, ref),
              ),
            ],
          ),
        ),
      ],
    );
  }

  /// R6 审计 P1：登出必须先确认——镜像库登出即清，未推送的离线改动与冲突副本会
  /// 不可逆丢失（红线9 误触低成本 / 红线10 失败与数量可见）。确认后登出流程内部
  /// 仍会尽力推送一次，仍失败的按弹窗文案如实告知丢失。
  Future<void> _logout(BuildContext context, WidgetRef ref) async {
    final (pending, conflicts) = await ref.read(syncEngineProvider).pendingAndConflictCounts();
    // 这句话只在一处定义（core/logout_warning.dart）——「切换到另一台服务器」同样要登出，用的是同一句
    final warning = unsyncedWarning(pending, conflicts, action: '退出');
    final detail = warning.isEmpty ? '退出前会先尝试上传未同步的改动。' : warning;
    if (!context.mounted) return;
    final scheme = Theme.of(context).colorScheme;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('退出登录？'),
        content: Text(detail),
        actions: [
          TextButton(onPressed: () => Navigator.of(ctx).pop(false), child: const Text('取消')),
          FilledButton(
            style: FilledButton.styleFrom(
              backgroundColor: scheme.error,
              foregroundColor: scheme.onError,
            ),
            onPressed: () => Navigator.of(ctx).pop(true),
            child: const Text('退出'),
          ),
        ],
      ),
    );
    if (ok == true) await ref.read(authControllerProvider.notifier).logout();
  }

  Future<void> _newNotebook(BuildContext context, WidgetRef ref) async {
    final name = await _promptText(context, '新建笔记本', '笔记本名称');
    if (name != null && name.trim().isNotEmpty) {
      await ref.read(syncEngineProvider).upsertNotebookLocal(id: randomHexId(), name: name.trim());
    }
  }

  Future<void> _renameNotebook(BuildContext context, WidgetRef ref, Notebook nb) async {
    final name = await _promptText(context, '重命名笔记本', '笔记本名称', initial: nb.name);
    if (name != null && name.trim().isNotEmpty) {
      await ref.read(syncEngineProvider).renameNotebookLocal(nb.id, name.trim());
    }
  }

  Future<void> _deleteNotebook(BuildContext context, WidgetRef ref, Notebook nb) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('删除笔记本「${nb.name}」'),
        content: const Text('其下笔记将一并移入回收站（30 天内可恢复）。确定删除？'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('取消')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('删除')),
        ],
      ),
    );
    if (ok == true) {
      await ref.read(syncEngineProvider).deleteNotebookLocal(nb.id);
      if (ref.read(currentNotebookProvider) == nb.id) {
        ref.read(currentNotebookProvider.notifier).select(null);
      }
    }
  }
}

/// 抽屉外壳（窄屏）。
class JianjiDrawer extends StatelessWidget {
  const JianjiDrawer({super.key});

  @override
  Widget build(BuildContext context) => const Drawer(child: SafeArea(child: DrawerBody()));
}

class _SectionTitle extends StatelessWidget {
  const _SectionTitle(this.title, {this.action});

  final String title;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 14, 8, 4),
      child: Row(
        children: [
          Expanded(
            child: Text(title.toUpperCase(),
                style: TextStyle(fontSize: 11, fontWeight: FontWeight.w700, letterSpacing: .06, color: scheme.onSurfaceVariant)),
          ),
          ?action,
        ],
      ),
    );
  }
}

class _TagChip extends StatelessWidget {
  const _TagChip({required this.tag, required this.count, required this.selected, required this.onTap});

  final String tag;
  final int count;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final color = Color(0xFF000000 | tagColor(tag));
    return InkWell(
      borderRadius: BorderRadius.circular(12),
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
        decoration: BoxDecoration(
          color: selected ? color.withValues(alpha: 0.16) : null,
          borderRadius: BorderRadius.circular(12),
          border: Border.all(color: selected ? color : Colors.black12),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(width: 7, height: 7, decoration: BoxDecoration(color: color, shape: BoxShape.circle)),
            const SizedBox(width: 5),
            Text('$tag · $count', style: const TextStyle(fontSize: 12)),
          ],
        ),
      ),
    );
  }
}

IconData _themeIcon(ThemeMode m) => switch (m) {
      ThemeMode.system => Icons.brightness_auto_outlined,
      ThemeMode.light => Icons.light_mode_outlined,
      ThemeMode.dark => Icons.dark_mode_outlined,
    };

Future<String?> _promptText(BuildContext context, String title, String hint, {String? initial}) async {
  final ctrl = TextEditingController(text: initial ?? '');
  return showDialog<String>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: Text(title),
      content: TextField(controller: ctrl, autofocus: true, decoration: InputDecoration(hintText: hint)),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('取消')),
        FilledButton(onPressed: () => Navigator.pop(ctx, ctrl.text), child: const Text('确定')),
      ],
    ),
  );
}
