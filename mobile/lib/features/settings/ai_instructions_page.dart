import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_ui/material_ui.dart';

import '../../core/api_client.dart';
import '../auth/auth_controller.dart';
import '../../core/theme.dart';

/// 个人 AI 指令页（Round63：全员可用，与 Web 端 /api/ai/prefs customInstructions 同步）。
class AiInstructionsPage extends ConsumerStatefulWidget {
  const AiInstructionsPage({super.key});

  static const int maxLength = 2000;

  @override
  ConsumerState<AiInstructionsPage> createState() => _AiInstructionsPageState();
}

class _AiInstructionsPageState extends ConsumerState<AiInstructionsPage> {
  final _ctrl = TextEditingController();
  bool _loading = true;
  bool _busy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _ctrl.addListener(() => setState(() {}));
    _load();
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final d = await ref.read(authRepositoryProvider).api.aiPrefsGet();
      if (!mounted) return;
      setState(() {
        _ctrl.text = (d['customInstructions'] ?? '').toString();
        _loading = false;
      });
    } on ApiFailure catch (e) {
      if (!mounted) return;
      setState(() {
        _error = '加载失败：${e.message}';
        _loading = false;
      });
    }
  }

  Future<void> _save() async {
    final text = _ctrl.text.trim();
    if (text.length > AiInstructionsPage.maxLength) {
      setState(() => _error = '个人 AI 指令最多 ${AiInstructionsPage.maxLength} 字');
      return;
    }
    final messenger = ScaffoldMessenger.of(context);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ref.read(authRepositoryProvider).api.aiPrefsPut(customInstructions: text);
      messenger.showSnackBar(const SnackBar(content: Text('个人 AI 指令已保存')));
    } on ApiFailure catch (e) {
      if (!mounted) return;
      setState(() => _error = '保存失败：${e.message}');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final len = _ctrl.text.trim().length;
    return Scaffold(
      appBar: AppBar(title: const Text('个人 AI 指令')),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              padding: const EdgeInsets.all(12),
              children: [
                Card(
                  margin: EdgeInsets.zero,
                  child: Padding(
                    padding: const EdgeInsets.all(14),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Text('给 AI 的长期要求',
                            style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700, color: scheme.onSurface)),
                        const SizedBox(height: 4),
                        Text('问答、动手整理、改写、摘要与周报都会参考这段说明。仅对当前账号生效，多端同步。',
                            style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant)),
                        const SizedBox(height: 12),
                        TextField(
                          controller: _ctrl,
                          minLines: 5,
                          maxLines: 10,
                          maxLength: AiInstructionsPage.maxLength,
                          decoration: const InputDecoration(
                            hintText: '例如：回答尽量用列表；称呼我为「周工」；摘要控制在两句话以内',
                            counterText: '',
                          ),
                        ),
                        const SizedBox(height: 6),
                        Align(
                          alignment: Alignment.centerRight,
                          child: Text('$len / ${AiInstructionsPage.maxLength}',
                              style: TextStyle(fontSize: JianjiType.caption, color: scheme.onSurfaceVariant)),
                        ),
                        if (_error != null) ...[
                          const SizedBox(height: 6),
                          Text(_error!, style: TextStyle(fontSize: 12, color: scheme.error)),
                        ],
                        const SizedBox(height: 12),
                        FilledButton(
                          onPressed: _busy ? null : _save,
                          style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(44)),
                          child: Text(_busy ? '保存中…' : '保存'),
                        ),
                      ],
                    ),
                  ),
                ),
              ],
            ),
    );
  }
}
