import 'dart:io';

import 'package:cryptography/cryptography.dart';
import 'package:flutter/services.dart';
import 'package:open_filex/open_filex.dart';
import 'package:path_provider/path_provider.dart';

import '../../core/api_client.dart';
import 'update_check.dart';

/// L2 半自动安装：触发 NAS 代下载 → 轮询就绪 → 从 NAS 拉包 → 复验 SHA-256 →
/// 写 cache/updates/ → open_filex（内部 FileProvider）交给系统安装器。
/// 返回 null = 已拉起安装页；非 null = 面向用户的失败说明（红线 10）。
Future<String?> downloadAndInstallApk({
  required JianjiApi api,
  required UpdateInfo info,
  required void Function(int received, int? total, bool serverSide) onProgress,
  void Function(String stage)? onStage,
}) async {
  try {
    // 1) 触发 NAS 代下载（服务端按验签清单源顺序下载并校验；进行中重复触发幂等）
    try {
      await api.updateDownloadStart('android_apk');
    } on ApiFailure catch (e) {
      if (e.statusCode == 404) {
        return '简记服务器版本过旧：请先在 NAS 应用中心把服务端升到 1.0.17 以上，再用应用内升级';
      }
      return '通知服务器下载失败：${e.message}';
    }
    // 2) 轮询服务端状态（上限 15 分钟）：连续 3 次查询失败才判定真失败
    var ready = false;
    var pollFails = 0;
    for (var i = 0; i < 300; i++) {
      await Future<void>.delayed(const Duration(seconds: 3));
      var st = const <String, dynamic>{};
      try {
        st = await api.updateDownloadStatus();
        pollFails = 0;
      } on ApiFailure catch (e) {
        pollFails++;
        if (pollFails >= 3) return '查询下载进度连续失败：${e.message}';
        continue;
      }
      final state = (st['state'] ?? '').toString();
      if (state == 'ready') {
        ready = true;
        break;
      }
      if (state == 'error') {
        return '服务端下载失败：${st['error'] ?? '未知错误'}';
      }
      final total = int.tryParse('${st['total'] ?? ''}') ?? 0;
      final received = int.tryParse('${st['received'] ?? ''}') ?? 0;
      onProgress(received, total > 0 ? total : null, true);
    }
    if (!ready) return '等待服务器下载超时（包仍在后台下载），请稍后重试';
    onStage?.call('✓ 服务器下载完成，正在接收安装包…');
    // 3) 从 NAS 快通道流式拉包到 cache/updates/（WiFi 瞬时抖动重试一次）
    final dir = await getTemporaryDirectory();
    final file = File('${dir.path}${Platform.pathSeparator}updates'
        '${Platform.pathSeparator}Jianji-Android-${info.latest}.apk');
    Object? pullErr;
    for (var attempt = 1; attempt <= 2; attempt++) {
      try {
        if (attempt == 2) {
          onStage?.call('接收中断，正在重试…');
          await Future<void>.delayed(const Duration(seconds: 2));
        }
        await api.updateDownloadFileTo(file.path,
            onProgress: (received, total) =>
                onProgress(received, total > 0 ? total : null, false));
        pullErr = null;
        break;
      } catch (e) {
        pullErr = e;
      }
    }
    if (pullErr != null) {
      return '从服务器接收安装包失败：$pullErr（升级包已就绪，稍后重试无需重新下载）';
    }
    // 4) 本地复验 SHA-256（流式哈希）
    onStage?.call('正在校验安装包完整性…');
    if (info.apkSha256.isNotEmpty) {
      final sink = Sha256().newHashSink();
      await for (final chunk in file.openRead()) {
        sink.add(chunk);
      }
      sink.close();
      final digest = await sink.hash();
      final sha = digest.bytes
          .map((b) => b.toRadixString(16).padLeft(2, '0'))
          .join();
      if (sha != info.apkSha256) {
        return '安装包校验不符（可能传输损坏），请重试';
      }
    }
    onStage?.call('✓ 校验通过，正在打开安装器…');
    // 5) 「安装未知应用」授权前置检查
    const installChannel = MethodChannel('jianji/install');
    bool canInstall = false;
    try {
      canInstall = await installChannel.invokeMethod<bool>('canInstall') ?? false;
    } catch (_) {}
    if (!canInstall) {
      bool opened = false;
      try {
        opened = await installChannel.invokeMethod<bool>('openInstallSettings') ?? false;
      } catch (_) {}
      return opened
          ? '需要「安装未知应用」权限：已为你打开系统开关页，请允许简记安装后返回重试'
          : '需要「安装未知应用」权限：请到 系统设置 → 应用 → 简记 → 安装未知应用 开启后重试';
    }
    // 6) 交给系统安装器（open_filex 内部走 FileProvider）
    final result = await OpenFilex.open(file.path,
        type: 'application/vnd.android.package-archive');
    return result.type == ResultType.done
        ? null
        : '无法拉起系统安装器：${result.message}（首次需允许「安装未知应用」）';
  } catch (e) {
    return '安装链异常：$e';
  }
}
