import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:drift/drift.dart';

import '../core/api_client.dart';
import '../core/models.dart';
import '../core/tags.dart';
import '../data/app_database.dart';

enum SyncPhase { idle, syncing, offline, conflict, error }

class SyncStatus {
  const SyncStatus(this.phase, {this.pending = 0, this.message});

  final SyncPhase phase;
  final int pending;
  final String? message;

  bool get busy => phase == SyncPhase.syncing;
  bool get hasIssue =>
      phase == SyncPhase.conflict || phase == SyncPhase.error || phase == SyncPhase.offline;
}

/// 同步引擎 + 镜像仓库。单一数据源：UI 只读 Drift 镜像，写操作先落本地再后台回写。
/// 语义 1:1 移植 frontend/store.js：脏标记、in-flight 补发（_saveQueued）、
/// 陈旧写不静默丢（applied.stale → 冲突副本 + 拉服务端版）。
class SyncEngine {
  SyncEngine(this._api, this._db);

  final JianjiApi _api;
  final AppDatabase _db;

  final _statusCtrl = StreamController<SyncStatus>.broadcast();
  Stream<SyncStatus> get status => _statusCtrl.stream;
  SyncStatus _current = const SyncStatus(SyncPhase.idle);
  SyncStatus get current => _current;

  bool _pushing = false;
  bool _requeue = false;
  int _snapshotGeneration = 0;
  int _lastDeletion = 0;

  void _emit(SyncStatus s) {
    _current = s;
    if (!_statusCtrl.isClosed) _statusCtrl.add(s);
  }

  void dispose() => _statusCtrl.close();

  // ---------- 读：UI 订阅 ----------

  Stream<List<Note>> watchNotes(String? notebookId, {String? tag}) {
    final q = _db.select(_db.notes)..where((t) => t.deleted.equals(0));
    if (notebookId != null) q.where((t) => t.notebookId.equals(notebookId));
    q.orderBy([(t) => OrderingTerm.desc(t.pinned), (t) => OrderingTerm.desc(t.updatedAt)]);
    if (tag == null || tag.isEmpty) return q.watch();
    return q.watch().map((list) => list.where((n) => noteTagsOf(n).any((t) => tagMatches(t, tag))).toList());
  }

  Stream<List<Notebook>> watchNotebooks() =>
      (_db.select(_db.notebooks)..where((t) => t.deleted.equals(0))).watch();

  Stream<int> watchConflictCount() => _db.select(_db.conflictNotes).watch().map((l) => l.length);

  /// R6 审计 P1：登出确认弹窗用——未推送改动数（notes+notebooks 的 dirty 行）与冲突副本数。
  Future<(int pending, int conflicts)> pendingAndConflictCounts() async {
    final dirtyNotes = await (_db.select(_db.notes)..where((t) => t.dirty.equals(1))).get();
    final dirtyNbs = await (_db.select(_db.notebooks)..where((t) => t.dirty.equals(1))).get();
    final conflicts = await _db.select(_db.conflictNotes).get();
    return (dirtyNotes.length + dirtyNbs.length, conflicts.length);
  }

  // ---------- 写：本地优先 + 触发回写 ----------

  /// 编辑已有笔记只更新可编辑列。归属以当前镜像为准，移动只由 moveNotesTo 处理。
  Future<void> saveDraft(
    String id,
    ({String title, String content, List<String> tags}) draft, {
    required bool create,
    required String? notebookId,
  }) async {
    if (create) {
      final nb = notebookId ?? (await (_db.select(_db.notebooks)
            ..where((t) => t.deleted.equals(0))..limit(1)).getSingleOrNull())?.id ?? '';
      return upsertNoteLocal(id: id, notebookId: nb, title: draft.title,
          content: draft.content, tags: draft.tags, createdAt: DateTime.now().millisecondsSinceEpoch);
    }
    final count = await (_db.update(_db.notes)
          ..where((t) => t.id.equals(id) & t.deleted.equals(0)))
        .write(NotesCompanion(
          title: Value(draft.title), content: Value(draft.content), tags: Value(jsonEncode(draft.tags)),
          updatedAt: Value(_api.nowMs()), titleEdited: const Value(1), dirty: const Value(1),
        ));
    if (count == 0) throw StateError('笔记已不存在，未能保存');
    unawaited(push());
  }

