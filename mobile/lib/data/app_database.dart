import 'package:drift/drift.dart';
import 'package:drift_flutter/drift_flutter.dart';

part 'app_database.g.dart';

/// 笔记镜像表。字段严格对齐后端 row_to_note（main.py:947）：
/// id/notebookId/title/content/tags/createdAt/updatedAt/titleEdited/pinned。
/// dirty/deleted 是本地待回写标记（对齐 store.js 的 dirty 集合语义）。
class Notes extends Table {
  TextColumn get id => text()();
  TextColumn get notebookId => text()();
  TextColumn get title => text().withDefault(const Constant(''))();
  TextColumn get content => text().withDefault(const Constant(''))();
  /// JSON 编码的 `List<String>`（后端 tags 即字符串数组）
  TextColumn get tags => text().withDefault(const Constant('[]'))();
  IntColumn get titleEdited => integer().withDefault(const Constant(0))();
  IntColumn get createdAt => integer()();
  IntColumn get updatedAt => integer()();
  IntColumn get pinned => integer().withDefault(const Constant(0))();
  /// Round63：单篇「不参与 AI」本地镜像标记
  IntColumn get aiExcluded => integer().withDefault(const Constant(0))();
  /// 1=本地有未回写改动；0=与服务端一致
  IntColumn get dirty => integer().withDefault(const Constant(0))();
  /// 1=本地已删除待回写墓碑；0=正常
  IntColumn get deleted => integer().withDefault(const Constant(0))();
  /// 墓碑保留删除前的版本；updatedAt 单独标识本次删除。旧库墓碑缺版本时由服务端拒绝并重新对账。
  IntColumn get deleteVersion => integer().nullable()();

  @override
  Set<Column> get primaryKey => {id};
}

/// 笔记本镜像表，对齐 row_to_notebook（main.py:943）：id/name/createdAt。
class Notebooks extends Table {
  TextColumn get id => text()();
  TextColumn get name => text()();
  IntColumn get createdAt => integer()();
  IntColumn get aiExcluded => integer().withDefault(const Constant(0))();
  IntColumn get dirty => integer().withDefault(const Constant(0))();
  IntColumn get deleted => integer().withDefault(const Constant(0))();

  @override
  Set<Column> get primaryKey => {id};
}

/// 冲突副本：服务端按 updated_at 守卫丢弃陈旧写时，本机版内容留存于此，
/// 供用户在「保留两份 / 覆盖 / 丢弃」三选项中处置（绝不静默丢，红线 10）。
class ConflictNotes extends Table {
  TextColumn get id => text()();
  TextColumn get notebookId => text()();
  TextColumn get title => text()();
  TextColumn get content => text()();
  TextColumn get tags => text().withDefault(const Constant('[]'))();
  IntColumn get localUpdatedAt => integer()();
  IntColumn get serverUpdatedAt => integer()();
  IntColumn get savedAt => integer()();

  @override
  Set<Column> get primaryKey => {id};
}

/// 本地键值元数据（审计 H3）：owner_user_id=镜像归属账号（登录成功时写入，
/// 换账号登录即全清镜像，防 A 的脏行以 B 身份回推）；pending_wipe=登出清库
/// 失败的补做标记，下次登录检测到即先清再拉。
class AppMeta extends Table {
  TextColumn get k => text()();
  TextColumn get v => text()();

  @override
  Set<Column> get primaryKey => {k};
}

@DriftDatabase(tables: [Notes, Notebooks, ConflictNotes, AppMeta])
class AppDatabase extends _$AppDatabase {
  AppDatabase([QueryExecutor? executor]) : super(executor ?? driftDatabase(name: 'jianji_mirror'));

  @override
  int get schemaVersion => 4;

  @override
  MigrationStrategy get migration => MigrationStrategy(
        onCreate: (m) => m.createAll(),
        onUpgrade: (m, from, to) async {
          if (from < 2) await m.create(appMeta); // v1 老库补建元数据表
          if (from < 3) await m.addColumn(notes, notes.deleteVersion);
          if (from < 4) {
            await m.addColumn(notes, notes.aiExcluded);
            await m.addColumn(notebooks, notebooks.aiExcluded);
          }
        },
      );
}
