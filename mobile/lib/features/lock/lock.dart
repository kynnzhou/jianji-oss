/// Round29 A1：生物锁（Notesnook 模式）——Gate/锁屏。
/// 冷启必锁 + 切后台超时重锁（0=立即 1=1分钟 2=5分钟 3=仅冷启）；
/// 生物识别失败/不可用回退 App 内 6 位 PIN（存储与校验见 pin_store.dart）。
/// Round49 拆分（守 300 行规则）：PIN 存储 → pin_store.dart；设置页 → lock_settings_page.dart。
library;

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:local_auth/local_auth.dart';

import '../../core/theme.dart';
import '../auth/auth_controller.dart' show AuthAuthenticated, authControllerProvider;
import '../capture/capture_text.dart' show shouldLockOnResume;
import 'pin_store.dart';

/// 当前是否处于应用锁锁定态（Round49）。初值 true——冷启动到锁定设置读出之前「先当锁着」：
/// 速记页的「点开即录」据此在锁屏背后不开麦（宁可不录，不能绕过生物锁）。
/// 由 LockGate 独家写入；未启用应用锁的账号在闸门初始化后即为 false。
class AppLockedNotifier extends Notifier<bool> {
  @override
  bool build() => true;
  void set(bool v) => state = v;
}

final appLockedProvider = NotifierProvider<AppLockedNotifier, bool>(AppLockedNotifier.new);

// ---------- LockGate：包住 HomeShell，锁定时上遮罩 ----------

class LockGate extends ConsumerStatefulWidget {
  const LockGate({super.key, required this.child});

  final Widget child;

  @override
  ConsumerState<LockGate> createState() => _LockGateState();
}

class _LockGateState extends ConsumerState<LockGate> with WidgetsBindingObserver {
  bool _locked = false; // 冷启即锁（仅冷启档也走这里）
  int? _hiddenAt;
  bool _inited = false;
  final _prefs = AppLockPrefs();

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _initLock();
  }

  Future<void> _initLock() async {
    final enabled = await _prefs.readEnabled();
    if (!mounted) return;
    _setLocked(enabled);
    _inited = true;
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) async {
    if (!_inited) return;
    if (state == AppLifecycleState.hidden) {
      _hiddenAt = DateTime.now().millisecondsSinceEpoch;
    } else if (state == AppLifecycleState.resumed && _hiddenAt != null) {
      final elapsed = DateTime.now().millisecondsSinceEpoch - _hiddenAt!;
      _hiddenAt = null;
      final enabled = await _prefs.readEnabled();
      final mode = await _prefs.readMode();
      if (mounted && shouldLockOnResume(enabled: enabled, mode: mode, hiddenElapsedMs: elapsed)) {
        _setLocked(true);
      }
    }
  }

  /// 锁定态的唯一写入口：本地遮罩与 [appLockedProvider] 同步——速记页据它判断
  /// 「点开即录」此刻能不能开（锁屏背后不录音，Round49）。
  void _setLocked(bool v) {
    setState(() => _locked = v);
    ref.read(appLockedProvider.notifier).set(v);
  }

  void _unlock() => _setLocked(false);

  @override
  Widget build(BuildContext context) {
    final auth = ref.watch(authControllerProvider);
    if (auth is! AuthAuthenticated) return widget.child;
    return Stack(children: [widget.child, if (_locked) _LockScreen(onUnlock: _unlock, prefs: _prefs)]);
  }
}

// ---------- 锁屏 ----------

class _LockScreen extends ConsumerStatefulWidget {
  const _LockScreen({required this.onUnlock, required this.prefs});

  final VoidCallback onUnlock;
  final AppLockPrefs prefs;

  @override
  ConsumerState<_LockScreen> createState() => _LockScreenState();
}

class _LockScreenState extends ConsumerState<_LockScreen> {
  String _pin = '';
  String _error = '';
  bool _bioTried = false;
  bool _usePin = false;

