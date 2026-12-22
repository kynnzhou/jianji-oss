import 'package:material_ui/material_ui.dart';

import '../../core/attachment_open_feedback.dart';
import '../../core/markdown_media.dart';
import '../../core/safe_link.dart';
import '../../core/theme.dart';
import '../auth/auth_controller.dart';
import 'editor_draft.dart';
import 'editor_meta.dart';
import 'editor_search_bar.dart';
import 'editor_widgets.dart';

/// 编辑区纸面容器（自 editor_screen.dart 拆出以守 300 行上限）。
class EditorPaper extends StatelessWidget {
  const EditorPaper({
    super.key,
    required this.draft,
    required this.nav,
    required this.preview,
    required this.isDark,
    required this.isNewNote,
  });

  final EditorDraft draft;
  final EditorNavController nav;
  final bool preview;
  final bool isDark;
  final bool isNewNote;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.fromLTRB(12, 4, 12, 0),
      child: Container(
        decoration: BoxDecoration(
          color: scheme.surfaceContainerLowest,
          borderRadius: BorderRadius.circular(14),
          boxShadow: [
            BoxShadow(color: scheme.shadow.withValues(alpha: 0.04), blurRadius: 14, offset: const Offset(0, 4)),
            BoxShadow(color: scheme.shadow.withValues(alpha: 0.04), blurRadius: 2, offset: const Offset(0, 1)),
          ],
        ),
        padding: const EdgeInsets.fromLTRB(18, 16, 18, 12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            TextField(
              controller: draft.title,
              autofocus: isNewNote,
              onChanged: (_) => draft.scheduleSave(),
              style: const TextStyle(fontSize: 21, fontWeight: FontWeight.w700, height: 1.3),
              decoration: JianjiInputs.bare(hintText: '标题'),
            ),
            EditorMetaLine(draft: draft),
            Container(height: 1, color: scheme.outline.withValues(alpha: 0.14)),
            const SizedBox(height: 12),
            Expanded(
              child: preview
                  ? SingleChildScrollView(
                      controller: nav.scroll,
                      // 自己服务器上的附件链接走应用内打开（带登录态下载 + 提示），不进系统浏览器
                      child: Builder(builder: (context) {
                        final api = apiOf(context);
                        return JianjiMarkdown(
                          // 相对的附件地址由 JianjiMarkdown 统一拼成完整地址（core/attachment_url.dart）
                          data: draft.content.text.trim().isEmpty ? '（空）' : draft.content.text,
                          config: safeMarkdownConfig(context, isDark,
                              api: api, openAttachment: attachmentOpenerFor(context, api)),
                          api: api,
                        );
                      }),
                    )
                  : draft.title.text.isEmpty && draft.content.text.isEmpty && draft.tags.isEmpty
                      ? EditorEmptyTeaching(onTap: () => draft.contentFocus.requestFocus())
                      : TextField(
                          controller: nav.hasNav ? nav.searchBody : draft.content,
                          scrollController: nav.scroll,
                          focusNode: draft.contentFocus,
                          onChanged: draft.onContentChanged,
                          maxLines: null,
                          expands: true,
                          textAlignVertical: TextAlignVertical.top,
                          keyboardType: TextInputType.multiline,
                          style: const TextStyle(fontSize: 15, height: 1.75),
                          decoration: JianjiInputs.bare(hintText: '开始写…（支持 Markdown 与 #标签）'),
                        ),
            ),
            if (!(draft.title.text.isEmpty && draft.content.text.isEmpty && draft.tags.isEmpty))
              EditorTagRow(
                tags: draft.tags,
                tagInput: draft.tagInput,
                onRemove: draft.removeTag,
                onCommit: () => draft.addTag(draft.tagInput.text.trim()),
              ),
          ],
        ),
      ),
    );
  }
}
