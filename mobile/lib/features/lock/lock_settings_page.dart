/// 应用锁设置子页（Round29 A1；Round49 从 lock.dart 拆出，守 300 行规则）。
library;

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:local_auth/local_auth.dart';

import '../../core/theme.dart';
import 'pin_store.dart';

class LockSettingsPage extends ConsumerStatefulWidget {
  const LockSettingsPage({super.key});

  @override
  ConsumerState<LockSettingsPage> createState() => _LockSettingsPageState();
}

class _LockSettingsPageState extends ConsumerState<LockSettingsPage> {
  bool _enabled = false;
  int _mode = 1;
  bool _loading = true;
  final _prefs = AppLockPrefs();

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final enabled = await _prefs.readEnabled();
    final mode = await _prefs.readMode();
    if (!mounted) return;
    setState(() {
      _enabled = enabled;
      _mode = mode;
      _loading = false;
    });
  }

  Future<void> _toggle(bool on) async {
    if (on) {
      final pinOk = await _askSetPin();
      if (!mounted) return;
      if (pinOk != true) return;
      try {
        await LocalAuthentication().authenticate(localizedReason: '确认开启应用锁', options: const AuthenticationOptions(biometricOnly: false, stickyAuth: true));
      } catch (_) {
        // 生物不可用不阻断：PIN 即主锁
      }
    }
    await _prefs.write(enabled: on);
    if (mounted) setState(() => _enabled = on);
  }

  Future<bool?> _askSetPin() {
    final c1 = TextEditingController();
    return showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('设置解锁 PIN'),
        content: TextField(controller: c1, autofocus: true, keyboardType: TextInputType.number, obscureText: true, maxLength: 6,
            decoration: const InputDecoration(labelText: '6 位数字 PIN（生物识别的回退方式）')),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('取消')),
          FilledButton(
            onPressed: () async {
              final pin = c1.text.trim();
              if (pin.length < 6) return;
              await _prefs.writePin(pin);
              if (c.mounted) Navigator.pop(c, true);
            },
            child: const Text('确定'),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const Scaffold(body: Center(child: CircularProgressIndicator()));
    return Scaffold(
      appBar: AppBar(title: const Text('应用锁')),
      body: ListView(
        children: [
          SwitchListTile(
            title: const Text('启用应用锁'),
            subtitle: const Text('打开简记或切回前台时需验证'),
            value: _enabled,
            onChanged: _toggle,
          ),
          if (_enabled) ...[
            Padding(padding: const EdgeInsets.fromLTRB(16, 14, 16, 6), child: Text('锁定时机（切后台超过该时长需重新验证）', style: TextStyle(fontSize: JianjiType.caption, color: Theme.of(context).colorScheme.onSurfaceVariant))),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16),
              child: SegmentedButton<int>(
                segments: const [
                  ButtonSegment(value: 0, label: Text('立即')),
                  ButtonSegment(value: 1, label: Text('1 分钟')),
                  ButtonSegment(value: 2, label: Text('5 分钟')),
                  ButtonSegment(value: 3, label: Text('仅冷启')),
                ],
                selected: {_mode},
                onSelectionChanged: (s) async {
                  await _prefs.write(mode: s.first);
                  setState(() => _mode = s.first);
                },
              ),
            ),
            ListTile(
              title: const Text('修改 PIN'),
              subtitle: const Text('生物识别失败/不可用时的回退方式'),
              trailing: const Icon(Icons.chevron_right),
              onTap: () => _askSetPin(),
            ),
          ],
        ],
      ),
    );
  }
}