  Future<void> upsertNoteLocal({
    required String id,
    required String notebookId,
    required String title,
    required String content,
    required List<String> tags,
    required int createdAt,
    int titleEdited = 1,
  }) async {
    final now = _api.nowMs(); // 服务器时间校准（审计 M6），防本机时钟慢永远判 stale
    await _db.into(_db.notes).insertOnConflictUpdate(NotesCompanion.insert(
          id: id,
          notebookId: notebookId,
          title: Value(title),
          content: Value(content),
          tags: Value(jsonEncode(tags)),
          createdAt: createdAt,
          updatedAt: now,
          titleEdited: Value(titleEdited),
          dirty: const Value(1),
        ));
    unawaited(push());
  }

  // 同一条 SQL 取删除前版本并落墓碑，重试不得把删除时刻当成原版本。
  Future<void> _markDeleted(Expression<bool> Function($NotesTable) matches) async {
    _lastDeletion = max(_api.nowMs(), _lastDeletion + 1);
    await (_db.update(_db.notes)..where((t) => matches(t) & t.deleted.equals(0)))
        .write(NotesCompanion.custom(
          dirty: const Constant(1), deleted: const Constant(1),
          deleteVersion: _db.notes.updatedAt, updatedAt: Constant(_lastDeletion),
        ));
  }

  Future<void> markNoteDeleted(String id) async {
    await _markDeleted((t) => t.id.equals(id));
    unawaited(push());
  }

  /// Round30 A2：批量加标签（去重、跳过未命中行）。打 updatedAt 脏位——
  /// 服务端 upsert 有 updated_at 单调守卫，不带新时间戳会被判陈旧丢弃。
  Future<int> addTagToNotes(List<String> ids, String tag) async {
    final now = _api.nowMs();
    var n = 0;
    for (final id in ids) {
      final row = await (_db.select(_db.notes)..where((t) => t.id.equals(id))).getSingleOrNull();
      if (row == null || row.deleted == 1) continue;
      final tags = decodeTags(row.tags);
      if (tags.contains(tag)) continue;
      tags.add(tag);
      await (_db.update(_db.notes)..where((t) => t.id.equals(id))).write(
          NotesCompanion(tags: Value(jsonEncode(tags)), dirty: const Value(1), updatedAt: Value(now)));
      n++;
    }
    if (n > 0) unawaited(push());
    return n;
  }

  /// Round30 A2：批量移动笔记本（已在目标本的跳过）。
  Future<int> moveNotesTo(List<String> ids, String notebookId) async {
    final now = _api.nowMs();
    var n = 0;
    for (final id in ids) {
      final changed = await (_db.update(_db.notes)
            ..where((t) => t.id.equals(id) & t.notebookId.equals(notebookId).not() & t.deleted.equals(0)))
          .write(NotesCompanion(
              notebookId: Value(notebookId), dirty: const Value(1), updatedAt: Value(now)));
      n += changed;
    }
    if (n > 0) unawaited(push());
    return n;
  }

  Future<void> upsertNotebookLocal({required String id, required String name}) async {
    final now = _api.nowMs();
    await _db.into(_db.notebooks).insertOnConflictUpdate(NotebooksCompanion.insert(
          id: id,
          name: name,
          createdAt: now,
          dirty: const Value(1),
        ));
    unawaited(push());
  }

  /// 删除笔记本：本地标墓碑 + 其下笔记一并移入回收站（对齐服务端 deleteNotebookIds 语义）。
  Future<void> deleteNotebookLocal(String id) async {
    await _db.transaction(() async {
      await (_db.update(_db.notebooks)..where((t) => t.id.equals(id)))
          .write(const NotebooksCompanion(dirty: Value(1), deleted: Value(1)));
      await _markDeleted((t) => t.notebookId.equals(id));
    });
    unawaited(push());
  }

