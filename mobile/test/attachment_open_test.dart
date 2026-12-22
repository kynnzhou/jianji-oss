// 2026-12-22 飞牛商店审核整改：附件要登录才能下载后，安卓端改为应用内带令牌下载再打开。
// 这里钉三件事：原文件名解析与清洗（纯函数）、失败原因的人话（纯函数）、
// 下载请求确实带着登录令牌且只发给当前服务器（假网络适配器，不碰真实网络）。
import 'dart:io';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/api_client.dart';
import 'package:jianji_mobile/core/attachment_open.dart';

const _base = 'http://192.168.0.30:8000';
const _own = '$_base/attachments/202612/0123456789abcdef0123456789abcdef.pdf';

void main() {
  group('displayNameFromDisposition', () {
    test('认 RFC 5987 的 UTF-8 百分号编码原名', () {
      final encoded = Uri.encodeComponent('会议纪要 2026.pdf');
      expect(displayNameFromDisposition("attachment; filename*=UTF-8''$encoded"), '会议纪要 2026.pdf');
    });

    test('认普通 filename（带引号与不带）', () {
      expect(displayNameFromDisposition('attachment; filename="report.pdf"'), 'report.pdf');
      expect(displayNameFromDisposition('attachment; filename=notes.txt'), 'notes.txt');
    });

    test('取不到就返回 null；编码坏了退回普通 filename', () {
      expect(displayNameFromDisposition(null), isNull);
      expect(displayNameFromDisposition('attachment'), isNull);
      expect(displayNameFromDisposition("attachment; filename*=UTF-8''%E6%%A"), isNull);
      expect(displayNameFromDisposition("attachment; filename*=UTF-8''%zz; filename=ok.pdf"), 'ok.pdf');
    });
  });

  group('safeAttachmentFileName', () {
    test('去掉路径分隔符、控制字符、首尾点与 ..', () {
      expect(safeAttachmentFileName('../../etc/passwd', 'disk.pdf'), 'etc_passwd');
      expect(safeAttachmentFileName('a/b\\c.txt', 'disk.pdf'), 'a_b_c.txt');
      expect(safeAttachmentFileName('.hidden.', 'disk.pdf'), 'hidden');
      expect(safeAttachmentFileName('名\u0000字.txt', 'disk.pdf'), '名字.txt');
      expect(safeAttachmentFileName('讲..义..v2.pdf', 'disk.pdf'), '讲_义_v2.pdf');
    });

    test('空名回退到磁盘文件名；过长的名字截短但留着扩展名', () {
      expect(safeAttachmentFileName('', 'disk.pdf'), 'disk.pdf');
      expect(safeAttachmentFileName('   ', 'disk.pdf'), 'disk.pdf');
      expect(safeAttachmentFileName('/', 'disk.pdf'), 'disk.pdf');
      final long = 'x' * 200;
      final cut = safeAttachmentFileName('$long.pdf', 'disk.pdf');
      expect(cut.length, 84);
      expect(cut.endsWith('.pdf'), isTrue);
    });
  });

  group('attachmentFailureText', () {
    test('401 / 404 / 403 给对应的人话，其余带服务器原话', () {
      expect(attachmentFailureText(ApiFailure('未登录或会话已失效', statusCode: 401)), '登录已失效，请重新登录后再打开');
      expect(attachmentFailureText(ApiFailure('Not Found', statusCode: 404)), '附件不存在或无权查看');
      expect(attachmentFailureText(ApiFailure('Forbidden', statusCode: 403)), '没有权限打开这个附件');
      expect(attachmentFailureText(ApiFailure('服务器响应超时', statusCode: 502)), '附件下载失败：服务器响应超时');
    });
  });

  group('JianjiApi.attachmentDownloadTo', () {
    late Directory tmp;
    late _FakeAdapter adapter;

    setUp(() {
      tmp = Directory.systemTemp.createTempSync('jianji-att-open-');
      adapter = _FakeAdapter();
    });

    tearDown(() {
      if (tmp.existsSync()) tmp.deleteSync(recursive: true);
    });

    test('带登录令牌下载当前服务器上的附件，写盘并回传原文件名头', () async {
      final dio = Dio()..httpClientAdapter = adapter;
      final api = JianjiApi(dio: dio)
        ..setBaseUrl(_base)
        ..token = 'tok1';
      final save = '${tmp.path}${Platform.pathSeparator}a.pdf';
      final disposition =
          await api.attachmentDownloadTo(_own, save, onProgress: (_, _) {});

      final request = adapter.requests.single;
      expect(request.uri.toString(), _own);
      expect(request.headers['X-Auth-Token'], 'tok1');
      expect(request.headers['content-disposition'], isNull, reason: '请求里不该带这个头');
      expect(disposition, "attachment; filename*=UTF-8''report.pdf");
      expect(File(save).readAsBytesSync(), _body);
    });

    test('不是当前服务器上的附件：不发请求、不带令牌出去', () async {
      final dio = Dio()..httpClientAdapter = adapter;
      final api = JianjiApi(dio: dio)
        ..setBaseUrl(_base)
        ..token = 'tok1';
      final save = '${tmp.path}${Platform.pathSeparator}b.pdf';
      await expectLater(
          api.attachmentDownloadTo('https://evil.example/attachments/202612/x.pdf', save),
          throwsA(isA<ApiFailure>()));
      expect(adapter.requests, isEmpty, reason: '令牌绝不跟着外链发出去');
      expect(File(save).existsSync(), isFalse);
    });

    test('服务器回 404 → ApiFailure 带 404，不落半截文件', () async {
      adapter.status = 404;
      final dio = Dio()..httpClientAdapter = adapter;
      final api = JianjiApi(dio: dio)
        ..setBaseUrl(_base)
        ..token = 'tok1';
      final save = '${tmp.path}${Platform.pathSeparator}c.pdf';
      try {
        await api.attachmentDownloadTo(_own, save);
        fail('应当抛出 ApiFailure');
      } on ApiFailure catch (e) {
        expect(e.statusCode, 404);
      }
    });
  });
}

final _body = Uint8List.fromList(List.generate(2048, (i) => i % 251));

/// 只回固定内容的假网络适配器（不碰真实网络）。
class _FakeAdapter implements HttpClientAdapter {
  final requests = <RequestOptions>[];
  int status = 200;

  @override
  Future<ResponseBody> fetch(RequestOptions options, Stream<Uint8List>? requestStream,
      Future<void>? cancelFuture) async {
    requests.add(options);
    if (status != 200) {
      return ResponseBody.fromString('{"detail":"Not Found"}', status,
          headers: {Headers.contentTypeHeader: ['application/json']});
    }
    return ResponseBody(Stream.value(_body), 200, headers: {
      Headers.contentLengthHeader: [_body.length.toString()],
      'content-disposition': ["attachment; filename*=UTF-8''report.pdf"],
    });
  }

  @override
  void close({bool force = false}) {}
}
