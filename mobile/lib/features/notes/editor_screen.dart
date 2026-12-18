import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:markdown_widget/markdown_widget.dart';

import '../../core/api_client.dart';
import '../../core/safe_link.dart';
import '../../core/theme.dart';
import '../../sync/sync_engine.dart';
import '../auth/auth_controller.dart';
import '../auth/providers.dart';
import '../revisions/revisions_screen.dart';
import 'editor_draft.dart';
import 'editor_meta.dart';
import 'editor_ops.dart';
import 'editor_sheets.dart';
import 'editor_toolbar.dart';
import 'editor_widgets.dart';
import 'sync_status_views.dart';

class EditorScreen extends ConsumerStatefulWidget {
  const EditorScreen({super.key, this.noteId, this.onCreated, this.embedded = false, this.onClose});

  final String? noteId; // null = 新建
  final ValueChanged<String>? onCreated;
  final bool embedded; // 平板双栏右侧常驻（无返回按钮）
  final VoidCallback? onClose;

  @override
  ConsumerState<EditorScreen> createState() => _EditorScreenState();
}

class _EditorScreenState extends ConsumerState<EditorScreen> {
  late final EditorDraft _draft;
  bool _preview = false;
  bool _uploading = false;
  bool _bannerDismissed = false; // 离线横幅会话级关闭（与列表页同语义）