  /// 重命名笔记本（name 走 upsert 通道，可离线；dirty 标记后回写）。
  Future<void> renameNotebookLocal(String id, String name) async {
    final existing =
        await (_db.select(_db.notebooks)..where((t) => t.id.equals(id))).getSingleOrNull();
    if (existing == null) return;
    await _db.into(_db.notebooks).insertOnConflictUpdate(NotebooksCompanion.insert(
          id: id, name: name, createdAt: existing.createdAt, dirty: const Value(1),
        ));
    unawaited(push());
  }

  // ---------- 置顶：独立端点，不动 updated_at，成功后同步本地镜像 pinned 标记 ----------

  /// 置顶/取消置顶。失败抛 ApiFailure（真实原因透传——1.0.27 实机问询：曾一律吞成
  /// false 弹「需联网」，会话过期/服务器错误全被误导成网络问题）；401 走全局登出。
  Future<bool> togglePin(String noteId, bool pinned) async {
    bool ok;
    try {
      ok = await _api.setPinned(noteId, pinned);
    } on ApiFailure catch (e) {
      if (e.isUnauthenticated) onUnauthenticated?.call();
      rethrow;
    }
    await (_db.update(_db.notes)..where((t) => t.id.equals(noteId)))
        .write(NotesCompanion(pinned: Value(ok ? 1 : 0)));
    return ok;
  }

  /// 单篇笔记「不参与 AI」开关（Round63）：独立端点，不动 updated_at，成功后更新本地镜像。
  Future<bool> toggleAiExcluded(String noteId, bool excluded) async {
    bool ok;
    try {
      ok = await _api.setNoteAiExcluded(noteId, excluded);
    } on ApiFailure catch (e) {
      if (e.isUnauthenticated) onUnauthenticated?.call();
      rethrow;
    }
    await (_db.update(_db.notes)..where((t) => t.id.equals(noteId)))
        .write(NotesCompanion(aiExcluded: Value(ok ? 1 : 0)));
    return ok;
  }

  Future<List<SearchHit>> search(String q, {String scope = 'all', String? notebookId, String? tag}) =>
      _api.searchNotes(q, scope: scope, notebookId: notebookId, tag: tag);

  // ---------- 回收站 / 版本历史（服务端权威，操作后拉对账刷新镜像）----------

  Future<({List<TrashItem> items, int ttlDays})> getTrash() => _api.getTrash();

  Future<void> restoreFromTrash(String noteId) async {
    await _api.restoreTrash(noteId);
    await pullAndReconcile();
  }

  Future<void> purgeTrashNote(String noteId) => _api.purgeTrash(noteId);

  Future<void> emptyTrash() => _api.emptyTrash();

  Future<List<Revision>> getRevisions(String noteId) => _api.getRevisions(noteId);

  Future<RevisionDetail> getRevision(String noteId, int rid) => _api.getRevision(noteId, rid);

  Future<void> restoreRevision(String noteId, int rid) async {
    await _api.restoreRevision(noteId, rid);
    await pullAndReconcile();
  }

  // ---------- 冲突处置：三选项 ----------

  Future<List<ConflictNote>> watchConflicts() => _db.select(_db.conflictNotes).get();

  /// 保留两份：把冲突副本作为一篇新笔记落地（已在 resolveConflictKeepBoth 实现）。
  /// 用我的覆盖：把冲突副本内容以最新 updatedAt 写回镜像并标脏 → push 覆盖服务端。
  Future<void> overwriteConflictWithLocal(String conflictId) async {
    final c = await (_db.select(_db.conflictNotes)..where((t) => t.id.equals(conflictId))).getSingleOrNull();
    if (c == null) return;
    final now = _api.nowMs();
    // 写回不得依赖镜像行存在（审计 H1）：冲突处置前镜像行可能已被 reconcile 删除
    // （服务端已无此 id），update 命中 0 行变 no-op 后快照又被删掉 → 本机唯一草稿
    // 永久消失。改为整行 upsert，notebookId/createdAt 等缺失列从现存镜像行补齐。
    final existing = await (_db.select(_db.notes)..where((t) => t.id.equals(conflictId))).getSingleOrNull();
    // 整列齐备的 insertOnConflictUpdate ≙ 行替换（drift 无独立 Replace 方法）
    await _db.into(_db.notes).insertOnConflictUpdate(NotesCompanion.insert(
          id: conflictId,
          notebookId: c.notebookId.isNotEmpty ? c.notebookId : (existing?.notebookId ?? ''),
          title: Value(c.title),
          content: Value(c.content),
          tags: Value(c.tags),
          createdAt: existing?.createdAt ?? now,
          updatedAt: now,
          titleEdited: Value(existing?.titleEdited ?? 1),
          pinned: Value(existing?.pinned ?? 0),
          dirty: const Value(1),
          deleted: const Value(0),
        ));
    await (_db.delete(_db.conflictNotes)..where((t) => t.id.equals(conflictId))).go();
    await push();
    await _refreshPendingStatus();
  }

