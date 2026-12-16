/// Round29 A1：速记浮层（widget 深链 jianji://quick 与左栏入口共用）。
/// Keep 原则：保存即收起，不进主界面；离线可用（本地库 + dirty 自动同步）。
/// 退出：右上 × / 系统返回——有内容自动存草稿（不丢字），空内容直接关。
library;

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:path_provider/path_provider.dart';
import 'package:record/record.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../core/theme.dart';
import '../auth/providers.dart' show apiClientProvider, syncEngineProvider;
import '../lock/lock.dart' show appLockedProvider;
import 'capture_service.dart';
import 'capture_text.dart';
import 'quick_capture_widgets.dart';

class QuickCapturePage extends ConsumerStatefulWidget {
  /// [autoRecord]：点开即录（Round49，「语音速记」磁贴入口）。应用锁锁定时不录，
  /// 解锁后再自动开——锁屏背后不开麦。
  const QuickCapturePage({super.key, this.presetText = '', this.autoRecord = false});

  final String presetText;
  final bool autoRecord;

  @override
  ConsumerState<QuickCapturePage> createState() => _QuickCapturePageState();
}

class _QuickCapturePageState extends ConsumerState<QuickCapturePage> {
  final _ctrl = TextEditingController();
  late final AudioRecorder _recorder; // 经 audioRecorderFactoryProvider 创建，测试可换成假录音器
  final _focus = FocusNode();
  List<(String, String)> _notebooks = const []; // (id, name)
  String? _nbId;
  bool _saving = false;
  bool _recording = false;
  bool _transcribing = false;
  ProviderSubscription<bool>? _lockSub; // 点开即录：等应用锁放行
  bool _autoRecordFired = false; // 点开即录只放行一次