  @override
  void initState() {
    super.initState();
    _draft = EditorDraft(
      engine: ref.read(syncEngineProvider),
      db: ref.read(appDatabaseProvider),
      nbAtOpen: ref.read(currentNotebookProvider),
      existingNoteId: widget.noteId,
      onCreated: widget.onCreated,
      onSaveFailed: () => ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('本机保存失败，请先复制保留内容')),
      ),
    );
    if (!_draft.loaded) _load();
  }

  Future<void> _load() async {
    final loading = _draft.loadExisting();
    if (mounted) setState(() {});
    await loading;
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _draft.dispose();
    super.dispose();
  }

  void _setUploading(bool v) => setState(() => _uploading = v);

  /// 「问这篇」：播种 AI 预填问题并切到 AI Tab（Round36 C：宽屏侧边导航同样可达）。
  void _askThisNote() {
    final t = _draft.title.text.trim().isEmpty ? '无标题笔记' : _draft.title.text.trim();
    ref.read(aiSeedProvider.notifier).plant('帮我梳理《$t》这篇笔记的要点：');
    ref.read(homeTabProvider.notifier).select(1);
  }

  Future<void> _moreSheet() async {
    final me = ref.read(authControllerProvider);
    final aiAllowed = me is AuthAuthenticated && (me.user.aiEnabled || me.user.role == 'admin');
    await showEditorMoreSheet(
      context,
      pinned: _draft.pinned,
      aiExcluded: _draft.aiExcluded,
      canServerOps: _draft.loaded && _draft.noteExistsLocally, // 服务端操作按存在性解禁（审计 L5）
      aiAllowed: aiAllowed,
      onToggleAiExclude: () async {
        final messenger = ScaffoldMessenger.of(context);
        final to = !_draft.aiExcluded;
        try {
          await ref.read(syncEngineProvider).toggleAiExcluded(_draft.noteId, to);
          if (!mounted) return;
          setState(() => _draft.aiExcluded = to);
          messenger.showSnackBar(SnackBar(
              content: Text(to ? '已设为「不参与 AI」' : '已恢复参与 AI'),
              duration: const Duration(seconds: 2)));
        } on ApiFailure catch (e) {
          if (!mounted) return;
          messenger.showSnackBar(SnackBar(content: Text('设置失败：${e.message}'), duration: const Duration(seconds: 3)));
        }
      },
      onPin: () async {
        final messenger = ScaffoldMessenger.of(context);
        final to = !_draft.pinned;
        try {
          await ref.read(syncEngineProvider).togglePin(_draft.noteId, to);
          if (!mounted) return;
          setState(() => _draft.pinned = to);
          messenger.showSnackBar(SnackBar(
              content: Text(to ? '已置顶' : '已取消置顶'),
              duration: const Duration(seconds: 2)));
        } on ApiFailure catch (e) {
          if (!mounted) return;
          messenger.showSnackBar(SnackBar(content: Text('置顶失败：${e.message}'), duration: const Duration(seconds: 3)));
        }
      },
      onShare: () {
        showShareSheet(context, ref.read(authRepositoryProvider).api, _draft.noteId, _draft.title.text);
      },
      onExport: () {
        final messenger = ScaffoldMessenger.of(context);
        exportNoteMd(_draft.title.text, _draft.content.text, messenger: messenger);
      },
      onAssist: () {
        showAiAssistSheet(
          context,
          ref.read(authRepositoryProvider).api,
          _draft.noteId,
          onAdoptTags: (tags) {
            var added = 0;
            for (final t in tags) {
              if (!_draft.tags.contains(t)) {
                _draft.tags.add(t);
                added++;
              }
            }
            if (added > 0) {
              _draft.scheduleSave();
              _draft.touchUndo();
            }
            ScaffoldMessenger.of(context)
                .showSnackBar(SnackBar(content: Text(added > 0 ? '已采纳 $added 个标签' : '没有新增标签')));
          },
          onInsertSummary: (summary) {
            _draft.insertAtCursor('> AI 摘要：$summary\n');
            ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('摘要已插入正文')));
          },
        );
      },
      onAsk: _askThisNote,
      onHistory: () => Navigator.of(context).push(MaterialPageRoute(
          builder: (_) => RevisionsScreen(noteId: _draft.noteId, noteTitle: _draft.title.text))),
      onDelete: () => confirmDeleteNote(
        context,
        markDeleted: () => ref.read(syncEngineProvider).markNoteDeleted(_draft.noteId),
        existsLocally: _draft.noteExistsLocally,
        cancelPending: _draft.cancelPending,
        onDone: () {
          if (widget.onClose != null) {
            widget.onClose!();
          } else {
            Navigator.pop(context);
          }
        },
      ),
    );
  }

  /// 预览前把正文里相对附件 url 改写为服务器绝对地址（Android 已放行 cleartext）。
  String _resolveContent() {
    final base = ref.read(authRepositoryProvider).api.baseUrl;
    return _draft.content.text.replaceAll(RegExp(r'\]\((/attachments/[^)]+)\)'), ']($base\$1)');
  }

  @override
  Widget build(BuildContext context) {
    if (!_draft.loaded) {
      return EditorLoadView(
        failed: _draft.phase == DraftPhase.failed,
        onRetry: _load,
        onClose: widget.onClose,
      );
    }
    final scheme = Theme.of(context).colorScheme;
    final status = ref.watch(syncStatusProvider).value ?? SyncStatus(SyncPhase.idle);
    final isDark = Theme.of(context).brightness == Brightness.dark;

    return Scaffold(
      appBar: AppBar(
        automaticallyImplyLeading: false,
        leading: widget.embedded
            ? null
            : IconButton(
                tooltip: '返回',
                icon: const Icon(Icons.chevron_left),
                onPressed: () async {
                  await _draft.save();
                  if (context.mounted && _draft.localSaved.value) Navigator.pop(context);
                },
              ),
        centerTitle: true,
        title: EditorModeSwitch(
          preview: _preview,
          onChanged: (v) => setState(() => _preview = v),
        ),
        actions: [
          IconButton(
            tooltip: '更多操作',
            icon: const Icon(Icons.more_vert),
            onPressed: _draft.loaded ? _moreSheet : null,
          ),
          if (widget.embedded && widget.onClose != null)
            IconButton(tooltip: '关闭', icon: const Icon(Icons.close), onPressed: widget.onClose),
        ],
      ),
      // 工具条放 body 末尾（键盘弹起时贴键盘上沿）；预览态退出
      body: Column(
        children: [
          if (status.phase == SyncPhase.offline && !_bannerDismissed)
            OfflineBanner(onDismiss: () => setState(() => _bannerDismissed = true)),
          Expanded(
            // 标题/正文任一输入都翻转「新建空态」（教学块消失、标签行出现），无需整页 setState
            child: AnimatedBuilder(
              animation: Listenable.merge([_draft.title, _draft.content, _draft.version]),
              builder: (context, _) {
                final freshNote = _draft.title.text.isEmpty &&
                    _draft.content.text.isEmpty &&
                    _draft.tags.isEmpty;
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
                          controller: _draft.title,
                          autofocus: widget.noteId == null, // 新建流：键盘弹起、光标落标题
                          onChanged: (_) => _draft.scheduleSave(),
                          style: const TextStyle(fontSize: 21, fontWeight: FontWeight.w700, height: 1.3),
                          // 写作面不继承全局输入框主题的聚焦描边（表单件专属）；
                          // 焦点表达=光标本身，纸面保持干净（用户实机反馈「粗糙」）
                          decoration: JianjiInputs.bare(hintText: '标题'),
                        ),
                        EditorMetaLine(draft: _draft),
                        Container(height: 1, color: scheme.outline.withValues(alpha: 0.14)),
                        const SizedBox(height: 12),
                        Expanded(
                          child: _preview
                              ? SingleChildScrollView(
                                  child: MarkdownBlock(
                                    data: _draft.content.text.trim().isEmpty ? '（空）' : _resolveContent(),
                                    config: safeMarkdownConfig(context, isDark),
                                  ),
                                )
                              : freshNote
                                  ? EditorEmptyTeaching(onTap: () => _draft.contentFocus.requestFocus())
                                  : TextField(
                                      controller: _draft.content,
                                      focusNode: _draft.contentFocus,
                                      onChanged: _draft.onContentChanged,
                                      maxLines: null,
                                      expands: true,
                                      textAlignVertical: TextAlignVertical.top,
                                      keyboardType: TextInputType.multiline,
                                      style: const TextStyle(fontSize: 15, height: 1.75),
                                      // 同标题：纸面无框，焦点=光标（不继承主题聚焦描边）
                                      decoration: JianjiInputs.bare(hintText: '开始写…（支持 Markdown 与 #标签）'),
                                    ),
                        ),
                        if (!freshNote)
                          EditorTagRow(
                            tags: _draft.tags,
                            tagInput: _draft.tagInput,
                            onRemove: _draft.removeTag,
                            onCommit: () => _draft.addTag(_draft.tagInput.text.trim()),
                          ),
                      ],
                    ),
                  ),
                );
              },
            ),
          ),
          if (!_preview)
            AnimatedBuilder(
              animation: _draft.undoVersion,
              builder: (_, _) => EditorToolbar(
                canUndo: _draft.undo.canUndo,
                canRedo: _draft.undo.canRedo,
                onUndo: () => _draft.applyUndo(_draft.undo.undo()),
                onRedo: () => _draft.applyUndo(_draft.undo.redo()),
                onWrap: _draft.wrap,
                onStrike: () => _draft.wrap('~~', '~~'),
                onWikilink: () => _draft.wrap('[[', ']]'),
                onTable: _draft.insertTable,
                uploading: _uploading,
                onImage: () => pickAndUploadImage(
                  context,
                  api: ref.read(authRepositoryProvider).api,
                  draft: _draft,
                  setUploading: _setUploading,
                ),
              ),
            ),
        ],
      ),
    );
  }
}
