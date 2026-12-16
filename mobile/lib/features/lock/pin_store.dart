/// 应用锁的 PIN 存储与校验（纯逻辑，无 UI；Round49 从 lock.dart 拆出，守 300 行规则）。
/// PIN 存储（2026-10-11 OWASP 审计 #5）：flutter_secure_storage（Android Keystore
/// 硬件保护）+ PBKDF2 加盐派生；旧版「无盐 SHA-256 存 SharedPreferences」的存量在
/// 首次解锁成功时静默迁移，无感升级。
library;

import 'dart:convert';
import 'dart:math';

import 'package:cryptography/cryptography.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

const _kEnabled = 'jianji.appLock.enabled';
const _kMode = 'jianji.appLock.mode';
const _kPin = 'jianji.appLock.pin';          // PBKDF2 格式，存 secure_storage（Keystore 保护）
const _kPinLegacy = 'jianji.appLock.pinSha'; // 旧版：无盐 SHA-256，SharedPreferences——只读迁移源

final _pinPbkdf2 = Pbkdf2(macAlgorithm: Hmac.sha256(), iterations: 120000, bits: 256);

/// 旧版口径（迁移比对用）：无盐 SHA-256，勿再用于新写入。
Future<String> sha256Hex(String s) async {
  final d = await Sha256().hash(utf8.encode(s));
  return d.bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();
}

/// PIN 存储形态：`pbkdf2$<iterations>$<saltB64>$<hashB64>`——随机盐 + 12 万轮派生，
/// 6 位 PIN 的低熵空间靠轮数抬价，root 离线爆破成本不再是「每秒百万次」级。
Future<String> pinHash(String pin) async {
  final salt = List<int>.generate(16, (_) => Random.secure().nextInt(256));
  final key = await _pinPbkdf2.deriveKey(secretKey: SecretKey(utf8.encode(pin)), nonce: salt);
  final hash = await key.extractBytes();
  return 'pbkdf2\$${_pinPbkdf2.iterations}\$${base64Encode(salt)}\$${base64Encode(hash)}';
}

/// 常量时间比较：逐字节异或累积，避免逐字节提前返回的时序侧信道。
bool _constantTimeEquals(List<int> a, List<int> b) {
  if (a.length != b.length) return false;
  var diff = 0;
  for (var i = 0; i < a.length; i++) {
    diff |= a[i] ^ b[i];
  }
  return diff == 0;
}

/// 校验 PIN 与存储形态是否匹配（旧格式 = 无盐 SHA-256，兼容存量）。
/// 畸形存储值（错段数/坏 base64/非法轮数）一律安全返回 false，不抛异常。
Future<bool> pinMatches(String stored, String pin) async {
  if (stored.startsWith('pbkdf2\$')) {
    final parts = stored.split('\$');
    if (parts.length != 4) return false;
    final iters = int.tryParse(parts[1]);
    if (iters == null || iters < 1) return false;
    final List<int> salt;
    final List<int> expect;
    try {
      salt = base64Decode(parts[2]);
      expect = base64Decode(parts[3]);
    } on FormatException {
      return false;
    }
    final algo = Pbkdf2(macAlgorithm: Hmac.sha256(), iterations: iters, bits: expect.length * 8);
    final key = await algo.deriveKey(secretKey: SecretKey(utf8.encode(pin)), nonce: salt);
    return _constantTimeEquals(await key.extractBytes(), expect);
  }
  return await sha256Hex(pin) == stored; // 旧格式：迁移前存量
}

class AppLockPrefs {
  static const _secure = FlutterSecureStorage();

  Future<bool> readEnabled() async => (await SharedPreferences.getInstance()).getBool(_kEnabled) ?? false;
  Future<int> readMode() async => (await SharedPreferences.getInstance()).getInt(_kMode) ?? 1;

  /// 读 PIN 校验值：优先 secure_storage 新格式；无则回落旧 SharedPreferences 格式
  /// （返回旧格式时调用方应在验证成功后调 [upgradePin] 静默迁移）。
  Future<String?> readPin() async {
    final v = await _secure.read(key: _kPin);
    if (v != null) return v;
    return (await SharedPreferences.getInstance()).getString(_kPinLegacy);
  }

  /// 新写一律 PBKDF2 + secure_storage，并清掉旧格式残留。
  Future<void> writePin(String pin) async {
    await _secure.write(key: _kPin, value: await pinHash(pin));
    await (await SharedPreferences.getInstance()).remove(_kPinLegacy);
  }

  /// 旧格式存量在首次解锁成功时的静默迁移：同一 PIN 重新派生入 secure_storage。
  Future<void> upgradePin(String pin) => writePin(pin);

  Future<void> clearPin() async {
    await _secure.delete(key: _kPin);
    await (await SharedPreferences.getInstance()).remove(_kPinLegacy);
  }

  Future<void> write({bool? enabled, int? mode}) async {
    final p = await SharedPreferences.getInstance();
    if (enabled != null) await p.setBool(_kEnabled, enabled);
    if (mode != null) await p.setInt(_kMode, mode);
  }
}