  // ---------- 镜像归属（审计 H3）：换账号=全清，防 A 的脏行以 B 身份回推 ----------

  static const kOwnerKey = 'owner_user_id';
  static const kPendingWipeKey = 'pending_wipe';

  Future<String?> _readMeta(String k) async {
    final row = await (_db.select(_db.appMeta)..where((t) => t.k.equals(k))).getSingleOrNull();
    return row?.v;
  }

  /// 全清三张镜像表（不含 appMeta）：归属账号不符或登出清库失败补做时调用。
  Future<void> clearMirror() => _db.transaction(() async {
        _snapshotGeneration++;
        await _db.delete(_db.notes).go();
        await _db.delete(_db.notebooks).go();
        await _db.delete(_db.conflictNotes).go();
      });

  /// 登录成功即把镜像绑定到当前账号：记录 owner 与当前不符、或存在登出清库
  /// 失败标记 → 先全清镜像；随后写 owner 并清补做标记。调用方之后走冷启动
  /// pullAndReconcile 拉新账号数据。
  Future<void> bindAccount(String userId) async {
    final owner = await _readMeta(kOwnerKey);
    final wipe = await _readMeta(kPendingWipeKey);
    if ((owner != null && owner != userId) || wipe != null) {
      await clearMirror();
    }
    await _db
        .into(_db.appMeta)
        .insertOnConflictUpdate(AppMetaCompanion.insert(k: kOwnerKey, v: userId));
    await (_db.delete(_db.appMeta)..where((t) => t.k.equals(kPendingWipeKey))).go();
  }

  /// 登出清库失败时记补做标记（审计 H3）：下次登录 bindAccount 统一清。
  Future<void> markPendingWipe() => _db
      .into(_db.appMeta)
      .insertOnConflictUpdate(AppMetaCompanion.insert(k: kPendingWipeKey, v: '1'));

  // ---------- 全量拉取 + 对账（保脏：本地未回写改动不被服务端覆盖）----------

  Future<void> pullAndReconcile() => _pull();

  // 拉取无需阻塞编辑或推送。更新的拉取、推送回执都会使在途旧快照失效。
  Future<void> _pull({List<Note> staleDeletes = const []}) async {
    final generation = ++_snapshotGeneration;
    try {
      final remote = await _api.getNotes();
      await _reconcile(remote.notebooks, remote.notes, generation, staleDeletes);
      if (generation == _snapshotGeneration) await _refreshPendingStatus();
    } on ApiFailure catch (e) {
      if (generation != _snapshotGeneration) return;
      if (staleDeletes.isNotEmpty) rethrow;
      _emit(SyncStatus(_current.phase, pending: _current.pending, message: e.message));
    }
  }

