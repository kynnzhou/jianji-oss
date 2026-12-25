import 'package:material_ui/material_ui.dart';

/// 编辑工具条（Round36 C 插入分层）：撤销/重做 ｜ 加粗/斜体/行内代码 ｜ 插入面板。
/// 高频三键直留（一步到位），删除线/内链/表格/图片收进「插入」底板；
/// 位于 body 末尾（键盘弹起时贴键盘上沿，真机反馈 2026-10-01）。
class EditorToolbar extends StatelessWidget {
  const EditorToolbar({
    super.key,
    required this.canUndo,
    required this.canRedo,
    required this.onUndo,
    required this.onRedo,
    required this.onWrap,
    required this.onStrike,
    required this.onWikilink,
    required this.onTable,
    required this.uploading,
    required this.onImage,
  });

  final bool canUndo;
  final bool canRedo;
  final VoidCallback onUndo;
  final VoidCallback onRedo;
  final void Function(String before, String after) onWrap;
  final VoidCallback onStrike;
  final VoidCallback onWikilink;
  final VoidCallback onTable;
  final bool uploading;
  final VoidCallback onImage;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final iconColor = scheme.onSurfaceVariant;
    return Material(
      color: scheme.surfaceContainerLowest,
      child: SafeArea(
        top: false,
        child: Container(
          decoration: BoxDecoration(
            border: Border(top: BorderSide(color: scheme.outline.withValues(alpha: 0.14))),
          ),
          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
          child: Row(
            children: [
              _key(
                  color: iconColor,
                  child: Icon(Icons.undo, size: 18,
                      color: canUndo ? iconColor : iconColor.withValues(alpha: .3)),
                  tooltip: '撤销', onTap: canUndo ? onUndo : null),
              _key(
                  color: iconColor,
                  child: Icon(Icons.redo, size: 18,
                      color: canRedo ? iconColor : iconColor.withValues(alpha: .3)),
                  tooltip: '重做', onTap: canRedo ? onRedo : null),
              _sep(scheme),
              _key(color: iconColor, label: 'B', tooltip: '加粗', onTap: () => onWrap('**', '**')),
              _key(
                  color: iconColor,
                  label: 'I',
                  tooltip: '斜体',
                  onTap: () => onWrap('*', '*'),
                  style: const TextStyle(fontStyle: FontStyle.italic, fontWeight: FontWeight.w700)),
              _key(
                  color: iconColor,
                  label: '</>',
                  tooltip: '行内代码',
                  onTap: () => onWrap('`', '`'),
                  style: const TextStyle(fontFamily: 'monospace', fontSize: 12, fontWeight: FontWeight.w500)),
              _sep(scheme),
              _key(
                  color: iconColor,
                  flex: 3,
                  child: Row(mainAxisSize: MainAxisSize.min, children: [
                    Icon(Icons.add_circle_outline, size: 17, color: scheme.primary),
                    const SizedBox(width: 4),
                    Text('插入', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: scheme.primary)),
                  ]),
                  tooltip: '插入删除线、内链、表格或图片',
                  onTap: () => _insertSheet(context)),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _insertSheet(BuildContext context) async {
    final action = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      builder: (ctx) => SafeArea(
        child: ListView(
          shrinkWrap: true,
          children: [
            ListTile(
              leading: const Icon(Icons.format_strikethrough),
              title: const Text('删除线'),
              subtitle: const Text('突出一段不再成立的内容'),
              onTap: () => Navigator.pop(ctx, 'strike'),
            ),
            ListTile(
              leading: const Icon(Icons.link),
              title: const Text('笔记内链'),
              subtitle: const Text('插入 [[笔记标题]]，连接相关笔记'),
              onTap: () => Navigator.pop(ctx, 'wikilink'),
            ),
            ListTile(
              leading: const Icon(Icons.grid_on),
              title: const Text('表格'),
              subtitle: const Text('插入两列表格模板'),
              onTap: () => Navigator.pop(ctx, 'table'),
            ),
            ListTile(
              leading: uploading
                  ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.image_outlined),
              title: const Text('图片'),
              subtitle: const Text('从相册选择或拍照'),
              onTap: uploading ? null : () => Navigator.pop(ctx, 'image'),
            ),
          ],
        ),
      ),
    );
    switch (action) {
      case 'strike':
        onStrike();
      case 'wikilink':
        onWikilink();
      case 'table':
        onTable();
      case 'image':
        onImage();
    }
  }

  static Widget _key({int flex = 2, Widget? child, String? label, TextStyle? style, required String tooltip, VoidCallback? onTap, required Color color}) {
    return Expanded(
      flex: flex,
      child: Tooltip(
        message: tooltip,
        child: InkWell(
          borderRadius: BorderRadius.circular(10),
          onTap: onTap,
          child: SizedBox(
            height: 44,
            child: Center(
              child: child ??
                  Text(label!,
                      style: TextStyle(fontSize: 13, color: color).merge(style)),
            ),
          ),
        ),
      ),
    );
  }

  static Widget _sep(ColorScheme scheme) => Container(
      width: 1, height: 22, margin: const EdgeInsets.symmetric(horizontal: 3),
      color: scheme.outline.withValues(alpha: 0.14));
}
