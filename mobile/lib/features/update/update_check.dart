import 'dart:convert';

import 'package:cryptography/cryptography.dart';
import 'package:dio/dio.dart';

export 'update_dialog.dart' show showUpdateCheckDialog, kAndroidUpgradeSafetyPoints;
export 'update_download.dart' show downloadAndInstallApk;

/// R7 二/三期：应用内检查更新（契约 docs/updates-json.md）。
///
/// 检查：拉公开仓 latest/updates.json → ed25519 验签（公钥内置，与后端/仓库公钥文件
/// 一致，门禁断言防漂移）→ 版本比对。下载与弹窗已拆分至 update_download.dart / update_dialog.dart。
class UpdateInfo {
  const UpdateInfo({
    required this.latest,
    required this.notes,
    required this.apkUrl,
    required this.apkSha256,
    this.apkMirrors = const [],
    this.publishedAt,
  });

  final String latest;
  final String notes;
  final String apkUrl;
  final String apkSha256;
  final List<String> apkMirrors;
  final String? publishedAt;
}

class UpdateCheckResult {
  const UpdateCheckResult({
    required this.ok,
    required this.current,
    this.updateAvailable = false,
    this.info,
    this.error,
  });

  final bool ok;
  final String current;
  final bool updateAvailable;
  final UpdateInfo? info;
  final String? error;
}

class UpdateService {
  UpdateService({Dio? dio}) : _dio = dio ?? Dio();

  final Dio _dio;

  // 与仓库根 update-signing.public.key / backend/update_check.py 一致（门禁断言防漂移）。
  static const _pubKeyHex =
      '48ccd9ac0449030c62cdbe9d04673682cb6ced8ba9d8e50851dc59fd23a69762';
  static const _sources = <String>[
    'https://cdn.jsdelivr.net/gh/kynnzhou/jianji-release@main/latest/updates.json',
    'https://raw.githubusercontent.com/kynnzhou/jianji-release/main/latest/updates.json',
  ];

  final _ed25519 = Ed25519();

  static List<int> _hexToBytes(String hex) {
    final out = <int>[];
    for (var i = 0; i + 1 < hex.length; i += 2) {
      out.add(int.parse(hex.substring(i, i + 2), radix: 16));
    }
    return out;
  }

  static List<int> _semver(String v) {
    final nums = RegExp(r'\d+')
        .allMatches(v)
        .take(3)
        .map((m) => int.tryParse(m.group(0) ?? '') ?? 0)
        .toList();
    while (nums.length < 3) {
      nums.add(0);
    }
    return nums;
  }

  Future<List<int>> _getBytes(String url) async {
    final res = await _dio.get<List<int>>(
      url,
      options: Options(responseType: ResponseType.bytes),
    );
    final data = res.data;
    if (res.statusCode != 200 || data == null) {
      throw Exception('HTTP ${res.statusCode}');
    }
    return data;
  }

  Future<UpdateCheckResult> check({required String currentVersion}) async {
    final errors = <String>[];
    final pubKey = SimplePublicKey(_hexToBytes(_pubKeyHex), type: KeyPairType.ed25519);
    for (final base in _sources) {
      final host = Uri.parse(base).host;
      try {
        final raw = await _getBytes(base);
        final sig = base64.decode(utf8.decode(await _getBytes('$base.sig')).trim());
        final valid = await _ed25519.verify(
          raw,
          signature: Signature(sig, publicKey: pubKey),
        );
        if (!valid) {
          errors.add('$host: 验签失败（清单可能被篡改）');
          continue;
        }
        final manifest = jsonDecode(utf8.decode(raw)) as Map<String, dynamic>;
        final version = manifest['version'] as String?;
        final files = manifest['files'];
        if (version == null || files is! Map || !files.containsKey('android_apk')) {
          errors.add('$host: 清单结构异常');
          continue;
        }
        final apk = files['android_apk'] as Map;
        final urls = (apk['urls'] as List<dynamic>? ?? const [])
            .whereType<String>()
            .toList();
        if (urls.isEmpty) {
          errors.add('$host: 清单缺 APK 下载地址');
          continue;
        }
        final latest = version;
        return UpdateCheckResult(
          ok: true,
          current: currentVersion,
          updateAvailable: _semver(latest).join('.') != currentVersion &&
              _compareSemver(latest, currentVersion) > 0,
          info: UpdateInfo(
            latest: latest,
            notes: (manifest['notes'] as String?) ?? '',
            apkUrl: urls.first,
            apkSha256: (apk['sha256'] as String?) ?? '',
            apkMirrors: urls.skip(1).toList(),
            publishedAt: _formatDate(manifest['published_at'] as String?),
          ),
        );
      } catch (e) {
        errors.add('$host: $e');
      }
    }
    return UpdateCheckResult(
        ok: false, current: currentVersion, error: errors.join('；'));
  }

  static int _compareSemver(String a, String b) {
    final pa = _semver(a);
    final pb = _semver(b);
    for (var i = 0; i < 3; i++) {
      if (pa[i] != pb[i]) return pa[i].compareTo(pb[i]);
    }
    return 0;
  }

  static String? _formatDate(String? iso) {
    if (iso == null || iso.isEmpty) return null;
    final d = DateTime.tryParse(iso);
    if (d == null) return null;
    final m = d.month.toString().padLeft(2, '0');
    final day = d.day.toString().padLeft(2, '0');
    return '${d.year}-$m-$day';
  }
}
