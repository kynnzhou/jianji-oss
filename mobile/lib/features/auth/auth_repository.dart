import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../core/api_client.dart';

/// 会话凭据存 Android Keystore 背书的私有存储；服务器地址列表非凭据，走 SharedPreferences。
class AuthRepository {
  AuthRepository({FlutterSecureStorage? storage})
      : _storage = storage ?? const FlutterSecureStorage();

  static const _kToken = 'jianji.token';
  static const _kServer = 'jianji.server';
  static const _kServerList = 'jianji.servers';
  static const _kUser = 'jianji.user'; // Round33 A3：非敏感身份缓存（离线冷启动免握手）

  final FlutterSecureStorage _storage;

  JianjiApi? _api;

  /// 全局共享的 API 实例（登录/恢复会话/登出共用同一 token 状态）。
  JianjiApi get api => _api ??= JianjiApi();

  Future<String?> readToken() => _storage.read(key: _kToken);

  Future<void> saveSession({required String token, required String serverUrl, JianjiUser? user}) async {
    await _storage.write(key: _kToken, value: token);
    api.token = token;
    await setSelectedServer(serverUrl);
    await rememberServer(serverUrl);
    // Round33 A3：缓存非敏感身份（id/name/displayName/role），断网冷启动凭它直接进主界面
    if (user != null) {
      await _storage.write(
          key: _kUser,
          value: jsonEncode({
            'id': user.id,
            'name': user.name,
            if (user.displayName != null) 'displayName': user.displayName,
            'role': user.role
          }));
    }
  }

  /// 离线恢复用的缓存身份；不存在/损坏返回 null（回退登录页现状）。
  Future<JianjiUser?> readCachedUser() async {
    final raw = await _storage.read(key: _kUser);
    if (raw == null || raw.isEmpty) return null;
    try {
      return JianjiUser.fromJson(jsonDecode(raw) as Map<String, dynamic>);
    } catch (_) {
      return null;
    }
  }

  /// Round33 A3：restore（token 恢复）成功时也刷新缓存——老用户升级后没走 login()
  /// 也有缓存可用，离线冷启动不至于被挡在登录页。
  Future<void> cacheUser(JianjiUser user) async {
    await _storage.write(
        key: _kUser,
        value: jsonEncode({
          'id': user.id,
          'name': user.name,
          if (user.displayName != null) 'displayName': user.displayName,
          'role': user.role
        }));
  }

  Future<void> clearSession() async {
    await _storage.delete(key: _kToken);
    await _storage.delete(key: _kUser);
    api.token = null;
  }

  Future<String?> selectedServer() async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.getString(_kServer);
  }

  Future<void> setSelectedServer(String url) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_kServer, url.trim());
    api.setBaseUrl(url.trim());
  }

  Future<List<String>> serverList() async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString(_kServerList);
    if (raw == null) return const [];
    try {
      return (jsonDecode(raw) as List).cast<String>();
    } on FormatException {
      return const [];
    }
  }

  /// 去重、最多保留 5 个历史地址（误触低成本：只增不删，删除在设置页）。
  Future<void> rememberServer(String url) async {
    final trimmed = url.trim();
    final prefs = await SharedPreferences.getInstance();
    final list = [trimmed, ...await serverList().then((l) => l.where((s) => s != trimmed))];
    await prefs.setString(_kServerList, jsonEncode(list.take(5).toList()));
  }
}