  @override
  void initState() {
    super.initState();
    _ctrl.text = widget.presetText;
    _recorder = ref.read(audioRecorderFactoryProvider)();
    if (widget.autoRecord) {
      // 锁定态初值是「先当锁着」（见 appLockedProvider）：没锁则立即放行，锁着则等解锁。
      // 只放行一次：之后用户停了录音、App 再锁再解锁，都不能自己又开录。
      _lockSub = ref.listenManual(appLockedProvider, (_, locked) {
        if (locked || _autoRecordFired) return;
        _autoRecordFired = true;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted && !_recording && !_transcribing) _toggleRecord();
        });
      }, fireImmediately: true);
    }
    _load();
  }

  Future<void> _load() async {
    final nb = await ref.read(syncEngineProvider).watchNotebooks().first;
    final prefs = await SharedPreferences.getInstance();
    final remembered = prefs.getString('jianji.captureNb');
    if (!mounted) return;
    setState(() {
      _notebooks = nb.map((n) => (n.id, n.name)).toList();
      _nbId = _notebooks.any((e) => e.$1 == remembered) ? remembered : (_notebooks.isEmpty ? null : _notebooks.first.$1);
    });
    // 点开即录时不弹键盘（说话为主）；要写再点输入框
    if (!widget.autoRecord) WidgetsBinding.instance.addPostFrameCallback((_) => _focus.requestFocus());
  }

  @override
  void dispose() {
    _ctrl.dispose();
    _focus.dispose();
    _recorder.dispose();
    _lockSub?.close();
    super.dispose();
  }

  void _snack(String msg) {
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg), duration: const Duration(seconds: 2)));
  }

  /// 关闭（× 与系统返回共用）：空内容直接关；有内容先落草稿再关，绝不静默丢字。
  Future<void> _closeSmart() async {
    final text = _ctrl.text.trim();
    if (text.isEmpty) {
      Navigator.of(context).pop();
      return;
    }
    try {
      await saveCapture(ref, content: text, tags: parseCaptureTags(text), notebookId: _nbId);
      if (!mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(const SnackBar(content: Text('已存草稿 · 联网后自动同步'), duration: Duration(seconds: 2)));
      Navigator.of(context).pop();
    } catch (e) {
      if (!mounted) return;
      _snack('保存失败：$e');
    }
  }

  Future<void> _pickNotebook() async {
    final picked = await showModalBottomSheet<String>(
      context: context,
      builder: (c) => SafeArea(
        child: ListView(
          shrinkWrap: true,
          children: [
            for (final (id, name) in _notebooks)
              ListTile(title: Text(name), onTap: () => Navigator.pop(c, id)),
          ],
        ),
      ),
    );
    if (picked != null) {
      setState(() => _nbId = picked);
      (await SharedPreferences.getInstance()).setString('jianji.captureNb', picked);
    }
  }

  Future<void> _save() async {
    final text = _ctrl.text.trim();
    if (text.isEmpty) {
      _snack('先写点什么再记下');
      return;
    }
    setState(() => _saving = true);
    try {
      await saveCapture(ref, content: text, tags: parseCaptureTags(text), notebookId: _nbId);
      if (!mounted) return;
      final nbName = _notebooks.any((e) => e.$1 == _nbId) ? _notebooks.firstWhere((e) => e.$1 == _nbId).$2 : '';
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(SnackBar(content: Text('已记到「$nbName」· 联网后自动同步'), duration: const Duration(seconds: 2)));
      Navigator.of(context).pop();
    } catch (e) {
      if (!mounted) return;
      setState(() => _saving = false);
      _snack('保存失败：$e');
    }
  }

  Future<void> _toggleRecord() async {
    if (_transcribing) return;
    if (_recording) {
      final path = await _recorder.stop();
      setState(() => _recording = false);
      if (path == null) return;
      setState(() => _transcribing = true);
      try {
        final text = await ref.read(apiClientProvider).transcribeFile(path);
        if (!mounted) return;
        setState(() {
          _ctrl.text = _ctrl.text.isEmpty ? text : '${_ctrl.text.trimRight()}\n$text';
          _transcribing = false;
        });
        _snack('已转写，确认后点「记下」保存');
      } catch (e) {
        if (!mounted) return;
        setState(() => _transcribing = false);
        _snack('转写失败：${e.toString().replaceFirst('ApiFailure: ', '')}');
      }
      return;
    }
    try {
      if (!await _recorder.hasPermission()) {
        _snack('麦克风权限被拒绝，请到系统设置开启');
        return;
      }
      final dir = await getTemporaryDirectory();
      await _recorder.start(
        const RecordConfig(encoder: AudioEncoder.wav),
        path: '${dir.path}/qc_${DateTime.now().millisecondsSinceEpoch}.wav',
      );
      setState(() => _recording = true);
      _snack('录音中…再点一次结束并转写');
    } catch (e) {
      _snack('录音启动失败：$e');
    }
  }

  @override
  Widget build(BuildContext context) {
    final tags = parseCaptureTags(_ctrl.text);
    final scheme = Theme.of(context).colorScheme;
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _closeSmart();
      },
      child: Scaffold(
        backgroundColor: Colors.black54,
        body: Align(
          alignment: Alignment.bottomCenter,
          child: SafeArea(
            child: Container(
              width: double.infinity,
              padding: const EdgeInsets.fromLTRB(16, 4, 16, 14),
              decoration: BoxDecoration(
                color: scheme.surface,
                borderRadius: const BorderRadius.vertical(top: Radius.circular(20)),
              ),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  // 顶行：把手居中 + 右上 × 退出（无退出可用性缺陷修复）
                  SizedBox(
                    width: double.infinity,
                    child: Stack(
                      alignment: Alignment.center,
                      children: [
                        Container(width: 36, height: 4, margin: const EdgeInsets.symmetric(vertical: 10), decoration: BoxDecoration(color: scheme.outlineVariant, borderRadius: BorderRadius.circular(2))),
                        Positioned(
                          right: -8,
                          child: IconButton(
                            icon: const Icon(Icons.close, size: 20),
                            tooltip: '关闭',
                            onPressed: _closeSmart,
                            style: IconButton.styleFrom(foregroundColor: scheme.onSurfaceVariant),
                          ),
                        ),
                      ],
                    ),
                  ),
                  TextField(
                    controller: _ctrl,
                    focusNode: _focus,
                    maxLines: 5,
                    minLines: 3,
                    autofocus: !widget.autoRecord,
                    style: TextStyle(fontSize: 15, height: 1.6, color: scheme.onSurface),
                    decoration: JianjiInputs.bare(
                      hintText: '有什么想记的？支持 Markdown 与 #标签',
                      hintStyle: TextStyle(color: scheme.onSurfaceVariant),
                      isCollapsed: false,
                      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
                    ),
                    onChanged: (_) => setState(() {}),
                  ),
                  const SizedBox(height: 10),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      captureMicButton(scheme, recording: _recording, transcribing: _transcribing, onTap: _toggleRecord),
                      for (final t in tags.take(3)) captureChip('#$t', scheme, on: true),
                      captureChip(
                        _nbId == null ? '选择笔记本' : (_notebooks.any((e) => e.$1 == _nbId) ? _notebooks.firstWhere((e) => e.$1 == _nbId).$2 : '笔记本'),
                        scheme,
                        onTap: _pickNotebook,
                      ),
                    ],
                  ),
                  const SizedBox(height: 10),
                  Text('离线可用 · 保存后自动同步',
                      maxLines: 1, softWrap: false, overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 11, color: scheme.onSurfaceVariant)),
                  const SizedBox(height: 8),
                  SizedBox(
                    width: double.infinity,
                    height: 44,
                    child: FilledButton(
                      onPressed: _saving ? null : _save,
                      style: FilledButton.styleFrom(
                        backgroundColor: JianjiTokens.accent,
                        foregroundColor: Colors.white,
                        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                      ),
                      child: _saving
                          ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                          : const Text('记下', style: TextStyle(fontSize: 15, fontWeight: FontWeight.w600)),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}