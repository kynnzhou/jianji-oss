import 'dart:async';
import 'dart:convert';
import 'dart:io' show SocketException;

import 'package:cryptography/cryptography.dart';
import 'package:dio/dio.dart';

export 'update_dialog.dart' show showUpdateCheckDialog, kAndroidUpgradeSafetyPoints;
export 'update_download.dart' show downloadAndInstallApk;

/// R7 二/三期：应用内检查更新（契约 docs/updates-json.md）。
///
/// 检查：分波并发拉公开仓 latest/updates.json（国内无代理优先走短缓存镜像与多节点 jsDelivr，
/// 每源带严格连接/读取超时，先通过 ed25519 验签者胜出，杜绝无代理丢包时无限转圈）→ 版本比对。
/// 下载与弹窗已拆分至 update_download.dart / update_dialog.dart。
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
  UpdateService({
    Dio? dio,
    this.sourceTimeout = const Duration(seconds: 6),
    this.waveSize = 3,
    String? pubKeyHex,
  })  : _dio = dio ??
            Dio(BaseOptions(
              connectTimeout: const Duration(seconds: 4),
              receiveTimeout: const Duration(seconds: 5),
              sendTimeout: const Duration(seconds: 5),
              responseType: ResponseType.bytes,
            )),
        _pubKeyHex = pubKeyHex ?? defaultPubKeyHex;

  final Dio _dio;
  final Duration sourceTimeout;
  final int waveSize;
  final String _pubKeyHex;

  static const releasesUrl =
      'https://github.com/kynnzhou/jianji-release/releases';
  static const _maxResponseBytes = 256 * 1024;

  // 与仓库根 update-signing.public.key / backend/update_check.py 一致（门禁断言防漂移）。
  static const defaultPubKeyHex =
      '48ccd9ac0449030c62cdbe9d04673682cb6ced8ba9d8e50851dc59fd23a69762';
  // 与 backend/update_check.py 保持同序：国内无代理优先走短缓存镜像与多节点 jsDelivr，raw 垫底。
  static const _sources = <String>[
    'https://gh-proxy.com/https://raw.githubusercontent.com/kynnzhou/jianji-release/main/latest/updates.json',
    'https://gh-proxy.org/https://raw.githubusercontent.com/kynnzhou/jianji-release/main/latest/updates.json',
    'https://fastly.jsdelivr.net/gh/kynnzhou/jianji-release@main/latest/updates.json',
    'https://gcore.jsdelivr.net/gh/kynnzhou/jianji-release@main/latest/updates.json',
    'https://testingcf.jsdelivr.net/gh/kynnzhou/jianji-release@main/latest/updates.json',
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

  /// 面向用户的简洁源错误文案（避免吐出冗长 DioException 内部栈）。
  static String formatError(Object e) {
    if (e is TimeoutException) return '连接超时';
    if (e is DioException) {
      switch (e.type) {
        case DioExceptionType.connectionTimeout:
        case DioExceptionType.receiveTimeout:
        case DioExceptionType.sendTimeout:
          return '连接超时';
        case DioExceptionType.connectionError:
          return '网络不可达';
        case DioExceptionType.badResponse:
          return 'HTTP ${e.response?.statusCode ?? '异常'}';
        case DioExceptionType.cancel:
          return '已取消';
        default:
          if (e.error is SocketException) return '网络不可达';
          return '网络请求失败';
      }
    }
    if (e is SocketException) return '网络不可达';
    if (e is FormatException || e is TypeError) return '清单格式异常';
    final text = e.toString().replaceFirst(RegExp(r'^Exception:\s*'), '').trim();
    return text.isEmpty ? '未知错误' : text;
  }

  Future<List<int>> _getBytes(String url, {CancelToken? cancelToken}) async {
    final res = await _dio
        .get<List<int>>(
          url,
          cancelToken: cancelToken,
          options: Options(
            responseType: ResponseType.bytes,
            connectTimeout: const Duration(seconds: 4),
            receiveTimeout: const Duration(seconds: 5),
          ),
        )
        .timeout(sourceTimeout);
    final data = res.data;
    if (res.statusCode != 200 || data == null) {
      throw Exception('HTTP ${res.statusCode}');
    }
    if (data.length > _maxResponseBytes) {
      throw Exception('响应体积异常');
    }
    return data;
  }

  Future<UpdateCheckResult> _fetchAndVerify(
    String base,
    String currentVersion,
    SimplePublicKey pubKey, {
    CancelToken? cancelToken,
  }) async {
    final raw = await _getBytes(base, cancelToken: cancelToken);
    final sig =
        base64.decode(utf8.decode(await _getBytes('$base.sig', cancelToken: cancelToken)).trim());
    final valid = await _ed25519.verify(
      raw,
      signature: Signature(sig, publicKey: pubKey),
    );
    if (!valid) {
      throw Exception('验签失败（清单可能被篡改）');
    }
    final manifest = jsonDecode(utf8.decode(raw)) as Map<String, dynamic>;
    final version = manifest['version'] as String?;
    final files = manifest['files'];
    if (version == null || files is! Map || !files.containsKey('android_apk')) {
      throw Exception('清单结构异常');
    }
    final apk = files['android_apk'] as Map;
    final urls = (apk['urls'] as List<dynamic>? ?? const [])
        .whereType<String>()
        .toList();
    if (urls.isEmpty) {
      throw Exception('清单缺 APK 下载地址');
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
  }

  /// 同一波并发请求多个独立镜像，首个通过 ed25519 验签的结果立刻返回并取消其余在途请求。
  Future<({UpdateCheckResult? result, List<String> errors})> _checkWave(
    List<String> sources,
    String currentVersion,
    SimplePublicKey pubKey,
  ) {
    final completer =
        Completer<({UpdateCheckResult? result, List<String> errors})>();
    final waveCancel = CancelToken();
    final errors = List<String?>.filled(sources.length, null);
    var remaining = sources.length;

    for (var i = 0; i < sources.length; i++) {
      final idx = i;
      final url = sources[idx];
      final host = Uri.parse(url).host;
      final sourceCancel = CancelToken();
      waveCancel.whenCancel.whenComplete(() {
        if (!sourceCancel.isCancelled) sourceCancel.cancel('wave-resolved');
      });
      _fetchAndVerify(url, currentVersion, pubKey, cancelToken: sourceCancel)
          .timeout(
        sourceTimeout,
        onTimeout: () {
          if (!sourceCancel.isCancelled) sourceCancel.cancel('timeout');
          throw TimeoutException('连接超时', sourceTimeout);
        },
      )
          .then((res) {
        if (completer.isCompleted) return;
        completer.complete((result: res, errors: const <String>[]));
        if (!waveCancel.isCancelled) waveCancel.cancel('resolved');
      }).catchError((Object e) {
        if (completer.isCompleted) return;
        errors[idx] = '$host: ${formatError(e)}';
        remaining--;
        if (remaining == 0) {
          completer.complete((result: null, errors: errors.cast<String>()));
        }
      });
    }
    return completer.future;
  }

  Future<UpdateCheckResult> check({required String currentVersion}) async {
    final errors = <String>[];
    final pubKey = SimplePublicKey(_hexToBytes(_pubKeyHex), type: KeyPairType.ed25519);
    final step = waveSize < 1 ? 1 : waveSize;
    for (var i = 0; i < _sources.length; i += step) {
      final end = (i + step < _sources.length) ? i + step : _sources.length;
      final wave = _sources.sublist(i, end);
      final outcome = await _checkWave(wave, currentVersion, pubKey);
      if (outcome.result != null) return outcome.result!;
      errors.addAll(outcome.errors);
    }
    return UpdateCheckResult(
      ok: false,
      current: currentVersion,
      error: '无法连接更新源，请检查网络后重试，或前往 $releasesUrl 手动下载\n'
          '（${errors.join('；')}）',
    );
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
