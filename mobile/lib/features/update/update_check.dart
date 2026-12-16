import 'dart:convert';
import 'dart:io';

import 'package:cryptography/cryptography.dart';
import 'package:dio/dio.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:open_filex/open_filex.dart';
import 'package:path_provider/path_provider.dart';

import '../../core/api_client.dart';

/// R7 二/三期：应用内检查更新 + 半自动更新（契约 docs/updates-json.md）。
///
/// 检查：拉公开仓 latest/updates.json → ed25519 验签（公钥内置，与后端/仓库公钥文件
/// 一致，门禁断言防漂移）→ 版本比对。清单验签必须对「原始字节」，dio 用 bytes 模式
/// 手动 utf8 解码，绝不能让 HTTP 层先解析 JSON（重新序列化无法还原原始字节）。
/// 验签失败视为清单被篡改，弃用该源换下一源；全部失败如实可见（红线 10）。
///
/// 下载（L2 半自动）：触发 **NAS 服务器代下载**（服务端按验签清单源顺序下载并
/// SHA-256 校验，落 DATA_DIR/updates/），安卓再从 NAS 快通道（局域网/自有网络）
/// 流式拉取 → 本地复验 SHA-256 → FileProvider 交给系统安装器。系统安装页的
/// 「安装」确认是 Android 平台强制的最后一步，无法也不应绕过。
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

  /// 清单 published_at 的 yyyy-MM-dd 短格式；旧清单无此字段时为 null（头部日期行隐藏）。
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
        // .sig 是 base64 文本（生成端末尾带换行）：必须 trim 后解码成 64 字节原始签名，
        // 直接把文件字节传给验签器会报 "signature must be 64 bytes (got 89)"（1.0.15 实机）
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

  /// ISO8601 → yyyy-MM-dd；解析失败/缺省返回 null（对话框头部日期行整体隐藏）。
  static String? _formatDate(String? iso) {
    if (iso == null || iso.isEmpty) return null;
    final d = DateTime.tryParse(iso);
    if (d == null) return null;
    final m = d.month.toString().padLeft(2, '0');
    final day = d.day.toString().padLeft(2, '0');
    return '${d.year}-$m-$day';
  }
}

