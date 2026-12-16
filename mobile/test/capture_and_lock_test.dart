import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/features/capture/capture_text.dart';

void main() {
  group('parseCaptureTags', () {
    test('提取 #标签 并去重、保留出现序（标签不带 # 前缀）', () {
      expect(parseCaptureTags('记一下 #工作 和 #灵感，#工作 重复'), ['工作', '灵感']);
    });
    test('行首/空白才触发，标点与空白止标签', () {
      expect(parseCaptureTags('前缀#不算 是#标签'), []);
      expect(parseCaptureTags('#开头也行'), ['开头也行']);
      expect(parseCaptureTags('a #tag。后缀'), ['tag']);
    });
    test('空文本与无标签文本', () {
      expect(parseCaptureTags(''), isEmpty);
      expect(parseCaptureTags('普通一句话'), isEmpty);
    });
  });

  group('deriveCaptureTitle', () {
    test('取首个非空行并剥 # 语法与 #标签', () {
      expect(deriveCaptureTitle('\n\n# 标题行 #标签\n正文'), '标题行');
      expect(deriveCaptureTitle('##二级标题'), '二级标题');
    });
    test('无有效行回退「无标题笔记」', () {
      expect(deriveCaptureTitle('   \n#标签-only'), isNot(''));
      expect(deriveCaptureTitle(''), '无标题笔记');
    });
    test('超 40 字截断', () {
      final long = 'x' * 50;
      expect(deriveCaptureTitle(long).length, 40);
    });
  });

  group('firstUrlIn', () {
    test('取首个 URL，中文标点截断', () {
      expect(firstUrlIn('看这个 https://a.b/c?x=1，很好'), 'https://a.b/c?x=1');
      expect(firstUrlIn('没有链接'), isNull);
    });
  });

  group('shouldLockOnResume（生物锁重锁判定）', () {
    test('未开启永不锁', () {
      expect(shouldLockOnResume(enabled: false, mode: 0, hiddenElapsedMs: 0), isFalse);
    });
    test('立即档：任何切回都锁', () {
      expect(shouldLockOnResume(enabled: true, mode: 0, hiddenElapsedMs: 100), isTrue);
    });
    test('1 分钟档：阈值边界', () {
      expect(shouldLockOnResume(enabled: true, mode: 1, hiddenElapsedMs: 59 * 1000), isFalse);
      expect(shouldLockOnResume(enabled: true, mode: 1, hiddenElapsedMs: 60 * 1000), isTrue);
    });
    test('5 分钟档：阈值边界', () {
      expect(shouldLockOnResume(enabled: true, mode: 2, hiddenElapsedMs: 299 * 1000), isFalse);
      expect(shouldLockOnResume(enabled: true, mode: 2, hiddenElapsedMs: 300 * 1000), isTrue);
    });
    test('仅冷启：resume 永不锁（冷启由 LockGate 初始态承担）', () {
      expect(shouldLockOnResume(enabled: true, mode: 3, hiddenElapsedMs: 10 * 60 * 1000), isFalse);
    });
  });
}
