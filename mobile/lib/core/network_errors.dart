import 'dart:io';

import 'package:dio/dio.dart';

/// 纯函数网络错误分类（单源收口：登录、测试连接与日常同步共用同一套可读中文提示）。
/// 区分域名解析失败、服务拒绝连接、HTTPS 证书异常、请求超时与连接中断，避免笼统报错。
String friendlyDioError(DioException e) {
  final data = e.response?.data;
  if (data is Map && data['detail'] is String) {
    final detail = (data['detail'] as String).trim();
    if (detail.isNotEmpty) return detail;
  }

  final rawErr = '${e.error ?? ''} ${e.message ?? ''}'.toLowerCase();
  if (e.type == DioExceptionType.badCertificate ||
      e.error is HandshakeException ||
      rawErr.contains('certificate') ||
      rawErr.contains('handshake') ||
      rawErr.contains('tls') ||
      rawErr.contains('ssl')) {
    return 'HTTPS 证书校验失败：局域网自签名证书请改用 http://，或配置受信任证书';
  }

  if (e.type == DioExceptionType.connectionTimeout ||
      e.type == DioExceptionType.receiveTimeout ||
      e.type == DioExceptionType.sendTimeout ||
      rawErr.contains('timed out')) {
    return '服务器响应超时，请检查网络或服务器地址';
  }

  if (rawErr.contains('failed host lookup') ||
      rawErr.contains('no address associated') ||
      rawErr.contains('name or service not known') ||
      rawErr.contains('nodename nor servname')) {
    return '无法解析服务器域名，请检查地址拼写与网络连接';
  }

  if (rawErr.contains('connection refused') ||
      rawErr.contains('actively refused') ||
      rawErr.contains('errno = 111') ||
      rawErr.contains('errno = 61') ||
      rawErr.contains('errno = 1225')) {
    return '服务器拒绝连接，请确认简记服务已启动且端口正确';
  }

  if (rawErr.contains('connection reset') ||
      rawErr.contains('connection closed') ||
      rawErr.contains('broken pipe') ||
      rawErr.contains('unexpectedly closed')) {
    return '连接被中断，请检查网络或确认反代/端口配置';
  }

  if (e.type == DioExceptionType.connectionError || e.error is SocketException) {
    return '无法连接服务器，请确认地址与简记服务状态';
  }

  if (e.type == DioExceptionType.cancel) {
    return '请求已取消';
  }

  final code = e.response?.statusCode;
  if (code != null) {
    if (code == 401) return '登录已失效或凭据无效，请重新登录';
    if (code == 403) return '没有权限执行此操作';
    if (code == 404) return '目标接口不存在，请确认服务器地址是否正确';
    if (code >= 500) return '服务器内部错误（HTTP $code），请查看服务日志';
    return '请求失败（HTTP $code）';
  }

  return '网络异常，请检查服务器地址与网络连接是否正确';
}
