import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:cryptography/cryptography.dart';
import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/features/update/update_check.dart';

typedef _AdapterHandler = Future<ResponseBody> Function(
  RequestOptions options,
  CancelToken? cancelToken,
);

class _FakeAdapter implements HttpClientAdapter {
  _FakeAdapter(this.handler);

  final _AdapterHandler handler;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) {
    if (cancelFuture != null) {
      final completer = Completer<ResponseBody>();
      var done = false;
      cancelFuture.whenComplete(() {
        if (!done && !completer.isCompleted) {
          done = true;
          completer.completeError(
            DioException.requestCancelled(
              requestOptions: options,
              reason: 'cancelled',
            ),
          );
        }
      });
      handler(options, options.cancelToken).then((res) {
        if (!done && !completer.isCompleted) {
          done = true;
          completer.complete(res);
        }
      }, onError: (Object e) {
        if (!done && !completer.isCompleted) {
          done = true;
          completer.completeError(e);
        }
      });
      return completer.future;
    }
    return handler(options, options.cancelToken);
  }

  @override
  void close({bool force = false}) {}
}

Future<({String pubHex, Future<List<int>> Function(List<int>) sign})> _makeKeyPair() async {
  final pair = await Ed25519().newKeyPair();
  final pub = await pair.extractPublicKey();
  final pubHex = pub.bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join();
  return (
    pubHex: pubHex,
    sign: (List<int> raw) async {
      final sig = await Ed25519().sign(raw, keyPair: pair);
      return sig.bytes;
    },
  );
}

ResponseBody _bytesResponse(List<int> bytes, {int statusCode = 200}) =>
    ResponseBody.fromBytes(bytes, statusCode);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('同波首个源挂起时，第二源通过 ed25519 验签即立刻返回，不等待死源', () async {
    final kp = await _makeKeyPair();
    final manifest = utf8.encode(jsonEncode({
      'version': '1.0.99',
      'notes': '修复检查更新',
      'published_at': '2026-12-19T08:00:00Z',
      'files': {
        'android_apk': {
          'name': 'Jianji-Android-1.0.99.apk',
          'sha256': 'abc123',
          'urls': [
            'https://github.com/kynnzhou/jianji-release/releases/download/v1.0.99/Jianji-Android-1.0.99.apk',
            'https://gh-proxy.org/https://github.com/kynnzhou/jianji-release/releases/download/v1.0.99/Jianji-Android-1.0.99.apk',
          ],
        },
      },
    }));
    final sig = utf8.encode(base64.encode(await kp.sign(manifest)));

    final hanging = Completer<ResponseBody>();
    final dio = Dio();
    dio.httpClientAdapter = _FakeAdapter((opts, _) {
      if (opts.uri.host == 'gh-proxy.com') {
        return hanging.future; // 永远不返回，模拟无代理丢包挂死
      }
      if (opts.uri.host == 'gh-proxy.org') {
        if (opts.uri.path.endsWith('.sig')) return Future.value(_bytesResponse(sig));
        return Future.value(_bytesResponse(manifest));
      }
      return Future.error(DioException.connectionError(
        requestOptions: opts,
        reason: 'unreachable',
      ));
    });

    final sw = Stopwatch()..start();
    final res = await UpdateService(
      dio: dio,
      sourceTimeout: const Duration(seconds: 2),
      pubKeyHex: kp.pubHex,
    ).check(currentVersion: '1.0.46');
    sw.stop();

    expect(res.ok, isTrue);
    expect(res.updateAvailable, isTrue);
    expect(res.info?.latest, '1.0.99');
    expect(res.info?.apkMirrors.length, 1);
    // 首个源超时 2s，绝不应无限等待
    expect(sw.elapsed, lessThan(const Duration(seconds: 5)));
  });

  test('全部源超时或不可达时在有限时间内返回明确中文提示与手动发布页地址', () async {
    final kp = await _makeKeyPair();
    final dio = Dio();
    final never = Completer<ResponseBody>();
    dio.httpClientAdapter = _FakeAdapter((_, _) => never.future);

    final sw = Stopwatch()..start();
    final res = await UpdateService(
      dio: dio,
      sourceTimeout: const Duration(milliseconds: 60),
      waveSize: 3,
      pubKeyHex: kp.pubHex,
    ).check(currentVersion: '1.0.46');
    sw.stop();

    expect(res.ok, isFalse);
    expect(res.error, contains('连接超时'));
    expect(res.error, contains(UpdateService.releasesUrl));
    expect(res.error, contains('gh-proxy.com'));
    expect(res.error, contains('raw.githubusercontent.com'));
    // 7 个源按 waveSize=3 分 3 波 × 60ms，应远快于 2 秒结束
    expect(sw.elapsed, lessThan(const Duration(seconds: 2)));
  });

  test('被篡改的清单验签失败会被丢弃并自动回落到下一波合法源', () async {
    final kp = await _makeKeyPair();
    final other = await _makeKeyPair();
    final goodManifest = utf8.encode(jsonEncode({
      'version': '1.0.50',
      'notes': '正式版',
      'published_at': '2026-12-19T08:00:00Z',
      'files': {
        'android_apk': {
          'name': 'Jianji-Android-1.0.50.apk',
          'sha256': 'deadbeef',
          'urls': ['https://github.com/kynnzhou/jianji-release/releases/download/v1.0.50/Jianji-Android-1.0.50.apk'],
        },
      },
    }));
    final badManifest = utf8.encode(jsonEncode({
      'version': '9.9.9',
      'notes': '伪造',
      'files': {
        'android_apk': {
          'name': 'evil.apk',
          'sha256': '00',
          'urls': ['https://evil.example/evil.apk'],
        },
      },
    }));
    final goodSig = utf8.encode(base64.encode(await kp.sign(goodManifest)));
    final badSig = utf8.encode(base64.encode(await other.sign(badManifest)));

    final dio = Dio();
    dio.httpClientAdapter = _FakeAdapter((opts, _) {
      if (opts.uri.host == 'gcore.jsdelivr.net') {
        return Future.value(_bytesResponse(
          opts.uri.path.endsWith('.sig') ? goodSig : goodManifest,
        ));
      }
      return Future.value(_bytesResponse(
        opts.uri.path.endsWith('.sig') ? badSig : badManifest,
      ));
    });

    final res = await UpdateService(
      dio: dio,
      sourceTimeout: const Duration(seconds: 2),
      waveSize: 3,
      pubKeyHex: kp.pubHex,
    ).check(currentVersion: '1.0.46');

    expect(res.ok, isTrue);
    expect(res.info?.latest, '1.0.50');
  });

  test('formatError 输出业务易懂的中文错误文案', () {
    expect(UpdateService.formatError(TimeoutException('t')), '连接超时');
    expect(
      UpdateService.formatError(
        DioException(type: DioExceptionType.connectionTimeout, requestOptions: RequestOptions()),
      ),
      '连接超时',
    );
    expect(
      UpdateService.formatError(
        DioException(type: DioExceptionType.connectionError, requestOptions: RequestOptions()),
      ),
      '网络不可达',
    );
    expect(UpdateService.formatError(const FormatException('bad')), '清单格式异常');
  });
}
