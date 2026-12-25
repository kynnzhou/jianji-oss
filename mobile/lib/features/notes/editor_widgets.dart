import 'package:material_ui/material_ui.dart';

import '../../core/theme.dart';

/// 编辑器轻组件（Round36 C 第一批自 editor_screen 拆出）：
/// 编辑/预览分段切换、新建教学空态、标签行。
class EditorModeSwitch extends StatelessWidget {
  const EditorModeSwitch({super.key, required this.preview, required this.onChanged});

  final bool preview;
  final ValueChanged<bool> onChanged;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    Widget seg(String label, bool active, VoidCallback onTap) {
      return Expanded(
        child: GestureDetector(
          onTap: onTap,
          behavior: HitTestBehavior.opaque,
          child: AnimatedContainer(
            duration: const Duration(milliseconds: 180),
            curve: Curves.easeOut,
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 4),
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: active ? scheme.surfaceContainerLowest : Colors.transparent,
              borderRadius: BorderRadius.circular(7),
              boxShadow: active
                  ? [BoxShadow(color: scheme.shadow.withValues(alpha: 0.09), blurRadius: 3, offset: const Offset(0, 1))]
                  : const [],
            ),
            child: Text(label,
                style: TextStyle(
                    fontSize: 12,
                    fontWeight: active ? FontWeight.w600 : FontWeight.w400,
                    color: active ? scheme.onSurface : scheme.onSurfaceVariant)),
          ),
        ),
      );
    }

    return Container(
      width: 148,
      padding: const EdgeInsets.all(2),
      decoration: BoxDecoration(
        color: scheme.surfaceContainer,
        borderRadius: BorderRadius.circular(9),
      ),
      child: Row(
        children: [
          seg('编辑', !preview, () { if (preview) onChanged(false); }),
          seg('预览', preview, () { if (!preview) onChanged(true); }),
        ],
      ),
    );
  }
}

/// 新建笔记教学空态（v3 稿：教学式而非「暂无内容」；点正文区即聚焦输入）。
/// SingleChildScrollView 兜底矮屏（平板 8:10 之类小高度视口不溢出）。
class EditorEmptyTeaching extends StatelessWidget {
  const EditorEmptyTeaching({super.key, required this.onTap});

  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return GestureDetector(
      onTap: onTap,
      behavior: HitTestBehavior.opaque,
      child: LayoutBuilder(
        builder: (context, constraints) => SingleChildScrollView(
          physics: const ClampingScrollPhysics(),
          child: ConstrainedBox(
            constraints: BoxConstraints(minHeight: constraints.maxHeight),
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Icon(Icons.edit_outlined, size: 44, color: scheme.onSurfaceVariant.withValues(alpha: 0.55)),
                const SizedBox(height: 14),
                Text('从这里开始写', style: TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: scheme.onSurface)),
                const SizedBox(height: 6),
                Text('正文支持 Markdown 语法，\n标题写在上面输入框；\n工具条可加粗、插图。',
                    textAlign: TextAlign.center,
                    style: TextStyle(fontSize: 13, height: 1.8, color: scheme.onSurfaceVariant)),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// 标签行：chips + 行内输入（回车确认）。
class EditorTagRow extends StatelessWidget {
  const EditorTagRow({
    super.key,
    required this.tags,
    required this.tagInput,
    required this.focusNode,
    required this.compact,
    required this.onRemove,
    required this.onCommit,
  });

  final List<String> tags;
  final TextEditingController tagInput;
  final FocusNode focusNode;
  final bool compact;
  final void Function(String tag) onRemove;
  final VoidCallback onCommit;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Container(
      decoration: BoxDecoration(
        border: Border(top: BorderSide(color: scheme.outline.withValues(alpha: 0.14))),
      ),
      margin: EdgeInsets.only(top: compact ? 2 : 10),
      padding: EdgeInsets.only(top: compact ? 2 : 10),
      child: Wrap(
        spacing: 6,
        runSpacing: 6,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          if (!compact) for (final t in tags)
            Container(
              padding: const EdgeInsets.fromLTRB(10, 4, 6, 4),
              decoration: BoxDecoration(
                color: scheme.surfaceContainer,
                borderRadius: BorderRadius.circular(999),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Flexible(child: Text(t, maxLines: 1, overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant))),
                  const SizedBox(width: 2),
                  InkWell(
                    borderRadius: BorderRadius.circular(999),
                    onTap: () => onRemove(t),
                    child: Padding(
                      padding: const EdgeInsets.all(2),
                      child: Icon(Icons.close, size: 12, color: scheme.onSurfaceVariant),
                    ),
                  ),
                ],
              ),
            ),
          SizedBox(
            key: const ValueKey('tag-input'),
            width: compact ? double.infinity : 120,
            child: TextField(
              controller: tagInput,
              focusNode: focusNode,
              onSubmitted: (_) => onCommit(),
              style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant),
              decoration: JianjiInputs.bare(
                hintText: '添加标签，回车确认',
                contentPadding: compact ? EdgeInsets.zero : null,
                hintStyle: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// 未取到原文时不挂载任何写入入口（包括工具栏、附件及更多菜单）。
class EditorLoadView extends StatelessWidget {
  const EditorLoadView({super.key, required this.failed, required this.onRetry, this.onClose});

  final bool failed;
  final VoidCallback onRetry;
  final VoidCallback? onClose;

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(
          automaticallyImplyLeading: false,
          leading: onClose == null ? IconButton(
            tooltip: '返回', icon: const Icon(Icons.chevron_left), onPressed: () => Navigator.pop(context),
          ) : null,
          actions: [
            if (onClose != null) IconButton(tooltip: '关闭', icon: const Icon(Icons.close), onPressed: onClose),
          ],
        ),
        body: Center(
          child: failed
              ? Column(mainAxisSize: MainAxisSize.min, children: [
                  const Text('未能加载笔记原文'),
                  TextButton(onPressed: onRetry, child: const Text('重新获取')),
                ])
              : const CircularProgressIndicator(),
        ),
      );
}
