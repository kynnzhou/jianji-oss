import 'dart:io';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/network_errors.dart';

void main() {
  test('服务端返回 detail 时优先展示业务原文', () {
    final e = DioException(
      requestOptions: RequestOptions(path: '/api/auth/login'),
      response: Response(
        requestOptions: RequestOptions(path: '/api/auth/login'),
        statusCode: 401,
        data: {'detail': '用户名或密码错误'},
      ),
    );
    expect(friendlyDioError(e), '用户名或密码错误');
  });

  test('区分证书校验失败、DNS 解析失败、拒绝连接、超时与连接中断', () {
    final req = RequestOptions(path: '/api/health');
    expect(
      friendlyDioError(DioException(requestOptions: req, type: DioExceptionType.badCertificate)),
      contains('HTTPS 证书'),
    );
    expect(
      friendlyDioError(DioException(
        requestOptions: req,
        type: DioExceptionType.connectionError,
        error: const SocketException('Failed host lookup: nas.invalid'),
      )),
      contains('无法解析服务器域名'),
    );
    expect(
      friendlyDioError(DioException(
        requestOptions: req,
        type: DioExceptionType.connectionError,
        error: const SocketException('Connection refused (OS Error: Connection refused, errno = 111)'),
      )),
      contains('拒绝连接'),
    );
    expect(
      friendlyDioError(DioException(requestOptions: req, type: DioExceptionType.receiveTimeout)),
      contains('超时'),
    );
    expect(
      friendlyDioError(DioException(
        requestOptions: req,
        type: DioExceptionType.connectionError,
        error: const SocketException('Connection reset by peer'),
      )),
      contains('连接被中断'),
    );
  });

  test('无 detail 的 HTTP 状态码给出可读中文提示', () {
    final req = RequestOptions(path: '/api/notes');
    expect(
      friendlyDioError(DioException(
        requestOptions: req,
        response: Response(requestOptions: req, statusCode: 404),
      )),
      contains('目标接口不存在'),
    );
    expect(
      friendlyDioError(DioException(
        requestOptions: req,
        response: Response(requestOptions: req, statusCode: 502),
      )),
      contains('HTTP 502'),
    );
  });
}
