import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:jianji_mobile/core/password_rule.dart';

/// 口令位数下限在安卓上只有一个来源，并且与服务端一致（服务端 MIN_PASS_LEN = 8）。
/// 此前注册页写 8、改密码页写 6：改密码时输 6 位本地放行，提交后才被服务端拒掉。
void main() {
  test('下限是 8 位，与服务端一致', () {
    expect(kMinPassLen, 8);
  });

  test('差一位就提示，刚好够长放行', () {
    expect(passLenError('a' * (kMinPassLen - 1)), '密码至少 8 位');
    expect(passLenError('a' * kMinPassLen), isNull);
    expect(passLenError('更长的密码也照样通过'), isNull);
  });

  test('空值与 null 都按不够长处理', () {
    expect(passLenError(''), '密码至少 8 位');
    expect(passLenError(null), '密码至少 8 位');
  });

  test('注册页与改密码页都引用这一个来源，没有再各写各的数字', () {
    final login = File('lib/features/auth/login_screen.dart').readAsStringSync();
    final settings = File('lib/features/settings/settings_screen.dart').readAsStringSync();
    for (final src in [login, settings]) {
      expect(src, contains("core/password_rule.dart'"));
      expect(src, isNot(contains('至少 6 位')), reason: '改密码页的旧写法');
      expect(src, isNot(contains('至少 8 位')), reason: '写死的数字应换成 \$kMinPassLen');
    }
    expect(login, contains('passLenError(v)'));
    expect(settings, contains('_new1.text.length < kMinPassLen'));
  });
}
