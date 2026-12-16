// 2026-11 安全专项自查（低危）守卫：正文 / AI 回复里的链接点击只放行网页与邮件地址。
// 此前 markdown_widget 默认把链接原样交给系统——tel: / sms: / market: 与各类深链一点即被拉起。
// 规则 11：判定是纯函数，这里直接钉；接管后的配置用注入的「打开动作」验证，不碰真实系统。
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/safe_link.dart';
import 'package:markdown_widget/markdown_widget.dart';

void main() {
  group('isAllowedLink', () {
    test('放行网页与邮件地址（大小写、首尾空白不敏感）', () {
      for (final ok in [
        'https://example.com/a?b=1',
        'http://192.168.0.30:18000/x',
        'HTTPS://EXAMPLE.COM',
        'mailto:a@b.com',
        '  https://example.com  ',
      ]) {
        expect(isAllowedLink(ok), isTrue, reason: ok);
      }
    });

    test('拒绝电话、短信、应用市场、深链、脚本协议与协议相对地址', () {
      for (final bad in [
        'tel:10086',
        'sms:10086',
        'market://details?id=x',
        'jianji://quick?record=1',
        'intent://x#Intent;end',
        'javascript:alert(1)',
        'data:text/html,x',
        'file:///sdcard/x',
        'content://contacts/people/1',
        '//evil.example',
        '/\\evil.example',
        r'\\evil.example',
        '/relative/path',
        '#fragment',
        'ftp://x',
        '',
        '   ',
        'java\tscript:alert(1)',
        'xhttps://example.com',
      ]) {
        expect(isAllowedLink(bad), isFalse, reason: bad);
      }
    });
  });

  group('openAllowedLink', () {
    test('白名单外的地址不交给系统', () async {
      var calls = 0;
      Future<bool> launcher(Uri _) async {
        calls++;
        return true;
      }

      expect(await openAllowedLink('tel:10086', launcher: launcher), isFalse);
      expect(calls, 0);
    });

    test('白名单内的地址交给系统，并回传系统结果', () async {
      Uri? seen;
      expect(await openAllowedLink(' https://example.com ', launcher: (u) async {
        seen = u;
        return true;
      }), isTrue);
      expect(seen.toString(), 'https://example.com');
      expect(await openAllowedLink('https://example.com', launcher: (_) async => false), isFalse);
    });

    test('地址畸形时不抛出', () async {
      expect(await openAllowedLink('https://[::bad', launcher: (_) async => true), isFalse);
    });
  });

  group('safeMarkdownConfigWith', () {
    test('接管链接点击：白名单外拦下并通知，白名单内交给系统', () async {
      final opened = <String>[];
      var blocked = 0;
      for (final base in [MarkdownConfig.defaultConfig, MarkdownConfig.darkConfig]) {
        final cfg = safeMarkdownConfigWith(
          base,
          onBlocked: () => blocked++,
          launcher: (u) async {
            opened.add(u.toString());
            return true;
          },
        );
        expect(cfg.a.onTap, isNotNull, reason: '必须接管链接点击，否则库会直接交给系统');
        cfg.a.onTap!('tel:10086');
        cfg.a.onTap!('market://details?id=x');
        cfg.a.onTap!('https://example.com/page');
        await pumpEventQueue(); // 打开动作是异步的：等它跑完再断言
        // 其余配置沿用主题（接管只覆盖链接一项）
        expect(cfg.h1.style.fontSize, base.h1.style.fontSize);
        expect(cfg.hr.color, base.hr.color);
      }
      expect(blocked, 4);
      expect(opened, ['https://example.com/page', 'https://example.com/page']);
    });
  });
}
