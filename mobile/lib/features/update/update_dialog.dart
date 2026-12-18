import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../core/api_client.dart';
import 'update_check.dart';
import 'update_views.dart';

export 'update_views.dart' show kAndroidUpgradeSafetyPoints;

/// 设置/抽屉入口：检查更新并弹出结果对话框（含 L2 半自动安装流程）。
Future<void> showUpdateCheckDialog(BuildContext context, String appVersion,
    {JianjiApi? api, String? serverVersion}) async {
  await showDialog<void>(
    context: context,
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
  final String? serverVersion;

  @override
  State<_UpdateDialog> createState() => _UpdateDialogState();
}

class _UpdateDialogState extends State<_UpdateDialog> {
  UpdateCheckResult? _result;
  bool _loading = true;
  String? _error;
  String? _installStage;
  ScaffoldMessengerState? _rootMessenger;
  double? _progress;
  String? _installError;
  bool _installDone = false;
  bool _autoInstall = false;
  bool _notesExpanded = false;

  @override
  void initState() {
    super.initState();
    _loadAutoPref();
    _run();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _rootMessenger = ScaffoldMessenger.of(context);
  }

  @override
  void dispose() {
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
    } catch (_) {}
  }

  Future<void> _setAutoPref(bool on) async {
    setState(() => _autoInstall = on);
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setBool('jianji.updAutoInstall', on);
    } catch (_) {}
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
      if (r.updateAvailable && _autoInstall) {
        await _downloadAndInstall();
      } else if (r.updateAvailable && await _serverDownloadBusy()) {
        await _downloadAndInstall();
      }
    } catch (e) {
      if (!mounted) return;
      setState(() => _error = '$e');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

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
        onStage: (stage) {
          if (!mounted) return;
          setState(() => _installStage = stage);
        },
      );
    } catch (e) {
      err = '安装链异常：$e';
    }
    if (!mounted) return;
    if (err != null) {
      setState(() {
        _installError = err;
        _installStage = null;
      });
    } else {
      setState(() {
        _installStage = '已交给系统安装器，请在弹出的页面确认安装';
        _progress = 1;
        _installDone = true;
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
            : _installStage != null
                ? UpdateProgressView(
                    stage: _installStage!,
                    progress: _progress,
                    done: _installDone,
                    error: _installError,
                  )
                : _buildBody(scheme),
      ),
      actions: [
        TextButton(
          onPressed: _loading ? null : _run,
          child: const Text('重新检查'),
        ),
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: const Text('关闭'),
        ),
      ],
    );
  }

  Widget _buildBody(ColorScheme scheme) {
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
    return UpdateAvailableView(
      current: r.current,
      serverVersion: widget.serverVersion,
      updateAvailable: r.updateAvailable,
      info: r.info!,
      notesExpanded: _notesExpanded,
      onToggleNotes: () => setState(() => _notesExpanded = !_notesExpanded),
      installError: _installError,
      onInstall: _downloadAndInstall,
      autoInstall: _autoInstall,
      onAutoInstallChanged: _setAutoPref,
    );
  }
}
