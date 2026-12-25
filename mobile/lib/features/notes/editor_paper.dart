import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

import '../../core/attachment_open_feedback.dart';
import '../../core/editor_layout.dart';
import '../../core/markdown_media.dart';
import '../../core/safe_link.dart';
import '../../core/theme.dart';
import '../../sync/sync_engine.dart';
import '../auth/auth_controller.dart';
import 'editor_draft.dart';
import 'editor_meta.dart';
import 'editor_search_bar.dart';
import 'editor_widgets.dart';

class EditorPaper extends StatefulWidget {
  const EditorPaper({
    super.key,
    required this.draft,
    required this.nav,
    required this.status,
    required this.keyboard,
    required this.preview,
    required this.isDark,
    required this.isNewNote,
  });

  final EditorDraft draft;
  final EditorNavController nav;
  final SyncStatus status;
  final bool keyboard;
  final bool preview;
  final bool isDark;
  final bool isNewNote;

  @override
  State<EditorPaper> createState() => _EditorPaperState();
}

class _EditorPaperState extends State<EditorPaper> {
  final _title = FocusNode();
  final _tag = FocusNode();
  EditorDraft get draft => widget.draft;
  bool get _empty => draft.title.text.isEmpty && draft.content.text.isEmpty && draft.tags.isEmpty;

  @override
  void dispose() {
    _title.dispose();
    _tag.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: Listenable.merge([_title, _tag, draft.contentFocus]),
    builder: (_, _) => LayoutBuilder(
      builder: (context, box) {
        final scale = MediaQuery.textScalerOf(context).scale(16) / 16;
        final mode = editorLayout(
          height: box.maxHeight,
          scale: scale,
          keyboard: widget.keyboard,
          editingHeader: _title.hasFocus,
          editingTag: _tag.hasFocus,
        );
        final compact = mode != EditorLayout.full;
        final writing = mode == EditorLayout.writing;
        final height = math.max(box.maxHeight, compact ? 24 + 40 * scale : fullPaperHeight(scale));
        final scheme = Theme.of(context).colorScheme;
        return SingleChildScrollView(
          primary: false,
          child: SizedBox(
            height: height,
            child: Container(
              margin: const EdgeInsets.fromLTRB(12, 4, 12, 0),
              decoration: BoxDecoration(
                color: scheme.surfaceContainerLowest,
                borderRadius: BorderRadius.circular(14),
                border: Border.all(color: scheme.outlineVariant),
                boxShadow: [
                  BoxShadow(
                    color: scheme.shadow.withValues(alpha: 0.04),
                    blurRadius: 14,
                    offset: const Offset(0, 4),
                  ),
                ],
              ),
              padding: compact
                  ? const EdgeInsets.fromLTRB(12, 5, 12, 3)
                  : const EdgeInsets.fromLTRB(20, 18, 20, 14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Visibility(visible: !writing, maintainState: true, child: _heading(compact)),
                  if (!compact || writing)
                    EditorMetaLine(
                      draft: draft,
                      status: widget.status,
                      compact: compact,
                      issuesOnly: writing,
                    ),
                  if (!writing) ...[
                    if (compact)
                      Divider(height: 10, color: scheme.outlineVariant)
                    else ...[
                      Container(height: 1, color: scheme.outline.withValues(alpha: 0.14)),
                      const SizedBox(height: 12),
                    ],
                  ],
                  Expanded(
                    key: const ValueKey('writing-area'),
                    child: LayoutBuilder(
                      builder: (context, remaining) {
                        // 先为一行正文和主题的上下内边距留位；标签换行只在自己的区域内滚动。
                        final tagBudget = compact
                            ? remaining.maxHeight
                            : math.max(0.0, remaining.maxHeight - 28 - 30 * scale);
                        return Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            Expanded(child: _body(compact)),
                            if (_tag.hasFocus || (!compact && (!_empty || draft.tagInput.text.isNotEmpty)))
                              _tags(compact, tagBudget),
                          ],
                        );
                      },
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    ),
  );

  Widget _tags(bool compact, double budget) => ConstrainedBox(
    constraints: BoxConstraints(maxHeight: budget),
    child: SingleChildScrollView(
      primary: false,
      child: EditorTagRow(
        tags: draft.tags,
        tagInput: draft.tagInput,
        focusNode: _tag,
        compact: compact,
        onRemove: draft.removeTag,
        onCommit: () => draft.addTag(draft.tagInput.text.trim()),
      ),
    ),
  );

  Widget _heading(bool compact) => LayoutBuilder(
    builder: (_, box) => Row(
      children: [
        Expanded(
          child: TextField(
            controller: draft.title,
            focusNode: _title,
            autofocus: widget.isNewNote,
            onChanged: (_) => draft.scheduleSave(),
            style: compact ? JianjiType.label : JianjiType.display,
            decoration: JianjiInputs.bare(hintText: '标题', contentPadding: compact ? EdgeInsets.zero : null),
          ),
        ),
        if (compact) ...[
          const SizedBox(width: 6),
          ConstrainedBox(
            constraints: BoxConstraints(maxWidth: box.maxWidth * .78),
            child: EditorMetaLine(draft: draft, status: widget.status, compact: true),
          ),
        ],
      ],
    ),
  );

  Widget _body(bool compact) {
    if (widget.preview) {
      final api = apiOf(context);
      return SingleChildScrollView(
        controller: widget.nav.scroll,
        child: JianjiMarkdown(
          data: draft.content.text.trim().isEmpty ? '（空）' : draft.content.text,
          config: safeMarkdownConfig(
            context,
            widget.isDark,
            api: api,
            openAttachment: attachmentOpenerFor(context, api),
          ),
          api: api,
        ),
      );
    }
    // 教学页只覆盖空白正文；点击时输入框已挂载，清空最后一字也不打断输入法。
    final teaching = !compact && _empty && !draft.contentFocus.hasFocus;
    return Stack(
      fit: StackFit.expand,
      children: [
        Offstage(
          offstage: teaching,
          child: TextField(
            controller: draft.content,
            scrollController: widget.nav.scroll,
            focusNode: draft.contentFocus,
            onChanged: draft.onContentChanged,
            maxLines: null,
            expands: true,
            textAlignVertical: TextAlignVertical.top,
            keyboardType: TextInputType.multiline,
            style: compact ? JianjiType.reading.copyWith(height: 1.55) : JianjiType.reading,
            decoration: JianjiInputs.bare(
              hintText: compact ? '开始写…' : '开始写…（支持 Markdown 与 #标签）',
              contentPadding: compact ? EdgeInsets.zero : null,
            ),
          ),
        ),
        if (teaching) EditorEmptyTeaching(onTap: draft.contentFocus.requestFocus),
      ],
    );
  }
}
