import 'package:drift/drift.dart' show Value;
import 'package:drift/native.dart';
import 'package:material_ui/material_ui.dart' show TextSelection;
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/data/app_database.dart';
import 'package:jianji_mobile/features/notes/editor_draft.dart';
import 'package:jianji_mobile/sync/sync_engine.dart';

import 'sync_engine_test.dart' show FakeApi;

/// Round42 PC→安卓同步盲区：EditorDraft 远端行监听（构造器自动启动）的
/// 安全重载闸。四条：①草稿干净 + 远端新内容 → 重载（含光标 clamp）；
/// ②行 dirty=1（本机改动待回写）→ 不动；③localSaved=false（防抖中）→ 不动；
/// ④push 清脏回声（行内容与草稿全等）→ 不动（version 不 bump）。

void main() {
  late AppDatabase db;
  late FakeApi api;
  late SyncEngine engine;

  setUp(() {
    db = AppDatabase(NativeDatabase.memory());
    api = FakeApi();
    engine = SyncEngine(api, db);
  });

  tearDown(() async {
    engine.dispose();
    await db.close();
  });

  Future<void> insertSeed() => db.into(db.notes).insert(NotesCompanion.insert(
        id: 'n1',
        notebookId: 'nb1',
        title: const Value('标题一'),
        content: const Value('v1'),
        tags: const Value('["x"]'),
        createdAt: 1000,
        updatedAt: 2000,
        dirty: const Value(0),
      ));

  Future<void> updateRow({
    String? content,
    String? title,
    int? updatedAt,
    int? dirty,
  }) =>
      (db.update(db.notes)..where((t) => t.id.equals('n1'))).write(NotesCompanion(
        content: content == null ? const Value.absent() : Value(content),
        title: title == null ? const Value.absent() : Value(title),
        updatedAt: updatedAt == null ? const Value.absent() : Value(updatedAt),
        dirty: dirty == null ? const Value.absent() : Value(dirty),
      ));

  Future<EditorDraft> makeDraft() async {
    await insertSeed();
    final draft = EditorDraft(
      engine: engine,
      db: db,
      nbAtOpen: 'nb1',
      existingNoteId: 'n1',
    );
    await draft.loadExisting();
    addTearDown(draft.dispose);
    return draft;
  }

  test('① 草稿干净 + 远端新内容 → 编辑器重载（光标 clamp 进新长度）', () async {
    final draft = await makeDraft();
    draft.content.selection = TextSelection.collapsed(offset: 2);
    await updateRow(content: '远端新内容', title: '远端标题', updatedAt: 3000, dirty: 0);
    await Future<void>.delayed(const Duration(milliseconds: 150));
    expect(draft.content.text, '远端新内容');
    expect(draft.title.text, '远端标题');
    expect(draft.updatedAt, 3000);
    expect(draft.content.selection.baseOffset, lessThanOrEqualTo('远端新内容'.length));
  });

  test('② 行 dirty=1（本机改动待回写）→ 不覆盖草稿', () async {
    final draft = await makeDraft();
    await updateRow(content: '别人的版本', dirty: 1);
    await Future<void>.delayed(const Duration(milliseconds: 150));
    expect(draft.content.text, 'v1');
  });

  test('③ localSaved=false（防抖中）→ 不覆盖', () async {
    final draft = await makeDraft();
    draft.scheduleSave(); // 有未落库改动
    addTearDown(draft.cancelPending);
    await updateRow(content: '并发到达的远端版', dirty: 0);
    await Future<void>.delayed(const Duration(milliseconds: 150));
    expect(draft.content.text, 'v1');
  });

  test('④ push 清脏回声（行内容与草稿全等）→ 不动（save 后 version 不再 bump）', () async {
    final draft = await makeDraft();
    draft.content.text = '本机新写的内容';
    draft.scheduleSave();
    await draft.save();
    final vBase = draft.version.value; // save 自身的 bump 是既有行为，基线取 save 后
    await updateRow(dirty: 0); // 模拟 push 成功清脏：内容不变
    await Future<void>.delayed(const Duration(milliseconds: 150));
    expect(draft.content.text, '本机新写的内容');
    expect(draft.version.value, vBase, reason: '全等回声不得触发重载');
  });
}
