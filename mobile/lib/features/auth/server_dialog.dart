import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/theme.dart';
import 'auth_controller.dart';

/// 登录页顶部的服务器地址条：显示当前地址，点一下换服务器。
class ServerChip extends StatelessWidget {
  const ServerChip({super.key, required this.url, required this.onTap});

  final String? url;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final empty = url == null || url!.isEmpty;
    return InkWell(
      borderRadius: BorderRadius.circular(10),
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        decoration: BoxDecoration(
          color: scheme.surfaceContainer,
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: scheme.onSurface.withValues(alpha: 0.08)),
        ),
        child: Row(
          children: [
            Icon(Icons.cloud_outlined, size: 18, color: scheme.onSurfaceVariant),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                empty ? '未设置服务器地址' : url!,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 13,
                  fontFamily: 'monospace',
                  color: empty ? scheme.onSurfaceVariant : scheme.onSurface,
                ),
              ),
            ),
            Text('切换', style: TextStyle(fontSize: 12, color: scheme.primary)),
          ],
        ),
      ),
    );
  }
}

/// 手动填写 / 更换服务器地址的对话框：可「测试连接」，列出用过的地址供点选。
/// Round67 从 login_screen.dart 拆出（登录页加了深链填地址的逻辑，先拆再加，守 300 行规则）。
class ServerDialog extends ConsumerStatefulWidget {
  const ServerDialog({super.key, required this.initial, this.remembered});

  final String initial;
  final String? remembered;

  @override
  ConsumerState<ServerDialog> createState() => _ServerDialogState();
}

class _ServerDialogState extends ConsumerState<ServerDialog> {
  late final TextEditingController _url = TextEditingController(text: widget.initial);
  String? _healthLine;
  bool _healthOk = false;

  @override
  void dispose() {
    _url.dispose();
    super.dispose();
  }

  Future<void> _probe() async {
    final addrErr = JianjiApi.validateBaseUrl(_url.text);
    if (addrErr != null) {
      setState(() {
        _healthOk = false;
        _healthLine = addrErr;
      });
      return;
    }
    final api = JianjiApi();
    try {
      api.setBaseUrl(_url.text.trim());
      final h = await api.health();
      if (!mounted) return;
      setState(() {
        _healthOk = true;
        _healthLine = '连接成功 · 简记 ${h.appVersion}';
      });
    } on ApiFailure catch (e) {
      if (!mounted) return;
      setState(() {
        _healthOk = false;
        _healthLine = e.message;
      });
    } finally {
      await api.close();
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final remembered = ref.watch(rememberedServersProvider).value ?? const <String>[];
    return AlertDialog(
      title: const Text('简记服务器'),
      content: SizedBox(
        width: 420,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            TextField(
              controller: _url,
              keyboardType: TextInputType.url,
              decoration: const InputDecoration(
                hintText: 'http://192.168.1.100:18000',
                helperText: '模拟器调试本机服务用 http://10.0.2.2:8008；局域网填 NAS/电脑 IP',
              ),
            ),
            if (_healthLine != null)
              Padding(
                padding: const EdgeInsets.only(top: 8),
                child: Text(_healthLine!,
                    style: TextStyle(fontSize: 12, color: _healthOk ? scheme.successInk : scheme.error)),
              ),
            if (remembered.isNotEmpty) ...[
              const SizedBox(height: 12),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  for (final s in remembered)
                    ActionChip(
                      label: Text(s, style: const TextStyle(fontSize: 12)),
                      onPressed: () => setState(() => _url.text = s),
                    ),
                ],
              ),
            ],
          ],
        ),
      ),
      actions: [
        TextButton(onPressed: _probe, child: const Text('测试连接')),
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('取消')),
        FilledButton(
          onPressed: () {
            final addrErr = JianjiApi.validateBaseUrl(_url.text);
            if (addrErr != null) {
              setState(() {
                _healthOk = false;
                _healthLine = addrErr;
              });
              return;
            }
            Navigator.pop(context, _url.text.trim());
          },
          child: const Text('使用'),
        ),
      ],
    );
  }
}

final rememberedServersProvider = FutureProvider<List<String>>(
    (ref) => ref.watch(authRepositoryProvider).serverList());
