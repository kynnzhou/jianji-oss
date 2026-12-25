import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

import '../../core/api_client.dart';
import '../../core/theme.dart';
import '../auth/auth_controller.dart';

/// AI 设置（仅管理员）：查看当前配置 + 修改 Key/模型/限额 + 测试连接/拉取模型（Round63）。
class AiConfigPage extends ConsumerStatefulWidget {
  const AiConfigPage({super.key});

  @override
  ConsumerState<AiConfigPage> createState() => _AiConfigPageState();
}

class _AiConfigPageState extends ConsumerState<AiConfigPage> {
  final _key = TextEditingController();
  final _model = TextEditingController();
  final _base = TextEditingController();
  Map<String, dynamic>? _cfg;
  String? _error;
  bool _busy = false;
  bool _testing = false;
  String? _testMsg;
  bool _testOk = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _key.dispose();
    _model.dispose();
    _base.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final cfg = await ref.read(authRepositoryProvider).api.aiConfigGet();
      if (!mounted) return;
      setState(() {
        _cfg = cfg;
        _model.text = (cfg['defaultModel'] ?? '').toString();
        _base.text = (cfg['baseUrl'] ?? '').toString();
      });
    } on ApiFailure catch (e) {
      if (!mounted) return;
      setState(() => _error = '配置加载失败：${e.message}');
    }
  }

  Future<void> _save() async {
    final messenger = ScaffoldMessenger.of(context);
    setState(() => _busy = true);
    try {
      await ref.read(authRepositoryProvider).api.aiConfigPut(
            apiKey: _key.text.trim().isEmpty ? null : _key.text.trim(),
            model: _model.text.trim(),
            baseUrl: _base.text.trim(),
          );
      await _load();
      _key.clear();
      messenger.showSnackBar(const SnackBar(content: Text('AI 配置已保存')));
    } on ApiFailure catch (e) {
      if (!mounted) return;
      messenger.showSnackBar(SnackBar(content: Text('保存失败：${e.message}'), duration: const Duration(seconds: 3)));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _test() async {
    setState(() {
      _testing = true;
      _testMsg = '正在测试连接…';
      _testOk = false;
    });
    try {
      final res = await ref.read(authRepositoryProvider).api.aiTest(
            target: 'global',
            baseUrl: _base.text.trim(),
            apiKey: _key.text.trim(),
            model: _model.text.trim(),
          );
      final models = (res['models'] as List?)?.length ?? 0;
      final ms = (res['latencyMs'] as num?)?.toInt() ?? 0;
      if (!mounted) return;
      setState(() {
        _testOk = true;
        _testMsg = models > 0 ? '✓ 连接正常（$ms ms）· 拉取到 $models 个模型' : '✓ 连接正常（$ms ms）· 对话探测通过';
      });
    } on ApiFailure catch (e) {
      if (!mounted) return;
      setState(() {
        _testOk = false;
        _testMsg = e.message;
      });
    } finally {
      if (mounted) setState(() => _testing = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Scaffold(
      appBar: AppBar(title: const Text('AI 设置')),
      body: ListView(
        padding: const EdgeInsets.all(12),
        children: [
          if (_error != null)
            Padding(padding: const EdgeInsets.all(4), child: Text(_error!, style: TextStyle(fontSize: 13, color: scheme.error))),
          Card(
            margin: EdgeInsets.zero,
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(children: [
                    Expanded(
                        child: Text('服务状态',
                            style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700, color: scheme.onSurface))),
                    Text(
                      _cfg == null ? '…' : (_cfg!['configured'] == true ? '已配置' : '未配置'),
                      style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                          color: _cfg?['configured'] == true ? scheme.successInk : scheme.error),
                    ),
                  ]),
                  if (_cfg != null) ...[
                    const SizedBox(height: 6),
                    Text('当前模型：${_cfg!['model'] ?? '—'} · 每日限额：${_cfg!['dailyLimit'] ?? '—'}',
                        style: TextStyle(fontSize: JianjiType.caption, color: scheme.onSurfaceVariant)),
                  ],
                ],
              ),
            ),
          ),
          const SizedBox(height: 12),
          Card(
            margin: EdgeInsets.zero,
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text('修改配置', style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700, color: scheme.onSurface)),
                  const SizedBox(height: 4),
                  Text('Key 留空 = 不修改现有 Key（防误清空）；查看侧为脱敏显示。',
                      style: TextStyle(fontSize: JianjiType.caption, color: scheme.onSurfaceVariant)),
                  const SizedBox(height: 10),
                  TextField(controller: _key, obscureText: true, decoration: const InputDecoration(hintText: 'API Key（留空不改）')),
                  const SizedBox(height: 8),
                  TextField(controller: _model, decoration: const InputDecoration(hintText: '对话模型名（如 deepseek-chat）')),
                  const SizedBox(height: 8),
                  TextField(controller: _base, decoration: const InputDecoration(hintText: '服务商 Base URL（留空不改）')),
                  const SizedBox(height: 12),
                  FilledButton(
                    onPressed: _busy ? null : _save,
                    style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(44)),
                    child: Text(_busy ? '保存中…' : '保存'),
                  ),
                  const SizedBox(height: 8),
                  OutlinedButton.icon(
                    onPressed: _testing ? null : _test,
                    icon: const Icon(Icons.bolt_outlined, size: 18),
                    label: Text(_testing ? '测试中…' : '测试连接 / 拉取模型'),
                  ),
                  if (_testMsg != null) ...[
                    const SizedBox(height: 6),
                    Text(_testMsg!,
                        style: TextStyle(
                          fontSize: 12,
                          color: _testOk ? scheme.successInk : scheme.error,
                        )),
                  ],
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}