  Future<void> _reconcile(List<NotebookDto> notebooks, List<NoteDto> notes,
      int generation, List<Note> staleDeletes) => _db.transaction(() async {
        // 锁内再判断，防止等待事务期间 push 已经清脏。陈旧删除只在取得权威版后
        // 以同一次请求的墓碑为条件原子替换，拉取失败保留原版本、绝不换新版本重删。
        if (generation != _snapshotGeneration) return;
        for (final n in staleDeletes) {
          await _removeTombstone(n);
        }
        final serverNoteIds = notes.map((n) => n.id).toSet();
        final serverNbIds = notebooks.map((n) => n.id).toSet();

        for (final nb in notebooks) {
          final local = await (_db.select(_db.notebooks)..where((t) => t.id.equals(nb.id))).getSingleOrNull();
          if (local != null && local.dirty == 1) continue; // 本地待回写，保留
          await _db.into(_db.notebooks).insertOnConflictUpdate(NotebooksCompanion.insert(
                id: nb.id, name: nb.name, createdAt: nb.createdAt, dirty: const Value(0),
              ));
        }
        for (final local in (await _db.select(_db.notebooks).get())) {
          if (!serverNbIds.contains(local.id) && local.dirty == 0 && local.deleted == 0) {
            await (_db.delete(_db.notebooks)..where((t) => t.id.equals(local.id))).go();
          }
        }

        for (final n in notes) {
          final local = await (_db.select(_db.notes)..where((t) => t.id.equals(n.id))).getSingleOrNull();
          if (local != null && local.dirty == 1) continue; // 本地待回写，保留
          await _db.into(_db.notes).insertOnConflictUpdate(NotesCompanion.insert(
                id: n.id,
                notebookId: n.notebookId,
                title: Value(n.title),
                content: Value(n.content),
                tags: Value(jsonEncode(n.tags)),
                createdAt: n.createdAt,
                updatedAt: n.updatedAt,
                titleEdited: Value(n.titleEdited),
                pinned: Value(n.pinned ? 1 : 0),
                aiExcluded: Value(n.aiExcluded ? 1 : 0),
                dirty: const Value(0), deleted: const Value(0), deleteVersion: const Value(null),
              ));
        }
        for (final local in (await _db.select(_db.notes).get())) {
          if (!serverNoteIds.contains(local.id) && local.dirty == 0 && local.deleted == 0) {
            await (_db.delete(_db.notes)..where((t) => t.id.equals(local.id))).go();
          }
        }
      });

  // ---------- delta 回写 ----------

  /// 运行中收到 401 时触发（装配层接 auth 控制器清凭据回登录页，审计 R4）。
  void Function()? onUnauthenticated;

  /// 服务端 SYNC_MAX_BATCH_ITEMS：单批改动合计上限，超出即 413。
  static const _maxBatchItems = 500;

