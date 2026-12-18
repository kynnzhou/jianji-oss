import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/models.dart';
import 'package:jianji_mobile/features/search/search_screen.dart';
import 'package:jianji_mobile/features/update/update_check.dart';
import 'package:material_ui/material_ui.dart';

void main() {
  test('searchHitBadge maps semantic hitType to 语义命中', () {
    final scheme = ColorScheme.fromSeed(seedColor: const Color(0xFF0071E3));
    expect(searchHitBadge('语义', scheme).$1, '语义命中');
    expect(searchHitBadge('标题', scheme).$1, '标题命中');
    expect(searchHitBadge('标签', scheme).$1, '标签命中');
    expect(searchHitBadge('正文', scheme).$1, '正文命中');
    expect(searchHitBadge('', scheme).$1, '正文命中');
  });
  test('NoteDto and NotebookDto parse aiExcluded cleanly', () {
    final n1 = NoteDto.fromJson({
      'id': 'n1',
      'notebookId': 'nb1',
      'title': 't',
      'content': 'c',
      'tags': const <String>[],
      'createdAt': 1,
      'updatedAt': 2,
      'aiExcluded': true,
    });
    expect(n1.aiExcluded, isTrue);

    final n2 = NoteDto.fromJson({
      'id': 'n2',
      'notebookId': 'nb1',
      'title': 't',
      'content': 'c',
      'tags': const <String>[],
      'createdAt': 1,
      'updatedAt': 2,
    });
    expect(n2.aiExcluded, isFalse);

    final nb = NotebookDto.fromJson({'id': 'nb1', 'name': '机密本', 'createdAt': 1, 'aiExcluded': true});
    expect(nb.aiExcluded, isTrue);
  });

  test('Android upgrade safety points state backup and rollback boundaries', () {
    expect(kAndroidUpgradeSafetyPoints, isNotEmpty);
    final joined = kAndroidUpgradeSafetyPoints.join('\n');
    expect(joined, contains('同步'));
    expect(joined, contains('备份'));
    expect(joined, contains('回滚'));
  });
}
