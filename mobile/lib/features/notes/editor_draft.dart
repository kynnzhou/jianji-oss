import 'dart:async';

import 'package:flutter/widgets.dart';

import '../../core/tags.dart';
import '../../data/app_database.dart';
import '../../sync/sync_engine.dart';
import 'editor_text_controller.dart';
import 'editor_undo.dart';
import 'markdown_insert.dart' as mi;

enum DraftPhase { fresh, loading, failed, ready }

/// null 是唯一的新建入口。任何外部传入的 id 都必须先读到原文。
class EditorDraft {
  EditorDraft({
    required this.engine,
    required this.db,
    required this.nbAtOpen,
    required String? existingNoteId,
    this.onCreated,
  }) : noteId = existingNoteId ?? randomHexId(),
       _phase = existingNoteId == null ? DraftPhase.fresh : DraftPhase.loading;

  final SyncEngine engine;
  final AppDatabase db;
  final String? nbAtOpen;
  final String noteId;
  final ValueChanged<String>? onCreated;
  bool saveFailed = false;
  DraftPhase _phase;
  DraftPhase get phase => _phase;
  bool get loaded => _phase == DraftPhase.fresh || noteExistsLocally;
  bool get noteExistsLocally => _phase == DraftPhase.ready;

  final title = TextEditingController();
  final content = SearchHighlightController();
  final tagInput = TextEditingController();
  final contentFocus = FocusNode();
  final tags = <String>[];
  final undo = EditorUndoStack(); // Round30 A2：撤销/重做快照栈
  final undoVersion = ValueNotifier<int>(0); // 栈变化通知工具条刷新灰显
  /// 本机保存两段态（Round36 C）：false=有改动滞留防抖/写入中，true=已存本机
  final localSaved = ValueNotifier<bool>(true);
  /// 落库成功信号（更新时间等非控制器字段变化时 bump，驱动元信息行重建）
  final version = ValueNotifier<int>(0);

  Timer? _debounce;
  StreamSubscription<Note?>? _remoteWatchSub;
  bool _disposed = false;
  int updatedAt = 0;
  Future<void>? _writing;
  bool pinned = false;
  bool aiExcluded = false;
  bool pendingEdit = false;

  /// 远端镜像行监听（Round42 PC→安卓同步盲区）：轮询 pullAndReconcile 把远端
  /// 更新写入 DB 后，本机**无滞留改动**时把新内容灌入草稿，编辑态即可见。
  /// 启动时机=loadExisting 之后（订阅即发射当前行，草稿未载入时会把空草稿
  /// 误重载成行内容）；新建流在首存落库后启动。两道闸挡回声：行 dirty==1
  /// （本机改动已落库待回写，内容就是编辑器刚写的）、文本/标题/标签/置顶
  /// 与草稿全等（本机 push 清脏触发的空回声）——与 Web 端「本地有 pending
  /// 不覆盖」同一保守哲学：绝不动正在打的字。
  void _startRemoteWatch() {
    if (_remoteWatchSub != null) return;
    bool checking = false;
    _remoteWatchSub = (db.select(db.notes)..where((t) => t.id.equals(noteId)))
        .watchSingleOrNull()
        .listen((_) {
      // 发射只当信号：发射携带的行可能是订阅/变更瞬间的旧快照（回调延迟执行
      // 时草稿已被用户改掉——旧值回灌覆盖新字，同 Web 端 R6 旧快照丢字教训），
      // 判断与重载一律以回调时点的最新行为准。
      if (checking) return;
      checking = true;
      () async {
        try {
          final row =
              await (db.select(db.notes)..where((t) => t.id.equals(noteId))).getSingleOrNull();
          if (row == null || _disposed) return;
          if (!loaded || !localSaved.value || row.dirty == 1) return;
          if (row.content == content.text &&
              row.title == title.text &&
              (row.pinned == 1) == pinned &&
              _tagsEqual(row)) {
            return;
          }
          _reloadFromRow(row);
        } finally {
          checking = false;
        }
      }();
    });
  }

  bool _tagsEqual(Note row) {
    final t = decodeTags(row.tags);
    return t.length == tags.length && t.every(tags.contains);
  }

  void _reloadFromRow(Note row, {bool initial = false}) {
    final tSel = title.selection;
    final cSel = content.selection;
    title.text = row.title;
    content.text = row.content;
    // 草稿干净时光标多半停在原地：clamp 进新长度保位
    if (!initial) {
      title.selection = TextSelection.collapsed(offset: tSel.baseOffset.clamp(0, row.title.length));
      content.selection = TextSelection.collapsed(offset: cSel.baseOffset.clamp(0, row.content.length));
    }
    undo.reset(row.content);
    tags
      ..clear()
      ..addAll(decodeTags(row.tags));
    updatedAt = row.updatedAt;
    pinned = row.pinned == 1;
    aiExcluded = row.aiExcluded == 1;
    version.value++; // 标签行/元信息行重建
  }

  /// 搜索、引用等入口可能先于本地镜像。拉取后仍缺失或已删除时只允许重试。
  Future<void> loadExisting() async {
    if (loaded || _disposed) return;
    _phase = DraftPhase.loading;
    Future<Note?> read() =>
        (db.select(db.notes)..where((t) => t.id.equals(noteId))).getSingleOrNull();
    try {
      var row = await read();
      if (row == null && !_disposed) {
        await engine.pullAndReconcile();
        if (_disposed) return;
        row = await read();
      }
      if (_disposed || row == null || row.deleted != 0) return;
      _reloadFromRow(row, initial: true);
      _startRemoteWatch();
      _phase = DraftPhase.ready;
    } catch (e) {
      debugPrint('读取笔记失败：$e');
    } finally {
      if (!loaded) _phase = DraftPhase.failed;
    }
  }

