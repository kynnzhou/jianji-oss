/// 应用内打开自己服务器上的附件（2026-12-22 飞牛商店审核整改后，附件下载要登录，
/// 系统浏览器里没有登录态，原来的「交给浏览器打开」会 401）。
///
/// 做法是带登录令牌下载到应用临时目录，再交给系统里对应的应用打开。
/// 规则 18：过程有反馈、失败有原因——界面怎么显示由调用方决定，这里只通过回调与异常给出事实。
/// 取文件名、清洗文件名是纯函数，单测直接钉（规则 11）。
library;

import 'dart:io';

import 'package:open_filex/open_filex.dart';
import 'package:path_provider/path_provider.dart';

import 'api_client.dart';

/// 打不开附件的原因。[message] 已经是给用户看的话。
class AttachmentOpenFailure implements Exception {
  AttachmentOpenFailure(this.message);

  final String message;

  @override
  String toString() => message;
}

/// 从响应头 Content-Disposition 里取上传时的原文件名
/// （`attachment; filename*=UTF-8''%E4%BC%9A...pdf` 或 `filename="..."`）；取不到返回 null。
String? displayNameFromDisposition(String? header) {
  if (header == null || header.isEmpty) return null;
  final star = RegExp(r"filename\*\s*=\s*(?:UTF-8|utf-8|ISO-8859-1|iso-8859-1)''([^;]+)").firstMatch(header);
  if (star != null) {
    try {
      final decoded = Uri.decodeComponent(star.group(1)!.trim());
      if (decoded.isNotEmpty) return decoded;
    } on ArgumentError {
      // 百分号编码坏了：退回下面的普通 filename
    } on FormatException {
      // 同上
    }
  }
  final plain = RegExp(r'filename\s*=\s*(?:"([^"]*)"|([^;]+))', caseSensitive: false).firstMatch(header);
  final name = (plain?.group(1) ?? plain?.group(2))?.trim();
  return (name == null || name.isEmpty) ? null : name;
}

/// 存盘用的安全文件名：去掉路径分隔符、控制字符与「..」，去掉首尾的空白、点与下划线；
/// 清洗后为空或过长就用 [fallback]。
String safeAttachmentFileName(String? name, String fallback) {
  var cleaned = (name ?? '')
      .replaceAll(RegExp(r'[\\/]'), '_')
      .replaceAll(RegExp(r'[\x00-\x1f\x7f]'), '')
      .replaceAll('..', '_')
      .trim()
      .replaceAll(RegExp(r'^[._]+|[._]+$'), '');
  if (cleaned.isEmpty) return fallback;
  // 扩展名留着给系统按类型选应用；名字部分最多 80 个字符
  final dot = cleaned.lastIndexOf('.');
  final stem = dot > 0 ? cleaned.substring(0, dot) : cleaned;
  final ext = dot > 0 ? cleaned.substring(dot) : '';
  if (stem.length <= 80) return cleaned;
  return '${stem.substring(0, 80)}$ext';
}

/// 失败原因统一成给用户看的话（401 登录失效 / 404 不存在或无权 / 其余带服务器原话）。
String attachmentFailureText(ApiFailure e) {
  if (e.isUnauthenticated) return '登录已失效，请重新登录后再打开';
  if (e.statusCode == 404) return '附件不存在或无权查看';
  if (e.statusCode == 403) return '没有权限打开这个附件';
  return '附件下载失败：${e.message}';
}

/// 清掉上次留下的旧附件（临时目录不必攒着；只动本应用自己的 attachments 子目录）。
void sweepStaleAttachments(Directory dir, {Duration maxAge = const Duration(hours: 24), DateTime? now}) {
  final current = now ?? DateTime.now();
  for (final entity in dir.listSync(followLinks: false)) {
    if (entity is! File) continue;
    try {
      if (current.difference(entity.lastModifiedSync()) > maxAge) entity.deleteSync();
    } on FileSystemException {
      // 单个文件清不掉不影响打开新附件
    }
  }
}

/// 带登录令牌把附件下载到临时目录，返回下载好的文件（文件名优先用上传时的原名）。
/// 失败抛 [AttachmentOpenFailure]。不负责打开，也不碰界面——方便单测。
Future<File> downloadAttachment(JianjiApi api, Uri attachmentUrl) async {
  final base = await getTemporaryDirectory();
  final dir = Directory('${base.path}${Platform.pathSeparator}jianji-attachments');
  dir.createSync(recursive: true);
  sweepStaleAttachments(dir);
  final diskName = attachmentUrl.pathSegments.isEmpty
      ? 'attachment'
      : attachmentUrl.pathSegments.last;
  final staged = File('${dir.path}${Platform.pathSeparator}disk-$diskName');
  String? disposition;
  try {
    disposition = await api.attachmentDownloadTo(attachmentUrl.toString(), staged.path);
  } on ApiFailure catch (e) {
    throw AttachmentOpenFailure(attachmentFailureText(e));
  } catch (e) {
    throw AttachmentOpenFailure('附件下载失败：$e');
  }
  final finalName = safeAttachmentFileName(displayNameFromDisposition(disposition), diskName);
  final target = File('${dir.path}${Platform.pathSeparator}$finalName');
  try {
    if (target.existsSync()) target.deleteSync();
    return staged.renameSync(target.path);
  } on FileSystemException {
    return staged; // 改名不成就用临时名打开，内容一样
  }
}

/// 交给系统里对应的应用打开（open_filex 内部走 FileProvider）。
/// 失败抛 [AttachmentOpenFailure]。
Future<void> openDownloadedAttachment(File file) async {
  final result = await OpenFilex.open(file.path);
  switch (result.type) {
    case ResultType.done:
      return;
    case ResultType.noAppToOpen:
      throw AttachmentOpenFailure('没有能打开这类文件的应用');
    case ResultType.fileNotFound:
      throw AttachmentOpenFailure('附件文件已不存在，请重试');
    case ResultType.permissionDenied:
      throw AttachmentOpenFailure('没有权限打开这个附件');
    default:
      throw AttachmentOpenFailure('无法打开附件${result.message.isEmpty ? '' : '：${result.message}'}');
  }
}
