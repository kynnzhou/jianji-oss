import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/features/notes/editor_undo.dart';

void main() {
  group('EditorUndoStack 打字合并', () {
    test('合并窗口内连续输入只算一步', () {
      final s = EditorUndoStack(initial: '');
      s.onUserChange('a', 1, 1, nowMs: 1000);
      s.onUserChange('ab', 2, 2, nowMs: 1200);
      s.onUserChange('abc', 3, 3, nowMs: 1400);
      expect(s.canUndo, isTrue);
      expect(s.undo(), ('', 0, 0)); // 一步回到空
      expect(s.canUndo, isFalse);
    });

    test('超窗输入开启新步（两次撤销到两个落点）', () {
      final s = EditorUndoStack(initial: '');
      s.onUserChange('a', 1, 1, nowMs: 1000);
      s.onUserChange('ab', 2, 2, nowMs: 1200);
      s.onUserChange('abc', 3, 3, nowMs: 2500); // 超 600ms 窗
      expect(s.undo(), ('ab', 2, 2));
      expect(s.undo(), ('', 0, 0));
      expect(s.canUndo, isFalse);
    });

    test('纯光标移动不产生新步', () {
      final s = EditorUndoStack(initial: 'abc');
      s.onUserChange('abc', 0, 0, nowMs: 1000);
      s.onUserChange('abc', 3, 3, nowMs: 2000);
      expect(s.canUndo, isFalse);
      expect(s.current, ('abc', 3, 3));
    });
  });

  group('EditorUndoStack 格式操作', () {
    test('checkpoint→applyResult：一步撤销回操作前，redo 往返', () {
      final s = EditorUndoStack(initial: '正文');
      s.checkpoint('正文', 2, 2);
      s.applyResult('**正文**', 2, 8);
      expect(s.undo(), ('正文', 2, 2));
      expect(s.canRedo, isTrue);
      expect(s.redo(), ('**正文**', 2, 8));
      expect(s.canRedo, isFalse);
    });

    test('打字→格式→打字 混合序列撤销落点正确', () {
      final s = EditorUndoStack(initial: '');
      s.onUserChange('你好', 2, 2, nowMs: 1000);
      s.checkpoint('你好', 2, 2);
      s.applyResult('**你好**', 2, 8);
      s.onUserChange('**你好**世界', 8, 8, nowMs: 5000); // 超窗新步
      expect(s.undo(), ('**你好**', 2, 8));
      expect(s.undo(), ('你好', 2, 2));
      expect(s.undo(), ('', 0, 0));
      expect(s.canUndo, isFalse);
    });

    test('新分支（操作后）清空重做栈', () {
      final s = EditorUndoStack(initial: 'a');
      s.checkpoint('a', 1, 1);
      s.applyResult('ab', 2, 2);
      s.undo();
      expect(s.canRedo, isTrue);
      s.onUserChange('ax', 2, 2, nowMs: 9000); // 撤销后走新路径
      expect(s.canRedo, isFalse);
    });

    test('栈深上限：超出丢最旧', () {
      final s = EditorUndoStack(initial: '', limit: 3);
      for (var i = 0; i < 6; i++) {
        s.checkpoint('$i', 1, 1);
        s.applyResult('$i!', 2, 2);
      }
      // 6 步只留最后 3 步：undo 三次后必空
      expect(s.undo(), isNotNull);
      expect(s.undo(), isNotNull);
      expect(s.undo(), isNotNull);
      expect(s.canUndo, isFalse);
    });

    test('reset 清空全部', () {
      final s = EditorUndoStack(initial: 'a');
      s.checkpoint('a', 1, 1);
      s.applyResult('ab', 2, 2);
      s.reset('新内容');
      expect(s.canUndo, isFalse);
      expect(s.canRedo, isFalse);
      expect(s.current, ('新内容', 0, 0));
    });
  });
}
