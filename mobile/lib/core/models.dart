/// 与后端 row_to_note / row_to_notebook 逐字段对齐的传输模型（main.py:943-966）。
/// 时间戳均为 epoch 毫秒（int）。tags 为字符串数组。
class NoteDto {
  NoteDto({
    required this.id,
    required this.notebookId,
    required this.title,
    required this.content,
    required this.tags,
    required this.createdAt,
    required this.updatedAt,
    this.titleEdited = 0,
    this.pinned = false,
    this.aiExcluded = false,
  });

  final String id;
  final String notebookId;
  final String title;
  final String content;
  final List<String> tags;
  final int createdAt;
  final int updatedAt;
  final int titleEdited;
  final bool pinned;
  final bool aiExcluded;

  factory NoteDto.fromJson(Map<String, dynamic> j) => NoteDto(
        id: j['id'] as String,
        notebookId: (j['notebookId'] ?? '') as String,
        title: (j['title'] ?? '') as String,
        content: (j['content'] ?? '') as String,
        tags: ((j['tags'] as List?) ?? const []).cast<String>(),
        createdAt: (j['createdAt'] as num?)?.toInt() ?? 0,
        updatedAt: (j['updatedAt'] as num?)?.toInt() ?? 0,
        titleEdited: (j['titleEdited'] as num?)?.toInt() ?? 0,
        pinned: j['pinned'] == true || j['pinned'] == 1,
        aiExcluded: j['aiExcluded'] == true || j['aiExcluded'] == 1,
      );

  /// 回写给 /api/notes/sync 的 upsertNotes 元素（pinned 不在服务端 upsert 列，故不带）。
  Map<String, dynamic> toUpsertJson() => {
        'id': id,
        'notebookId': notebookId,
        'title': title,
        'content': content,
        'tags': tags,
        'titleEdited': titleEdited,
        'createdAt': createdAt,
        'updatedAt': updatedAt,
      };
}

class NotebookDto {
  NotebookDto({required this.id, required this.name, required this.createdAt, this.aiExcluded = false});

  final String id;
  final String name;
  final int createdAt;
  final bool aiExcluded;

  factory NotebookDto.fromJson(Map<String, dynamic> j) => NotebookDto(
        id: j['id'] as String,
        name: (j['name'] ?? '未分类') as String,
        createdAt: (j['createdAt'] as num?)?.toInt() ?? 0,
        aiExcluded: j['aiExcluded'] == true || j['aiExcluded'] == 1,
      );

  Map<String, dynamic> toUpsertJson() => {
        'id': id,
        'name': name,
        'createdAt': createdAt,
      };
}

/// /api/notes/sync 的响应 applied 摘要（main.py:2044）。
class SyncApplied {
  SyncApplied({
    required this.notebooks,
    required this.notes,
    required this.stale,
    required this.deletedNotebooks,
    required this.deletedNotes,
    required this.rejected,
    this.noteVersions = const {},
    this.staleDeleteNoteIds = const [],
  });

  final int notebooks;
  final int notes;
  final int stale;
  final int deletedNotebooks;
  final int deletedNotes;
  final List<String> rejected;

  final Map<String, int> noteVersions;
  final List<String> staleDeleteNoteIds;

  // 后端 stale 也包含过期删除，单纯的删除冲突无需给同批正常写入留冲突副本。
  bool get hasConflict => stale > staleDeleteNoteIds.length || rejected.isNotEmpty;

  factory SyncApplied.fromJson(Map<String, dynamic>? j, {Map<String, int> noteVersions = const {}}) {
    final m = j ?? const {};
    return SyncApplied(
      noteVersions: noteVersions,
      staleDeleteNoteIds: ((m['staleDeleteNoteIds'] as List?) ?? const []).cast<String>(),
      notebooks: (m['notebooks'] as num?)?.toInt() ?? 0,
      notes: (m['notes'] as num?)?.toInt() ?? 0,
      stale: (m['stale'] as num?)?.toInt() ?? 0,
      deletedNotebooks: (m['deletedNotebooks'] as num?)?.toInt() ?? 0,
      deletedNotes: (m['deletedNotes'] as num?)?.toInt() ?? 0,
      rejected: ((m['rejected'] as List?) ?? const []).map((e) => e.toString()).toList(),
    );
  }
}

/// /api/search 命中项，对齐 _search_hit（main.py:2172）；content 已被服务端剥除。
class SearchHit {
  SearchHit({
    required this.id,
    required this.notebookId,
    required this.title,
    required this.snippet,
    required this.hitType,
    required this.tags,
    required this.updatedAt,
  });

  final String id;
  final String notebookId;
  final String title;
  final String snippet;
  final String hitType; // 标题 / 标签 / 正文
  final List<String> tags;
  final int updatedAt;

  factory SearchHit.fromJson(Map<String, dynamic> j) => SearchHit(
        id: j['id'] as String,
        notebookId: (j['notebookId'] ?? '') as String,
        title: (j['title'] ?? '') as String,
        snippet: (j['snippet'] ?? '') as String,
        hitType: (j['hitType'] ?? '') as String,
        tags: ((j['tags'] as List?) ?? const []).cast<String>(),
        updatedAt: (j['updatedAt'] as num?)?.toInt() ?? 0,
      );
}

/// GET /api/trash 条目（main.py:2411）。
class TrashItem {
  TrashItem({
    required this.id,
    required this.notebookId,
    required this.title,
    required this.tags,
    required this.deletedAt,
    required this.updatedAt,
    required this.charLen,
  });

  final String id;
  final String notebookId;
  final String title;
  final List<String> tags;
  final int deletedAt;
  final int updatedAt;
  final int charLen;

  factory TrashItem.fromJson(Map<String, dynamic> j) => TrashItem(
        id: j['id'] as String,
        notebookId: (j['notebookId'] ?? '') as String,
        title: (j['title'] ?? '') as String,
        tags: ((j['tags'] as List?) ?? const []).cast<String>(),
        deletedAt: (j['deletedAt'] as num?)?.toInt() ?? 0,
        updatedAt: (j['updatedAt'] as num?)?.toInt() ?? 0,
        charLen: (j['charLen'] as num?)?.toInt() ?? 0,
      );
}

/// GET /api/notes/{id}/revisions 列表项（main.py:2349）。
class Revision {
  Revision({required this.id, required this.title, required this.charLen, required this.createdAt});

  final int id;
  final String title;
  final int charLen;
  final int createdAt;

  factory Revision.fromJson(Map<String, dynamic> j) => Revision(
        id: (j['id'] as num).toInt(),
        title: (j['title'] ?? '') as String,
        charLen: (j['charLen'] as num?)?.toInt() ?? 0,
        createdAt: (j['createdAt'] as num?)?.toInt() ?? 0,
      );
}

/// GET /api/notes/{id}/revisions/{rid} 详情（含全文）。
class RevisionDetail {
  RevisionDetail({
    required this.id,
    required this.title,
    required this.content,
    required this.tags,
    required this.createdAt,
  });

  final int id;
  final String title;
  final String content;
  final List<String> tags;
  final int createdAt;

  factory RevisionDetail.fromJson(Map<String, dynamic> j) => RevisionDetail(
        id: (j['id'] as num).toInt(),
        title: (j['title'] ?? '') as String,
        content: (j['content'] ?? '') as String,
        tags: ((j['tags'] as List?) ?? const []).cast<String>(),
        createdAt: (j['createdAt'] as num?)?.toInt() ?? 0,
      );
}
