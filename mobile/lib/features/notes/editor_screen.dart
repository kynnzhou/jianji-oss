import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../sync/sync_engine.dart';
import '../auth/auth_controller.dart';
import '../auth/providers.dart';
import '../revisions/revisions_screen.dart';
import 'editor_draft.dart';
import 'editor_ops.dart';
import 'editor_outline_sheet.dart';
import 'editor_paper.dart';
import 'editor_search_bar.dart';
import 'editor_sheets.dart';
import 'editor_toolbar.dart';
import 'editor_widgets.dart';
import 'sync_status_views.dart';

class EditorScreen extends ConsumerStatefulWidget {
  const EditorScreen({
    super.key,
    this.noteId,
    this.onCreated,
    this.embedded = false,
    this.onClose,
    this.initialSearchQuery,
    this.initialSearchScope,
  });

  final String? noteId; // null = 新建
  final ValueChanged<String>? onCreated;
  final bool embedded; // 平板双栏右侧常驻（无返回按钮）
  final VoidCallback? onClose;
  final String? initialSearchQuery; // Round60：从搜索结果打开时带入查询词
  final String? initialSearchScope; // Round60：来源搜索范围（all/title/body/tag）

  @override
  ConsumerState<EditorScreen> createState() => _EditorScreenState();
}

class _EditorScreenState extends ConsumerState<EditorScreen> {
  late final EditorDraft _draft;
  late final EditorNavController _nav;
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
    _nav = EditorNavController(_draft.content);
    if (!_draft.loaded) {
      _load();
    } else {
      _applyInitialSearch();
    }
  }

  void _applyInitialSearch() {
    _nav.initFromSearch(
      widget.initialSearchQuery,
      widget.initialSearchScope,
      body: _draft.content.text,
      title: _draft.title.text,
      tags: _draft.tags,
    );
  }

  Future<void> _load() async {
    final loading = _draft.loadExisting();
    if (mounted) setState(() {});
    await loading;
    if (mounted) {
      _applyInitialSearch();
      setState(() {});
    }
  }

  Future<void> _openOutline() async {
    final body = _draft.content.text;
    final curLine = _nav.selectedLine ?? lineForOffset(body, _draft.content.selection.baseOffset.clamp(0, body.length));
    final target = await showNoteOutlineSheet(context, body: body, currentLine: curLine);
    if (target != null && mounted) {
      setState(() => _nav.jumpToLine(target));
    }
  }

  @override
  void dispose() {
    _nav.dispose();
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
            tooltip: '章节大纲',
            icon: const Icon(Icons.toc),
            onPressed: _draft.loaded ? _openOutline : null,
          ),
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
          AnimatedBuilder(
            animation: _nav,
            builder: (_, _) => _nav.hasNav
                ? EditorSearchNavBar(
                    nav: _nav.nav!,
                    onPrev: () => _nav.step(-1),
                    onNext: () => _nav.step(1),
                    onReturn: _nav.returnToHit,
                    onClear: _nav.clear,
                  )
                : const SizedBox.shrink(),
          ),
          Expanded(
            child: AnimatedBuilder(
              animation: Listenable.merge([_draft.title, _draft.content, _draft.version]),
              builder: (context, _) => EditorPaper(
                draft: _draft,
                nav: _nav,
                preview: _preview,
                isDark: isDark,
                isNewNote: widget.noteId == null,
                resolveContent: _resolveContent,
              ),
            ),
          ),
          if (!_preview) AnimatedBuilder(animation: _draft.undoVersion, builder: (_, _) => _toolbar()),
        ],
      ),
    );
  }

  Widget _toolbar() => EditorToolbar(
    canUndo: _draft.undo.canUndo, canRedo: _draft.undo.canRedo,
    onUndo: () => _draft.applyUndo(_draft.undo.undo()), onRedo: () => _draft.applyUndo(_draft.undo.redo()),
    onWrap: _draft.wrap, onStrike: () => _draft.wrap('~~', '~~'), onWikilink: () => _draft.wrap('[[', ']]'),
    onTable: _draft.insertTable, uploading: _uploading,
    onImage: () => pickAndUploadImage(context, api: ref.read(authRepositoryProvider).api, draft: _draft, setUploading: _setUploading),
  );
}