  /// 返回 true=已发送（可能成功或冲突），false=因在途/无改动/离线未发。
  /// 离线积压可能超过服务端单批 500 条上限（一次性全发会永久 413，审计 R4）——
  /// 按 500 条预算切片循环发送，每轮发完重新查脏。
  Future<bool> push() async {
    if (_pushing) {
      _requeue = true; // 在途期间又有编辑：完成后立即补发（store.js _saveQueued）
      return false;
    }
    _pushing = true;
    var sentAny = false;
    try {
      while (true) {
        final dirtyNotes = await (_db.select(_db.notes)..where((t) => t.dirty.equals(1))).get();
        final dirtyNbs = await (_db.select(_db.notebooks)..where((t) => t.dirty.equals(1))).get();
        if (dirtyNotes.isEmpty && dirtyNbs.isEmpty) {
          await _refreshPendingStatus();
          return sentAny;
        }
        _emit(SyncStatus(SyncPhase.syncing, pending: dirtyNotes.length + dirtyNbs.length));

        final allUpsertNotes = dirtyNotes.where((n) => n.deleted == 0).map(_toDto).toList();
        final allDeleteNoteIds = dirtyNotes.where((n) => n.deleted == 1).map((n) => n.id).toList();
        final allUpsertNbs = dirtyNbs.where((n) => n.deleted == 0).map(_toNbDto).toList();
        final allDeleteNbIds = dirtyNbs.where((n) => n.deleted == 1).map((n) => n.id).toList();

        // 500 条预算按序分配：笔记 upsert → 笔记删除 → 笔记本 upsert → 笔记本删除
        final nUpsert = min(allUpsertNotes.length, _maxBatchItems);
        var budget = _maxBatchItems - nUpsert;
        final nDelNote = min(allDeleteNoteIds.length, budget);
        budget -= nDelNote;
        final nUpsertNb = min(allUpsertNbs.length, budget);
        budget -= nUpsertNb;
        final nDelNb = min(allDeleteNbIds.length, budget);
        final fullBatch = nUpsert == allUpsertNotes.length &&
            nDelNote == allDeleteNoteIds.length &&
            nUpsertNb == allUpsertNbs.length &&
            nDelNb == allDeleteNbIds.length;

        final upsertNotes = allUpsertNotes.sublist(0, nUpsert);
        final deleteNoteIds = allDeleteNoteIds.sublist(0, nDelNote);
        final upsertNbs = allUpsertNbs.sublist(0, nUpsertNb);
        final deleteNbIds = allDeleteNbIds.sublist(0, nDelNb);
        // 只清本批的行：_clearPushed 按行对象处理
        final batchNoteRows = [
          ...dirtyNotes.where((n) => n.deleted == 0).take(nUpsert),
          ...dirtyNotes.where((n) => n.deleted == 1).take(nDelNote),
        ];
        final batchNbRows = [
          ...dirtyNbs.where((n) => n.deleted == 0).take(nUpsertNb),
          ...dirtyNbs.where((n) => n.deleted == 1).take(nDelNb),
        ];

        final applied = await _api.syncNotes(
          upsertNotes: upsertNotes,
          upsertNotebooks: upsertNbs,
          deleteNoteIds: deleteNoteIds,
          deleteNoteVersions: {
            for (final n in batchNoteRows)
              if (n.deleted == 1 && n.deleteVersion != null) n.id: n.deleteVersion!,
          },
          deleteNotebookIds: deleteNbIds,
        );
        sentAny = true;
        _snapshotGeneration++;
        final staleIds = applied.staleDeleteNoteIds.toSet();
        // applied 守恒校验（审计 M7）：多计按服务端逻辑不可能出现 → 响应与批次不符，
        // 本批不清脏，reconcile 拉权威版 + error 状态使失败可见。
        // 少计是合法的：服务端对「id 属他人」的 note 直接 continue 不计数、删除不存在
        // 的 id rowcount=0（main.py sync 端点），本地无从区分，交由 reconcile 收敛。
        if (!deleteNoteIds.toSet().containsAll(staleIds) ||
            staleIds.length != applied.staleDeleteNoteIds.length ||
            _appliedOverCounted(applied,
              noteUpserts: upsertNotes.length,
              nbUpserts: upsertNbs.length,
              nbDeletes: deleteNbIds.length,
            )) {
          await pullAndReconcile();
          final pendingNotes = await (_db.select(_db.notes)..where((t) => t.dirty.equals(1))).get();
          final pendingNbs = await (_db.select(_db.notebooks)..where((t) => t.dirty.equals(1))).get();
          _emit(SyncStatus(SyncPhase.error,
              pending: pendingNotes.length + pendingNbs.length,
              message: '同步响应计数与批次不符，本地改动已保留待重试'));
          return sentAny;
        }
        final staleDeletes = batchNoteRows.where((n) => staleIds.contains(n.id)).toList();
        final confirmed = batchNoteRows.where((n) => !staleIds.contains(n.id) &&
            (n.deleted == 1 || !applied.hasConflict || applied.noteVersions.containsKey(n.id)));
        await _clearPushed(confirmed, batchNbRows, applied.noteVersions);
        if (applied.hasConflict) {
          await _handleConflict(upsertNotes.where((n) => !applied.noteVersions.containsKey(n.id)), staleDeletes);
          return true;
        }
        if (staleDeletes.isNotEmpty) {
          await _pull(staleDeletes: staleDeletes);
          return true;
        }
        if (fullBatch) {
          await _refreshPendingStatus();
          return sentAny;
        }
      }
    } on ApiFailure catch (e) {
      if (e.isUnauthenticated) onUnauthenticated?.call();
      final offline = e.statusCode == null; // 连不上=离线，改动仍留本地脏标记
      final pendingNotes = await (_db.select(_db.notes)..where((t) => t.dirty.equals(1))).get();
      final pendingNbs = await (_db.select(_db.notebooks)..where((t) => t.dirty.equals(1))).get();
      _emit(SyncStatus(offline ? SyncPhase.offline : SyncPhase.error,
          pending: pendingNotes.length + pendingNbs.length, message: e.message));
      return sentAny;
    } catch (e) {
      // 非 ApiFailure 异常兜底（审计 M2）：本地脏数据解码等意外异常不得裸奔成未处理
      // future error——脏标记保留，状态可见，下轮照常重试
      final pendingNotes = await (_db.select(_db.notes)..where((t) => t.dirty.equals(1))).get();
      final pendingNbs = await (_db.select(_db.notebooks)..where((t) => t.dirty.equals(1))).get();
      _emit(SyncStatus(SyncPhase.error,
          pending: pendingNotes.length + pendingNbs.length, message: '同步异常：$e'));
      return sentAny;
    } finally {
      _pushing = false;
      if (_requeue) {
        _requeue = false;
        unawaited(push());
      }
    }
  }

