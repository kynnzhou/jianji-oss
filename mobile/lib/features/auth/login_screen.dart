import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/password_rule.dart';
import '../../core/registration_policy.dart';
import '../../core/theme.dart';
import 'auth_controller.dart';
import 'auth_shell.dart';
import 'captcha_field.dart';
import 'register_extras.dart';
import 'server_connect.dart';
import 'server_dialog.dart';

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
  // Round67：地址是「手机上用」深链带过来并经用户确认后填上的（不是手输）——多一句说明，手动改地址后摘掉
  bool _autoFilled = false;
  // Round68：这台服务器的注册方式（没取到 = null，按上一版的样子走）；「申请已提交」页；登录时账号在审核中 / 未通过
  RegistrationPolicy? _policy;
  bool _submitted = false;
  ApiFailure? _loginStatus;

  final _formKey = GlobalKey<FormState>();
  final _name = TextEditingController();
  final _pass = TextEditingController();
  final _pass2 = TextEditingController();
  final _invite = TextEditingController();
  final _note = TextEditingController();
  late final CaptchaController _captcha;
  bool _showPass = false;

  @override
  void initState() {
    super.initState();
    _captcha = CaptchaController(ref.read(authRepositoryProvider).api);
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      // 深链带来的地址排在已保存的服务器之前：它更近、且是用户刚在别处确认过的
      final prefill = ref.read(connectPrefillProvider);
      if (prefill != null) return _applyPrefill(prefill);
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
    _note.dispose();
    _captcha.dispose();
    super.dispose();
  }

  /// 深链确认后填入地址：取走即清（只填一次），用户之后的操作不受它牵制。
  void _applyPrefill(String? url) {
    if (url == null || !mounted) return;
    ref.read(connectPrefillProvider.notifier).set(null);
    _rebindServer(url, autoFilled: true);
  }

  /// 服务器地址变了：上一台的注册方式与验证码都不作数，注册页按新服务器重问一次。
  void _rebindServer(String url, {required bool autoFilled}) {
    setState(() {
      _server = url;
      _autoFilled = autoFilled;
      _error = null;
      _loginStatus = null;
      _policy = null;
    });
    _captcha.discard();
    if (_registerMode) _loadPolicy();
  }

  void _switchMode(bool toRegister) {
    setState(() {
      _registerMode = toRegister;
      _error = null;
      _submitted = false;
      _loginStatus = null;
    });
    if (toRegister) _loadPolicy();
  }

  /// 问服务器现在是哪种注册方式（Round68）。取不到就维持上一版的样子，提交时听服务端的。
  Future<void> _loadPolicy() async {
    final server = _server;
    if (server == null || JianjiApi.validateBaseUrl(server) != null) return;
    final policy = await fetchRegistrationPolicy(ref.read(authRepositoryProvider).api, server);
    if (!mounted || server != _server) return; // 等待期间换了服务器：这份不作数
    setState(() => _policy = policy);
    _fetchCaptchaIfNeeded();
  }

  void _fetchCaptchaIfNeeded() {
    if (registerFormSpec(_policy).captcha && !_captcha.ready && !_captcha.loading) _captcha.refresh();
  }

  /// 人一开始改账号或密码，上一回的「审核中 / 未通过」说明就收起——留着会让人以为这次也被拒了。
  /// 普通的红字（密码错误等）照旧留到下一次提交，行为不变。
  void _editLoginStatus() {
    final s = _loginStatus;
    if (s != null && isReviewStatus(s.code)) setState(() => _loginStatus = null);
  }

  String? _validatePass(String? v) => _registerMode ? passLenError(v) : null;

  /// 注册提交前的本地检查：两次密码一致、验证码有图也填了。返回给人看的一句；null = 可以提交。
  String? _registerProblem() => _pass.text != _pass2.text
      ? '两次输入的密码不一致'
      : registerProblem(registerFormSpec(_policy), captchaReady: _captcha.ready, captchaAnswer: _captcha.answer.text);

  Future<void> _submit() async {
    if (_busy) return; // 连点、还没回：后一下不算
    final problem = _server == null || _server!.isEmpty ? '请先填写简记服务器地址' : JianjiApi.validateBaseUrl(_server!);
    final blocked = _registerMode ? _registerProblem() : null;
    if (problem != null || blocked != null) {
      setState(() => _error = problem ?? blocked);
      return;
    }
    if (!(_formKey.currentState?.validate() ?? true)) return;
    setState(() {
      _busy = true;
      _error = null;
      _loginStatus = null;
    });
    final ctrl = ref.read(authControllerProvider.notifier);
    try {
      if (_registerMode) {
        await _register(ctrl);
      } else {
        final failure = await ctrl.login(serverUrl: _server!, name: _name.text.trim(), password: _pass.text);
        if (mounted) setState(() => _loginStatus = failure);
      }
    } catch (e) {
      // 兜底：任何漏网异常都转可见文案（红线 10），绝不让按钮无声卡死
      if (!mounted) return;
      setState(() => _error = '登录失败：$e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _register(AuthController ctrl) async {
    final spec = registerFormSpec(_policy);
    final r = await ctrl.register(
        serverUrl: _server!,
        name: _name.text.trim(),
        password: _pass.text,
        inviteToken: spec.inviteField ? _invite.text.trim() : '',
        captchaId: spec.captcha ? (_captcha.challenge?.id ?? '') : '',
        captchaAnswer: spec.captcha ? _captcha.answer.text.trim() : '',
        note: spec.noteField ? _note.text.trim() : '');
    if (!mounted) return;
    final failure = r.failure;
    setState(() {
      _policy = policyAfterRegisterFailure(_policy, failure?.code ?? '') ?? _policy;
      if (r.outcome == RegisterOutcome.pending) {
        _submitted = true; // 「申请已提交」页：密码不留，用户名留着（回去登录时已填好）
        _pass.clear();
        _pass2.clear();
      } else {
        _error = failure?.message; // 被拒：已填的内容都留着，改一下再提交
      }
    });
    if (failure != null && captchaStaleAfter(failure.code)) {
      _captcha.refresh(); // 答错了：那张图已作废，换一张
    } else {
      _fetchCaptchaIfNeeded(); // 刚被服务端要求验证码：图还没取
    }
  }

  Future<void> _editServer() async {
    final url = await showDialog<String>(
      context: context,
      builder: (ctx) => ServerDialog(initial: _server ?? '', remembered: _server),
    );
    if (!mounted || url == null || url.isEmpty || url.trim() == _server) return;
    _rebindServer(url.trim(), autoFilled: false); // 换成自己填的地址：不再说「已自动填好」
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(authControllerProvider);
    // 冷启动被静默登出（非 401：服务器不可达等）时原因必须可见（红线 10）
    ref.listen<AuthState>(authControllerProvider, (prev, next) {
      if (next is AuthUnauthenticated && next.bootError != null) {
        setState(() => _error = '会话恢复失败：${next.bootError}，请确认服务器地址后重新登录');
      }
    });
    // 登录页已经开着时又确认了一个连接请求：当场填入
    ref.listen<String?>(connectPrefillProvider, (prev, next) => _applyPrefill(next));
    if (_submitted) {
      return AuthScaffold(
          child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [const AuthHeader(), PendingSubmittedPanel(onBack: () => _switchMode(false))]));
    }
    final spec = registerFormSpec(_policy);
    final busy = state is AuthBusy || _busy;
    final status = _loginStatus;
    final review = status != null && isReviewStatus(status.code); // 审核中 / 未通过：说明条代替红字
    final error = status != null && !review ? status.message : _error;
    return AuthScaffold(
      child: Form(
        key: _formKey,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const AuthHeader(),
            const SizedBox(height: 24),
            ServerChip(url: _server, onTap: _editServer),
            if (_autoFilled) ...[
              const SizedBox(height: 8),
              Row(children: [
                Icon(Icons.check_circle_outline, size: 14, color: Theme.of(context).colorScheme.successInk),
                const SizedBox(width: 6),
                Text('服务器地址已自动填好', style: TextStyle(fontSize: 12, color: Theme.of(context).colorScheme.successInk)),
              ]),
            ],
            const SizedBox(height: 12),
            if (_registerMode && spec.note != RegisterNote.none) RegisterModeBanner(note: spec.note),
            TextFormField(
              controller: _name,
              autofillHints: const [AutofillHints.username],
              textInputAction: TextInputAction.next,
              onChanged: (_) => _editLoginStatus(),
              decoration: const InputDecoration(labelText: '用户名', hintText: '用户名'),
              validator: (v) => (_name.text.trim().isEmpty) ? '请输入用户名' : null,
            ),
            const SizedBox(height: 10),
            TextFormField(
              controller: _pass,
              obscureText: !_showPass,
              textInputAction: _registerMode ? TextInputAction.next : TextInputAction.done,
              onFieldSubmitted: (_) => _registerMode ? null : _submit(),
              onChanged: (_) => _editLoginStatus(),
              autofillHints: const [AutofillHints.password],
              validator: _validatePass,
              decoration: InputDecoration(
                labelText: '密码',
                hintText: _registerMode ? '密码（至少 $kMinPassLen 位）' : '密码',
                suffixIcon: IconButton(
                  tooltip: _showPass ? '隐藏密码' : '显示密码',
                  icon: Icon(_showPass ? Icons.visibility_off_outlined : Icons.visibility_outlined,
                      size: 20, color: Theme.of(context).colorScheme.onSurfaceVariant),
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
                decoration: const InputDecoration(labelText: '确认密码', hintText: '确认密码'),
              ),
              const SizedBox(height: 10),
              RegisterExtras(spec: spec, captcha: _captcha, note: _note, invite: _invite, onDone: _submit),
            ] else if (review)
              LoginStatusBanner(failure: status),
            const SizedBox(height: 14),
            if (error != null) AuthErrorText(error),
            AuthSubmitButton(label: _registerMode ? spec.submitLabel : '登录', busy: busy, onPressed: _submit),
            AuthFooter(
              switchLabel: _registerMode ? '已有账号？返回登录' : '没有账号？创建新用户',
              onSwitch: busy ? null : () => _switchMode(!_registerMode),
            ),
          ],
        ),
      ),
    );
  }
}
