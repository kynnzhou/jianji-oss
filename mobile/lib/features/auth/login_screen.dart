import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/brand_mark.dart';
import '../../core/theme.dart';
import 'auth_controller.dart';

class LoginScreen extends ConsumerStatefulWidget {
  const LoginScreen({super.key});

  @override
  ConsumerState<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends ConsumerState<LoginScreen> {
  bool _registerMode = false;
  String? _server;
  String? _error;
  bool _busy = false;

  final _formKey = GlobalKey<FormState>();
  final _name = TextEditingController();
  final _pass = TextEditingController();
  final _pass2 = TextEditingController();
  final _invite = TextEditingController();
  bool _showPass = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      final saved = await ref.read(authRepositoryProvider).selectedServer();
      if (mounted) setState(() => _server = saved);
    });
  }

  @override
  void dispose() {
    _name.dispose();
    _pass.dispose();
    _pass2.dispose();
    _invite.dispose();
    super.dispose();
  }

  void _switchMode(bool toRegister) {
    setState(() {
      _registerMode = toRegister;
      _error = null;
    });
  }

  String? _validatePass(String? v) {
    if (!_registerMode) return null;
    if ((v ?? '').length < 8) return '密码至少 8 位';
    return null;
  }

  Future<void> _submit() async {
    if (_server == null || _server!.isEmpty) {
      setState(() => _error = '请先填写简记服务器地址');
      return;
    }
    final addrErr = JianjiApi.validateBaseUrl(_server!);
    if (addrErr != null) {
      setState(() => _error = addrErr);
      return;
    }
    if (!(_formKey.currentState?.validate() ?? true)) return;
    if (_registerMode && _pass.text != _pass2.text) {
      setState(() => _error = '两次输入的密码不一致');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    final ctrl = ref.read(authControllerProvider.notifier);
    try {
      final err = _registerMode
          ? await ctrl.register(
              serverUrl: _server!, name: _name.text.trim(),
              password: _pass.text, inviteToken: _invite.text.trim())
          : await ctrl.login(
              serverUrl: _server!, name: _name.text.trim(), password: _pass.text);
      if (!mounted) return;
      setState(() => _error = err);
    } catch (e) {
      // 兜底：任何漏网异常都转可见文案（红线 10），绝不让按钮无声卡死
      if (!mounted) return;
      setState(() => _error = '登录失败：$e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _editServer() async {
    final url = await showDialog<String>(
      context: context,
      builder: (ctx) => ServerDialog(initial: _server ?? '', remembered: _server),
    );
    if (url != null && url.isNotEmpty) setState(() => _server = url.trim());
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final state = ref.watch(authControllerProvider);
    // 冷启动被静默登出（非 401：服务器不可达等）时原因必须可见（红线 10）
    ref.listen<AuthState>(authControllerProvider, (prev, next) {
      if (next is AuthUnauthenticated && next.bootError != null) {
        setState(() =>
            _error = '会话恢复失败：${next.bootError}，请确认服务器地址后重新登录');
      }
    });
    final busy = state is AuthBusy || _busy;
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 32),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 360),
              child: Form(
                key: _formKey,
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Center(child: BrandMark(size: 64)),
                    const SizedBox(height: 14),
                    Center(
                      child: Text('简记',
                          style: TextStyle(fontSize: 22, fontWeight: FontWeight.w700, color: scheme.onSurface)),
                    ),
                    const SizedBox(height: 4),
                    Center(
                      child: Text('三栏笔记 · 多用户 · AI 助手',
                          style: TextStyle(fontSize: 13, color: scheme.onSurfaceVariant)),
                    ),
                    const SizedBox(height: 24),
                    _ServerChip(url: _server, onTap: _editServer),
                    const SizedBox(height: 12),
                    TextFormField(
                      controller: _name,
                      autofillHints: const [AutofillHints.username],
                      textInputAction: TextInputAction.next,
                      decoration: const InputDecoration(hintText: '用户名'),
                      validator: (v) => (_name.text.trim().isEmpty) ? '请输入用户名' : null,
                    ),
                    const SizedBox(height: 10),
                    TextFormField(
                      controller: _pass,
                      obscureText: !_showPass,
                      textInputAction: _registerMode ? TextInputAction.next : TextInputAction.done,
                      onFieldSubmitted: (_) => _registerMode ? null : _submit(),
                      autofillHints: const [AutofillHints.password],
                      validator: _validatePass,
                      decoration: InputDecoration(
                        hintText: _registerMode ? '密码（至少 8 位）' : '密码',
                        suffixIcon: IconButton(
                          tooltip: _showPass ? '隐藏密码' : '显示密码',
                          icon: Icon(_showPass ? Icons.visibility_off_outlined : Icons.visibility_outlined,
                              size: 20, color: scheme.onSurfaceVariant),
                          onPressed: () => setState(() => _showPass = !_showPass),
                        ),
                      ),
                    ),
                    if (_registerMode) ...[
                      const SizedBox(height: 10),
                      TextFormField(
                        controller: _pass2,
                        obscureText: !_showPass,
                        textInputAction: TextInputAction.next,
                        decoration: const InputDecoration(hintText: '确认密码'),
                      ),
                      const SizedBox(height: 10),
                      TextFormField(
                        controller: _invite,
                        textInputAction: TextInputAction.done,
                        onFieldSubmitted: (_) => _submit(),
                        decoration: const InputDecoration(
                          hintText: '邀请码（可选）',
                          helperText: '已有用户的服务器需管理员邀请链接开通；留空则联系管理员',
                          helperMaxLines: 2,
                        ),
                      ),
                    ],
                    const SizedBox(height: 14),
                    if (_error != null)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 10),
                        child: Text(_error!, style: TextStyle(color: scheme.error, fontSize: 13)),
                      ),
                    FilledButton(
                      onPressed: busy ? null : _submit,
                      child: busy
                          ? const SizedBox(
                              width: 20, height: 20,
                              child: CircularProgressIndicator(strokeWidth: 2.2, color: Colors.white))
                          : Text(_registerMode ? '创建并进入' : '登 录'),
                    ),
                    const SizedBox(height: 6),
                    TextButton(
                      onPressed: busy ? null : () => _switchMode(!_registerMode),
                      child: Text(_registerMode ? '已有账号？返回登录' : '没有账号？创建新用户'),
                    ),
                    Center(
                      child: Text(
                        '忘记密码请联系管理员重置；登录令牌仅存本机 Keystore；内网 http 为明文连接，公网访问请部署 HTTPS',
                        textAlign: TextAlign.center,
                        style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _ServerChip extends StatelessWidget {
  const _ServerChip({required this.url, required this.onTap});

  final String? url;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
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
                url == null || url!.isEmpty ? '未设置服务器地址' : url!,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 13,
                  fontFamily: 'monospace',
                  color: url == null || url!.isEmpty ? scheme.onSurfaceVariant : scheme.onSurface,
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
                    style: TextStyle(fontSize: 12, color: _healthOk ? JianjiTokens.ok : scheme.error)),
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