  /// applied 计数是否「超出批次可能值」（审计 M7，仅多计可本地判定）：
  /// 服务端每条 upsert 至多计一次（notes/notebooks/stale/rejected），笔记本删除
  /// 至多一条 deletedNotebooks；stale 需扣除有明确 id 的过期删除。其余 stale 只给计数不给 id
  /// 故与 notes 计数共享，用总和上限做守恒。违反=响应与本次批次不符。
  bool _appliedOverCounted(
    SyncApplied applied, {
    required int noteUpserts,
    required int nbUpserts,
    required int nbDeletes,
  }) =>
      applied.notes > noteUpserts ||
      applied.notebooks > nbUpserts ||
      applied.stale > noteUpserts + nbUpserts + applied.staleDeleteNoteIds.length ||
      applied.rejected.length > noteUpserts ||
      applied.deletedNotebooks > nbDeletes;

  NoteDto _toDto(Note n) => NoteDto(
        id: n.id,
        notebookId: n.notebookId,
        title: n.title,
        content: n.content,
        tags: decodeTags(n.tags), // 容错解码（审计 M2）：坏 tags 不得抛异常炸掉整批
        createdAt: n.createdAt,
        updatedAt: n.updatedAt,
        titleEdited: n.titleEdited,
        pinned: n.pinned == 1,
      );

  NotebookDto _toNbDto(Notebook n) =>
      NotebookDto(id: n.id, name: n.name, createdAt: n.createdAt);

  Future<int> _removeTombstone(Note n) => (_db.delete(_db.notes)
        ..where((t) => t.id.equals(n.id) & t.deleted.equals(1) & t.dirty.equals(1) &
            t.updatedAt.equals(n.updatedAt) & t.deleteVersion.equalsNullable(n.deleteVersion)))
      .go();

  // 校准时钟可能让不同编辑拥有相同毫秒值，因此清脏还要比对实际推送的内容和归属。
  Expression<bool> _sameDraft($NotesTable t, NoteDto n) =>
      t.id.equals(n.id) & t.dirty.equals(1) & t.deleted.equals(0) & t.updatedAt.equals(n.updatedAt) &
      t.title.equals(n.title) & t.content.equals(n.content) & t.notebookId.equals(n.notebookId);

  Future<void> _clearPushed(Iterable<Note> notes, List<Notebook> nbs, Map<String, int> versions) =>
      _db.transaction(() async {
        for (final n in notes) {
          if (n.deleted == 1) {
            await _removeTombstone(n);
            continue;
          }
          final version = versions[n.id] ?? n.updatedAt;
          final changed = await (_db.update(_db.notes)
                ..where((t) => _sameDraft(t, _toDto(n)) & t.tags.equals(n.tags)))
              .write(NotesCompanion(dirty: const Value(0), updatedAt: Value(version)));
          if (changed == 0 && version != n.updatedAt) {
            // 保存请求在途时删除了该版：仅把这次保存确认的逻辑版本传给依赖它的墓碑。
            await (_db.update(_db.notes)..where((t) => t.id.equals(n.id) & t.deleted.equals(1) &
                t.dirty.equals(1) & t.deleteVersion.equals(n.updatedAt) & t.tags.equals(n.tags) &
                t.title.equals(n.title) & t.content.equals(n.content) & t.notebookId.equals(n.notebookId)))
                .write(NotesCompanion(deleteVersion: Value(version)));
          }
        }
        for (final nb in nbs) {
          if (nb.deleted == 1) {
            await (_db.delete(_db.notebooks)
                  ..where((t) => t.id.equals(nb.id) & t.deleted.equals(1)))
                .go();
          } else {
            await (_db.update(_db.notebooks)
                  ..where((t) => t.id.equals(nb.id) & t.name.equals(nb.name) & t.deleted.equals(0)))
                .write(const NotebooksCompanion(dirty: Value(0)));
          }
        }
      });

