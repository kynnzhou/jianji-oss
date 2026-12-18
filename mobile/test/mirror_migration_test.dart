import 'dart:io';

import 'package:drift/native.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/data/app_database.dart';

void main() {
  test('镜像 v2 升级保留离线稿和旧墓碑，不为旧删除猜测版本', () async {
    final folder = await Directory.systemTemp.createTemp('jianji-mirror-');
    addTearDown(() => folder.delete(recursive: true));
    final file = File('${folder.path}/mirror.db');
    final before = AppDatabase(NativeDatabase(file));
    try {
      await before.customStatement(
        'ALTER TABLE notes DROP COLUMN delete_version',
      );
      await before.customStatement(
        'ALTER TABLE notes DROP COLUMN ai_excluded',
      );
      await before.customStatement(
        'ALTER TABLE notebooks DROP COLUMN ai_excluded',
      );
      await before.customStatement('''
        INSERT INTO notes (id, notebook_id, content, created_at, updated_at, dirty, deleted)
        VALUES ('draft', 'book', '离线稿', 1, 2, 1, 0), ('old', 'book', '旧笔记', 1, 3, 1, 1)
      ''');
      await before.customStatement('PRAGMA user_version = 2');
    } finally {
      await before.close();
    }
    final after = AppDatabase(NativeDatabase(file));
    addTearDown(after.close);
    final rows = await after.select(after.notes).get();
    expect(rows, hasLength(2));
    expect(rows.singleWhere((n) => n.id == 'draft').content, '离线稿');
    expect(rows.every((n) => n.dirty == 1), isTrue);
    final old = rows.singleWhere((n) => n.id == 'old');
    expect(old.deleted, 1);
    expect(old.deleteVersion, isNull);
    expect(old.aiExcluded, 0);
    expect(
      (await after.customSelect('PRAGMA user_version').getSingle())
          .data
          .values
          .single,
      4,
    );
  });
}
