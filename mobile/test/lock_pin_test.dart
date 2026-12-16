import 'dart:convert';

import 'package:cryptography/cryptography.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:jianji_mobile/features/lock/pin_store.dart';

void main() {
  test('PBKDF2 哈希往返：正确 PIN 通过、错误 PIN 拒绝、盐随机（同 PIN 不同哈希）', () async {
    final h1 = await pinHash('135790');
    final h2 = await pinHash('135790');
    expect(h1.startsWith('pbkdf2\$'), isTrue, reason: '新格式前缀');
    expect(h1, isNot(h2), reason: '随机盐：同一 PIN 两次哈希必不同');
    expect(await pinMatches(h1, '135790'), isTrue);
    expect(await pinMatches(h1, '135791'), isFalse);
  });

  test('旧格式（无盐 SHA-256）仍可验证——存量静默迁移的兼容面', () async {
    // 旧实现口径：sha256Hex(PIN) 直接入 SharedPreferences（jianji.appLock.pinSha）
    final legacy = await sha256Hex('246810');
    expect(legacy.startsWith('pbkdf2\$'), isFalse);
    expect(await pinMatches(legacy, '246810'), isTrue);
    expect(await pinMatches(legacy, '246811'), isFalse);
  });

  test('畸形存储值安全拒绝（不抛异常）', () async {
    expect(await pinMatches('pbkdf2\$garbage', '123456'), isFalse);
    expect(await pinMatches('pbkdf2\$a\$b', '123456'), isFalse);
    expect(await pinMatches('pbkdf2\$0\$AAA\$AAA', '123456'), isFalse, reason: 'iterations=0 非法');
  });

  test('PBKDF2 参数符合预期（12 万轮 / 32 字节输出）', () async {
    final h = await pinHash('000000');
    final parts = h.split('\$');
    expect(parts, hasLength(4));
    expect(int.parse(parts[1]), 120000);
    expect(base64Decode(parts[2]), hasLength(16), reason: '16 字节盐');
    expect(base64Decode(parts[3]), hasLength(32), reason: '256 位派生输出');
    // 与独立实现比对一次，防算法漂移
    final algo = Pbkdf2(macAlgorithm: Hmac.sha256(), iterations: 120000, bits: 256);
    final key = await algo.deriveKey(
        secretKey: SecretKey(utf8.encode('000000')), nonce: base64Decode(parts[2]));
    final bytes = await key.extractBytes();
    expect(base64Encode(bytes), parts[3], reason: '与独立 PBKDF2 实现比对一次，防算法漂移');
  });
}