  /// 服务端按 updated_at 守卫丢弃了陈旧写：本机内容存冲突副本，再拉服务端权威版覆盖镜像。
  /// applied.stale 仅给计数不给 id，故对所有本次推送的笔记做保守快照（绝不静默丢，宁多存）。
  Future<void> _handleConflict(Iterable<NoteDto> pushed, List<Note> staleDeletes) async {
    final now = _api.nowMs();
    for (final dto in pushed) {
      // 无条件快照（审计 R4 L6）：applied.stale 只给计数不给 id，若按 rejected 名单过滤，
      // stale+rejected 混合批里的 stale 行会既不存副本也不清脏（永久待同步）——宁多存。
      await _db.into(_db.conflictNotes).insertOnConflictUpdate(ConflictNotesCompanion.insert(
            id: dto.id,
            notebookId: dto.notebookId,
            title: dto.title,
            content: dto.content,
            tags: Value(jsonEncode(dto.tags)),
            localUpdatedAt: dto.updatedAt,
            serverUpdatedAt: 0,
            savedAt: now,
          ));
      // 清脏以停止重试风暴，随后由 reconcile 用服务端版覆盖镜像内容。
      // R6 审计 P1：同样带在途编辑守卫——在途窗口内被再次编辑的行不清脏，
      // 留待下轮以最新内容重发（冲突副本已按快照多存一份，宁多存不丢）。
      await (_db.update(_db.notes)
            ..where((t) => _sameDraft(t, dto) & t.tags.equals(jsonEncode(dto.tags))))
          .write(const NotesCompanion(dirty: Value(0)));
    }
    await _pull(staleDeletes: staleDeletes);
    final conflicts = await _db.select(_db.conflictNotes).get();
    _emit(SyncStatus(SyncPhase.conflict, pending: conflicts.length,
        message: '部分改动与服务器版本冲突，本机草稿已保留'));
  }

  Future<void> _refreshPendingStatus() async {
    final pending = await (_db.select(_db.notes)..where((t) => t.dirty.equals(1))).get();
    final pendingNb = await (_db.select(_db.notebooks)..where((t) => t.dirty.equals(1))).get();
    final total = pending.length + pendingNb.length;
    if (total > 0) {
      _emit(SyncStatus(SyncPhase.offline, pending: total, message: '$total 项待同步'));
    } else if (_current.phase != SyncPhase.conflict) {
      _emit(const SyncStatus(SyncPhase.idle));
    }
  }

  Future<void> resolveConflictKeepBoth(String conflictId) async {
    final c = await (_db.select(_db.conflictNotes)..where((t) => t.id.equals(conflictId))).getSingleOrNull();
    if (c == null) return;
    final newId = '${conflictId}_conflict_${_api.nowMs()}';
    final nb = await (_db.select(_db.notebooks)..where((t) => t.deleted.equals(0))).get();
    await upsertNoteLocal(
      id: newId,
      notebookId: nb.isNotEmpty ? nb.first.id : '',
      title: '${c.title}（冲突副本）',
      content: c.content,
      tags: decodeTags(c.tags),
      createdAt: _api.nowMs(),
    );
    await (_db.delete(_db.conflictNotes)..where((t) => t.id.equals(conflictId))).go();
    await _refreshPendingStatus();
  }

  Future<void> dismissConflict(String conflictId) async {
    await (_db.delete(_db.conflictNotes)..where((t) => t.id.equals(conflictId))).go();
    await _refreshPendingStatus();
  }
}