/// L2 半自动安装：触发 NAS 代下载 → 轮询就绪 → 从 NAS 拉包 → 复验 SHA-256 →
/// 写 cache/updates/ → open_filex（内部 FileProvider）交给系统安装器。
/// 返回 null = 已拉起安装页；非 null = 面向用户的失败说明（红线 10）。
/// 网络异常一律转为返回串，绝不外抛（api_client 的 _guard 以抛 ApiFailure 代替返回值，
/// 1.0.18 实测曾炸穿调用链 → _installStage 卡死进度页、自动升级开关不可关）。
/// 进度两段全真实：服务端代下载阶段读 status 的 received/total（1.0.22 实测曾全程
/// 假「未知」转圈——NAS 慢源磨 60MB 时用户只看到无尽转圈），拉包阶段走 dio 流式回调。
Future<String?> downloadAndInstallApk({
  required JianjiApi api,
  required UpdateInfo info,
  required void Function(int received, int? total, bool serverSide) onProgress,
  void Function(String stage)? onStage, // Round34：关键节点文案（✓ 完成反馈）
}) async {
  try {
    // 1) 触发 NAS 代下载（服务端按验签清单源顺序下载并校验；进行中重复触发幂等）
    try {
      await api.updateDownloadStart('android_apk');
    } on ApiFailure catch (e) {
      // 404 = 服务端没有 L2 端点（<1.0.17），是最常见的现场原因
      if (e.statusCode == 404) {
        return '简记服务器版本过旧：请先在 NAS 应用中心把服务端升到 1.0.17 以上，再用应用内升级';
      }
      return '通知服务器下载失败：${e.message}';
    }
    // 2) 轮询服务端状态（上限 15 分钟）：received/total 真实进度。
    //    Round31 韧性：单次查询抖动（NAS 忙/瞬时超时）不再终止整条链——1.0.28 实机
    //    问询：一次 15s 超时就放弃，服务器二十多分钟的镜像下载成果全部作废。
    //    连续 3 次查询失败才判定真失败；进度循环因查询失败跳过时也不重置进度显示。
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
    // Round34：明确的「服务器下载完成」节点——1.0.25 真机反馈到 100% 后
    // 不知道下完没（拉包阶段进度条重头走且样式相同，像卡死）
    onStage?.call('✓ 服务器下载完成，正在接收安装包…');
    // 3) 从 NAS 快通道流式拉包到 cache/updates/（进度按 dio 回调；不再 60MB 整包进内存）。
    //    Round31 韧性：WiFi 瞬时抖动重试一次（62MB 拉包失败不该作废前面全部等待）。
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
    // 4) 本地复验 SHA-256（NAS 是自托管可信通道，端到端校验仍然保留）——流式哈希文件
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
    // 5) 「安装未知应用」授权前置检查：Manifest 已声明 REQUEST_INSTALL_PACKAGES，
    //    但开关默认关——不检查直接 open，部分 ROM 会静默吞掉安装 intent（1.0.24 真机实测）
    const installChannel = MethodChannel('jianji/install');
    bool canInstall = false;
    try {
      canInstall = await installChannel.invokeMethod<bool>('canInstall') ?? false;
    } catch (_) {
      // 通道不可用（极老机型/平台异常）：不拦截，交给系统行为
    }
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

/// 设置/抽屉入口：检查更新并弹出结果对话框（含 L2 半自动安装流程）。
/// 比较基准=App 自身版本（package_info_plus，drawer 传入）；serverVersion 仅头部展示
/// （原取 /api/health 的服务端版本做比较——NAS 先升服务端后手机被误判「已是最新」）。
Future<void> showUpdateCheckDialog(BuildContext context, String appVersion,
    {JianjiApi? api, String? serverVersion}) async {
  await showDialog<void>(
    context: context,
    // Round31：恢复点外部/返回可关闭（1.0.28 用户反馈回调）——下载是服务器在做的，
    // 关闭只是收起进度窗口，下载不受影响；下载完成时系统安装器仍会自动弹出
    // （downloadAndInstallApk 全程自包含不依赖对话框）。进行中关闭会提示后台继续。
    barrierDismissible: true,
    builder: (dialogContext) => _UpdateDialog(
        appVersion: appVersion, api: api, serverVersion: serverVersion),
  );
}

class _UpdateDialog extends StatefulWidget {
  const _UpdateDialog(
      {required this.appVersion, this.api, this.serverVersion});

  final String appVersion;
  final JianjiApi? api;

  /// 服务端版本（/api/health）：仅头部展示两端一致性，不参与比较。
  final String? serverVersion;

  @override
  State<_UpdateDialog> createState() => _UpdateDialogState();
}

class _UpdateDialogState extends State<_UpdateDialog> {
  UpdateCheckResult? _result;
  bool _loading = true;
  String? _error;
  String? _installStage; // null=未在下载；非 null=当前阶段文案
  ScaffoldMessengerState? _rootMessenger; // 关闭后仍可用（下载在服务器继续，收起窗口时提示）
  double? _progress; // null=不确定态；0..1
  String? _installError;
  bool _installDone = false; // Round34：安装器已拉起（此后允许关闭对话框）
  bool _autoInstall = false; // 自动升级开关（SharedPreferences 持久，设备级偏好）
  bool _notesExpanded = false; // 发布说明展开/收起（round25 设计：默认收起 2 行）

  @override
  void initState() {
    super.initState();
    _loadAutoPref();
    _run();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    // 根级 messenger 在对话框 dispose（被关闭）后仍存活——下载中收起窗口时经它提示
    _rootMessenger = ScaffoldMessenger.of(context);
  }

  @override
  void dispose() {
    // Round31：下载进行中收起窗口（点外部/返回/关闭按钮）→ 提示后台继续，稍后回来接上
    if (_installStage != null &&
        _installError == null &&
        !_installDone &&
        _rootMessenger != null) {
      _rootMessenger!.showSnackBar(const SnackBar(
        content: Text('升级包正在后台下载，完成后会自动弹出安装页面'),
        duration: Duration(seconds: 4),
      ));
    }
    _rootMessenger = null;
    super.dispose();
  }

  Future<void> _loadAutoPref() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      if (!mounted) return;
      setState(() => _autoInstall = prefs.getBool('jianji.updAutoInstall') ?? false);
    } catch (_) {
      /* 读不到按默认关处理 */
    }
  }

  Future<void> _setAutoPref(bool on) async {
    setState(() => _autoInstall = on);
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setBool('jianji.updAutoInstall', on);
    } catch (_) {
      /* 存不进只影响本次会话 */
    }
    // 打开开关的当下就有新版本 → 立即自动开始完整安装链
    if (on && (_result?.updateAvailable ?? false)) _downloadAndInstall();
  }

  Future<void> _run() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final r = await UpdateService().check(currentVersion: widget.appVersion);
      if (!mounted) return;
      setState(() => _result = r);
      // 自动升级开：检测到新版本即自动开始完整安装链（至系统安装页，用户点一次安装）
      if (r.updateAvailable && _autoInstall) {
        await _downloadAndInstall();
      } else if (r.updateAvailable && await _serverDownloadBusy()) {
        // Round31：此前关闭过对话框、服务器仍在下载/包已就绪 → 打开页面即自动接回
        // 进度或安装（服务器「就绪文件复用」保证不重下；对话框可随时关闭不再打断）
        await _downloadAndInstall();
      }
    } catch (e) {
      if (!mounted) return;
      setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  /// 服务器上是否有进行中/已就绪的升级包下载（探测失败=不忙，不阻塞正常流程）。
  Future<bool> _serverDownloadBusy() async {
    try {
      final st = await widget.api!.updateDownloadStatus();
      final s = (st['state'] ?? '').toString();
      return s == 'downloading' || s == 'ready';
    } catch (_) {
      return false;
    }
  }

  Future<void> _downloadAndInstall() async {
    final api = widget.api;
    final info = _result?.info;
    if (api == null || info == null) {
      setState(() => _installError = '未登录或无可用的服务器连接，请改用浏览器下载');
      return;
    }
    setState(() {
      _installError = null;
      _installStage = '通知服务器下载新版本…';
      _progress = null;
    });
    String? err;
    try {
      err = await downloadAndInstallApk(
        api: api,
        info: info,
        onProgress: (received, total, serverSide) {
          if (!mounted) return;
          setState(() {
            _installStage = serverSide ? '服务器正在下载新版本…' : '正在接收安装包…';
            _progress = total == null || total == 0 ? null : received / total;
          });
        },
        // Round34：关键节点 ✓ 反馈（服务器下载完成/校验通过），不再让用户猜进度
        onStage: (stage) {
          if (!mounted) return;
          setState(() => _installStage = stage);
        },
      );
    } catch (e) {
      // 双保险：downloadAndInstallApk 契约是返回错误串，任何漏网异常也转可见失败
      err = '安装链异常：$e';
    }
    if (!mounted) return;
    if (err != null) {
      setState(() {
        _installError = err;
        _installStage = null;
      });
    } else {
      // 安装页已拉起：应用将被系统接管覆盖安装
      setState(() {
        _installStage = '已交给系统安装器，请在弹出的页面确认安装';
        _progress = 1;
        _installDone = true; // 用户在系统页取消安装返回时，对话框可以关闭/重试
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return AlertDialog(
      title: const Text('检查更新'),
      content: SizedBox(
        width: 360,
        child: _loading
            ? const Padding(
                padding: EdgeInsets.symmetric(vertical: 24),
                child: Center(child: CircularProgressIndicator()))
            : _buildBody(scheme),
      ),
      actions: [
        TextButton(
          onPressed: _loading ? null : _run,
          child: const Text('重新检查'),
        ),
        TextButton(
          // Round31：恢复随时可关闭（下载是服务器在做的，收起窗口不影响）；
          // 下载进行中关闭会在收起后提示「后台继续，完成自动弹安装页」
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('关闭'),
        ),
      ],
    );
  }

  Widget _buildBody(ColorScheme scheme) {
    if (_installStage != null) {
      final doneNode = _installStage!.startsWith('✓') || _installDone;
      return Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(_installStage!,
              style: TextStyle(
                  fontWeight: FontWeight.w700,
                  color: doneNode ? scheme.primary : null)),
          const SizedBox(height: 10),
          if (_progress != null)
            LinearProgressIndicator(
                value: _progress, minHeight: doneNode ? 6 : null)
          else
            const LinearProgressIndicator(),
          if (_progress != null && !_installDone) ...[
            const SizedBox(height: 6),
            Text('${(_progress! * 100).toStringAsFixed(0)}%',
                style: const TextStyle(fontSize: 12)),
          ],
          if (_installDone) ...[
            const SizedBox(height: 6),
            Text('安装包已就绪并通过校验',
                style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant)),
          ],
          if (_installError != null) ...[
            const SizedBox(height: 8),
            Text(_installError!,
                style: TextStyle(fontSize: 12, color: scheme.error)),
          ],
        ],
      );
    }
    final r = _result;
    if (_error != null || r == null || !r.ok) {
      final detail = _error ?? r?.error ?? '未知错误';
      return Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('检查失败',
              style: TextStyle(fontWeight: FontWeight.w700, color: scheme.error)),
          const SizedBox(height: 6),
          Text(detail, style: const TextStyle(fontSize: 12)),
        ],
      );
    }
    if (!r.updateAvailable || r.info == null) {
      return Text('当前已是最新版本（${r.current}）');
    }
    final info = r.info!;
    final notesStyle = const TextStyle(fontSize: 13, height: 1.5);
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        // round25 头部：版本号 + 新版本徽标 + 发布日期行（清单缺 published_at 时整行隐藏）
        Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            Text(info.latest,
                style: const TextStyle(
                    fontSize: 22, fontWeight: FontWeight.w700, letterSpacing: .2)),
            const SizedBox(width: 8),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
              decoration: BoxDecoration(
                color: scheme.primary.withValues(alpha: .10),
                borderRadius: BorderRadius.circular(999),
              ),
              child: Text('新版本',
                  style: TextStyle(
                      fontSize: 11, fontWeight: FontWeight.w600, color: scheme.primary)),
            ),
          ],
        ),
        if (info.publishedAt != null) ...[
          const SizedBox(height: 3),
          Text('${info.publishedAt} 发布 · 当前 ${r.current}',
              style: TextStyle(fontSize: 11, color: scheme.onSurfaceVariant)),
        ],
        // 两端版本错位可见化：服务器版本只展示，不参与比较
        if (widget.serverVersion != null &&
            widget.serverVersion!.isNotEmpty &&
            widget.serverVersion != r.current) ...[
          const SizedBox(height: 2),
          Text('服务器 ${widget.serverVersion}${r.updateAvailable ? '（安装本更新后一致）' : ''}',
              style: TextStyle(fontSize: 11, color: scheme.onSurfaceVariant)),
        ],
        if (info.notes.trim().isNotEmpty) ...[
          const SizedBox(height: 10),
          if (_notesExpanded)
            ConstrainedBox(
              constraints: const BoxConstraints(maxHeight: 168),
              child: SingleChildScrollView(
                child: Text(info.notes.trim(), style: notesStyle),
              ),
            )
          else
            Text(info.notes.trim(),
                style: notesStyle, maxLines: 2, overflow: TextOverflow.ellipsis),
          TextButton(
            onPressed: () => setState(() => _notesExpanded = !_notesExpanded),
            style: TextButton.styleFrom(
              padding: const EdgeInsets.symmetric(horizontal: 0, vertical: 2),
              minimumSize: const Size(0, 0),
              tapTargetSize: MaterialTapTargetSize.shrinkWrap,
              textStyle: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(_notesExpanded ? '收起' : '展开全部说明'),
                Icon(_notesExpanded ? Icons.expand_less : Icons.expand_more, size: 16),
              ],
            ),
          ),
        ],
        // 安装链失败回本页后错误必须可见（红线 10）：1.0.18 实测失败静默表现为「升级没反应」
        if (_installError != null) ...[
          const SizedBox(height: 10),
          Text(_installError!,
              style: TextStyle(fontSize: 12, color: scheme.error)),
        ],
        // Round30：升级方式说明上提到升级界面（原 Web 面板直连行的安卓说明随直连列表下线移入此处）
        const SizedBox(height: 10),
        Text('覆盖安装，登录态与离线数据保留；首次安装需允许「安装未知应用」。',
            style: TextStyle(fontSize: 11, color: scheme.onSurfaceVariant)),
        const SizedBox(height: 12),
        if (_installStage == null)
          FilledButton.icon(
            icon: const Icon(Icons.system_update_alt, size: 18),
            label: const Text('下载并安装'),
            onPressed: _downloadAndInstall,
          ),
        const SizedBox(height: 8),
        SwitchListTile(
          contentPadding: EdgeInsets.zero,
          dense: true,
          title: const Text('自动升级', style: TextStyle(fontSize: 14)),
          subtitle: const Text('发现新版本后自动下载并拉起安装（保留一次确认）',
              style: TextStyle(fontSize: 11)),
          value: _autoInstall,
          onChanged: _setAutoPref,
        ),
        const SizedBox(height: 4),
        Text(
            '安装包经服务器代下载并校验完整性后交给系统安装；首次需允许「安装未知应用」。覆盖安装，登录态与离线数据保留。',
            style: TextStyle(fontSize: 11, color: scheme.onSurfaceVariant)),
      ],
    );
  }
}