  /// 防抖丢尾笔兜底（审计 M4）：页面销毁时对未触发的防抖同步发起本地写。
  void flushPendingOnDispose() {
    final hasPending = (_debounce?.isActive ?? false) && pendingEdit && loaded;
    _debounce?.cancel();
    if (hasPending) unawaited(save());
  }

  void dispose() {
    _disposed = true; // flush 补写仍要落库，但不再碰已销毁的通知器
    unawaited(_remoteWatchSub?.cancel());
    flushPendingOnDispose();
    title.dispose();
    content.dispose();
    tagInput.dispose();
    contentFocus.dispose();
    undoVersion.dispose();
    localSaved.dispose();
    version.dispose();
  }

  void scheduleSave() {
    if (!loaded || _disposed) return;
    pendingEdit = true;
    localSaved.value = false;
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 400), save);
  }

  /// 「输入后 400ms 内删除」防复活：删除流在落墓碑前调用（审计语义保留）
  void cancelPending() {
    _debounce?.cancel();
    pendingEdit = false;
  }

  Future<void> save() {
    if (!loaded || !pendingEdit) return _writing ?? Future.value();
    _debounce?.cancel();
    pendingEdit = false;
    // 销毁前同步取值；串行落库，避免首存尚在选本时后续编辑先写入。
    final snapshot = (title: title.text, content: content.text, tags: tags.toList());
    final previous = _writing;
    late final Future<void> writing;
    writing = () async {
      if (previous != null) await previous;
      if (!noteExistsLocally && snapshot.title.trim().isEmpty &&
          snapshot.content.trim().isEmpty && snapshot.tags.isEmpty) {
        return;
      }
      final fresh = !noteExistsLocally;
      await engine.saveDraft(noteId, snapshot, create: fresh, notebookId: nbAtOpen);
      _phase = DraftPhase.ready;
      if (_disposed) return;
      _startRemoteWatch();
      if (fresh) onCreated?.call(noteId);
      updatedAt = DateTime.now().millisecondsSinceEpoch;
      version.value++;
    }().then((_) {
      if (!_disposed && _writing == writing && !pendingEdit) {
        saveFailed = false;
        localSaved.value = true;
      }
    }, onError: (Object error) {
      debugPrint('本地保存失败：$error');
      if (!_disposed && _writing == writing) {
        pendingEdit = true;
        saveFailed = true;
        version.value++;
      }
    });
    return _writing = writing;
  }

  void addTag(String t) {
    if (t.isEmpty || tags.contains(t)) return;
    tagInput.clear();
    tags.add(t);
    version.value++; // 标签行重建
    scheduleSave();
  }

  void removeTag(String t) {
    tags.remove(t);
    version.value++;
    scheduleSave();
  }

  /// Round30 A2：正文输入同时喂撤销栈（打字合并窗口内一步）
  void onContentChanged(String v) {
    undo.onUserChange(v, content.selection.baseOffset, content.selection.extentOffset,
        nowMs: DateTime.now().millisecondsSinceEpoch);
    touchUndo();
    scheduleSave();
  }

  /// 工具条灰显（undoVersion）与元信息行/标签行（version）双路重建信号
  void touchUndo() {
    undoVersion.value++;
    version.value++;
  }

  // ---------- 写入原语（插入语义与 Web execFormat 一致，见 markdown_insert.dart） ----------

  void apply(({String text, int start, int end}) r) {
    undo.checkpoint(content.text, content.selection.baseOffset, content.selection.extentOffset);
    content.value = TextEditingValue(
      text: r.text,
      selection: TextSelection(baseOffset: r.start, extentOffset: r.end),
    );
    undo.applyResult(r.text, r.start, r.end);
    touchUndo();
    scheduleSave();
    contentFocus.requestFocus();
  }

  /// Round30 A2：撤销/重做执行（恢复内容+光标，走既有保存链）
  void applyUndo((String, int, int)? r) {
    if (r == null) return;
    content.value = TextEditingValue(
      text: r.$1,
      selection: TextSelection(baseOffset: r.$2, extentOffset: r.$3),
    );
    touchUndo();
    scheduleSave();
    version.value++; // 工具条灰显刷新
  }

  void wrap(String before, String after) =>
      apply(mi.wrapMarkdown(content.text, content.selection, before, after));

  void insertTable() => apply(mi.insertTable(content.text, content.selection));

  /// 附件直链追加（上传成功后；与原 _pickImage 落笔语义一致）
  void appendAttachmentMarkdown(String md) {
    undo.checkpoint(content.text, content.selection.baseOffset, content.selection.extentOffset);
    content.text = '${content.text}\n$md\n';
    undo.applyResult(content.text, content.text.length, content.text.length);
    touchUndo();
    scheduleSave();
  }

  /// AI 摘要「摘要插入正文」：光标处插入引用行（Web「把摘要插入正文」同语义）。
  void insertAtCursor(String snippet) {
    final at = content.selection.baseOffset.clamp(0, content.text.length);
    final newText = content.text.substring(0, at) + snippet + content.text.substring(at);
    content.value = TextEditingValue(
      text: newText,
      selection: TextSelection.collapsed(offset: at + snippet.length),
    );
    scheduleSave();
  }
}