  @override
  void initState() {
    super.initState();
    _tryBiometric();
  }

  Future<void> _tryBiometric() async {
    if (_bioTried) return;
    _bioTried = true;
    try {
      final auth = LocalAuthentication();
      final ok = await auth.authenticate(
        localizedReason: '验证指纹 / 面容解锁简记',
        options: const AuthenticationOptions(biometricOnly: false, stickyAuth: true, useErrorDialogs: true),
      );
      if (ok && mounted) widget.onUnlock();
    } catch (_) {
      // 生物失败/不可用/锁定：一律回落 PIN 键盘
      if (mounted) setState(() => _usePin = true);
    }
  }

  Future<void> _submitPin() async {
    final stored = await widget.prefs.readPin();
    if (stored == null) return;
    if (await pinMatches(stored, _pin)) {
      // 审计 #5：旧格式（无盐 SHA-256）验证通过即静默迁移到 PBKDF2+secure_storage
      if (!stored.startsWith('pbkdf2\$')) {
        try {
          await widget.prefs.upgradePin(_pin);
        } catch (_) {/* 迁移失败不影响本次解锁 */}
      }
      widget.onUnlock();
    } else {
      setState(() {
        _error = 'PIN 不正确';
        _pin = '';
      });
    }
  }
  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: JianjiTokens.darkBgPage,
      body: Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              width: 64, height: 64,
              decoration: BoxDecoration(shape: BoxShape.circle, color: Colors.white.withValues(alpha: .12)),
              child: const Icon(Icons.lock, color: Colors.white, size: 28),
            ),
            const SizedBox(height: 14),
            const Text('简记已锁定', style: TextStyle(color: Colors.white, fontSize: 15, fontWeight: FontWeight.w600)),
            if (!_usePin) ...[
              const SizedBox(height: 4),
              const Text('验证指纹 / 面容继续', style: TextStyle(color: Colors.white70, fontSize: JianjiType.caption)),
              const SizedBox(height: 16),
              OutlinedButton(
                onPressed: () => setState(() => _usePin = true),
                style: OutlinedButton.styleFrom(foregroundColor: Colors.white),
                child: const Text('使用 PIN 解锁'),
              ),
              TextButton(onPressed: _tryBiometric, child: const Text('重试验证', style: TextStyle(color: Colors.white60, fontSize: JianjiType.caption))),
            ] else ...[
              const SizedBox(height: 10),
              Text(_pin.padRight(6, '·'), style: const TextStyle(color: Colors.white, fontSize: 22, letterSpacing: 8)),
              if (_error.isNotEmpty) Text(_error, style: const TextStyle(color: JianjiTokens.darkDanger, fontSize: JianjiType.caption)),
              const SizedBox(height: 8),
              _pinPad(),
            ],
          ],
        ),
      ),
    );
  }

  Widget _pinPad() {
    return SizedBox(
      width: 220,
      child: GridView.count(
        crossAxisCount: 3,
        shrinkWrap: true,
        mainAxisSpacing: 8,
        crossAxisSpacing: 8,
        childAspectRatio: 2.2,
        children: [
          for (final n in ['1', '2', '3', '4', '5', '6', '7', '8', '9', '⌫', '0', '✓'])
            OutlinedButton(
              onPressed: () => _pinKey(n),
              style: OutlinedButton.styleFrom(foregroundColor: Colors.white, side: BorderSide(color: Colors.white.withValues(alpha: .25))),
              child: Text(n, style: const TextStyle(fontSize: 15)),
            ),
        ],
      ),
    );
  }

  Future<void> _pinKey(String k) async {
    if (k == '⌫') {
      if (_pin.isNotEmpty) setState(() => _pin = _pin.substring(0, _pin.length - 1));
    } else if (k == '✓') {
      await _submitPin();
    } else if (_pin.length < 6) {
      setState(() {
        _pin += k;
        _error = '';
      });
      if (_pin.length == 6) await _submitPin();
    }
  }
}
