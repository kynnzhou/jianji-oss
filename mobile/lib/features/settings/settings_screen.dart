import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:package_info_plus/package_info_plus.dart';

import '../../core/api_client.dart';
import '../../core/relative_time.dart';
import '../../core/theme.dart';
import '../auth/auth_controller.dart';
import '../lock/lock_settings_page.dart' show LockSettingsPage;
import '../update/update_check.dart';

/// 设置页（Round27 批4，design/round27-mobile-features.html §二）：三组入口。
/// 备份与存储/Webhook 待服务端补只读端点后随 P2 加入，不放假卡。
class SettingsScreen extends ConsumerWidget {
  const SettingsScreen({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final scheme = Theme.of(context).colorScheme;
    final user = ref.watch(authControllerProvider);
    final isAdmin = user is AuthAuthenticated && user.user.role == 'admin';

    Widget group(String title, List<Widget> rows) => Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(10, 10, 10, 4),
                child: Text(title,
                    style: TextStyle(fontSize: 11, fontWeight: FontWeight.w700, letterSpacing: .05, color: scheme.onSurfaceVariant)),
              ),
              ...rows,
            ],
          ),
        );

    Widget entry({
      required IconData icon,
      required Color tint,
      required String title,
      required String desc,
      required VoidCallback onTap,
    }) =>
        Material(
          color: scheme.surfaceContainerLowest,
          child: InkWell(
            onTap: onTap,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 13),
              decoration: BoxDecoration(border: Border(bottom: BorderSide(color: scheme.outline.withValues(alpha: 0.10)))),
              child: Row(
                children: [
                  Container(
                    width: 34,
                    height: 34,
                    decoration: BoxDecoration(color: tint, borderRadius: BorderRadius.circular(9)),
                    child: Icon(icon, size: 18, color: Colors.white),
                  ),
                  const SizedBox(width: 13),
                  Expanded(
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text(title, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600)),
                      const SizedBox(height: 1),
                      Text(desc, style: TextStyle(fontSize: 11.5, color: scheme.onSurfaceVariant)),
                    ]),
                  ),
                  Icon(Icons.chevron_right, size: 18, color: scheme.outline),
                ],
              ),
            ),
          ),
        );

    return Scaffold(
      appBar: AppBar(title: const Text('设置')),
      body: ListView(
        padding: const EdgeInsets.only(top: 4, bottom: 20),
        children: [
          group('账号与安全', [
            ClipRRect(
              borderRadius: BorderRadius.circular(12),
              child: entry(
                icon: Icons.shield_outlined,
                tint: scheme.primary,
                title: '账号安全',
                desc: '修改密码 · 活跃会话管理',
                onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const _AccountSecurityPage())),
              ),
            ),
            // Round29 A1：生物锁（冷启必锁 + 后台超时重锁 + PIN 回退）
            ClipRRect(
              borderRadius: BorderRadius.circular(12),
              child: entry(
                icon: Icons.lock_outline,
                tint: JianjiTokens.ok,
                title: '应用锁',
                desc: '指纹 / 面容 · PIN 回退 · 锁定时机',
                onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const LockSettingsPage())),
              ),
            ),
          ]),
          if (isAdmin)
            group('AI', [
              ClipRRect(
                borderRadius: BorderRadius.circular(12),
                child: entry(
                  icon: Icons.key_outlined,
                  tint: JianjiTokens.warn,
                  title: 'AI 设置',
                  desc: '服务端 Key 配置 · 模型 · 每日限额',
                  onTap: () => Navigator.of(context).push(MaterialPageRoute(builder: (_) => const _AiConfigPage())),
                ),
              ),
            ]),
          group('关于', [
            ClipRRect(
              borderRadius: BorderRadius.circular(12),
              child: entry(
                icon: Icons.info_outline,
                tint: scheme.primary,
                title: '检查更新',
                desc: '当前安装的应用版本与服务端对照',
                onTap: () async {
                  final api = ref.read(authRepositoryProvider).api;
                  String appVersion = '';
                  try {
                    final info = await PackageInfo.fromPlatform();
                    appVersion = info.version;
                  } catch (_) {}
                  String? serverVersion;
                  try {
                    serverVersion = (await api.health()).appVersion;
                  } catch (_) {}
                  if (!context.mounted) return;
                  await showUpdateCheckDialog(context, appVersion, api: api, serverVersion: serverVersion);
                },
              ),
            ),
          ]),
        ],
      ),
    );
  }
}

/// 账号安全：改密（成功即强制重登录，与 Web cred_version 吊销同语义）+ 会话列表/吊销。
class _AccountSecurityPage extends ConsumerStatefulWidget {
  const _AccountSecurityPage();

  @override
  ConsumerState<_AccountSecurityPage> createState() => _AccountSecurityPageState();
}

class _AccountSecurityPageState extends ConsumerState<_AccountSecurityPage> {
  final _old = TextEditingController();
  final _new1 = TextEditingController();
  final _new2 = TextEditingController();
  List<Map<String, dynamic>>? _sessions;
  String? _error;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _loadSessions();
  }

  @override
  void dispose() {
    _old.dispose();
    _new1.dispose();
    _new2.dispose();
    super.dispose();
  }

  Future<void> _loadSessions() async {
    try {
      final items = await ref.read(authRepositoryProvider).api.sessions();
      if (!mounted) return;
      setState(() => _sessions = items);
    } on ApiFailure catch (e) {
      if (!mounted) return;
      setState(() => _error = '会话列表加载失败：${e.message}');
    }
  }

  Future<void> _changePass() async {
    final messenger = ScaffoldMessenger.of(context);
    if (_new1.text.length < 6) {
      messenger.showSnackBar(const SnackBar(content: Text('新密码至少 6 位')));
      return;
    }
    if (_new1.text != _new2.text) {
      messenger.showSnackBar(const SnackBar(content: Text('两次输入的新密码不一致')));
      return;
    }
    setState(() => _busy = true);
    try {
      await ref.read(authRepositoryProvider).api.changePass(_old.text, _new1.text);
      if (!mounted) return;
      // 改密成功即凭据版本递增、当前令牌失效：强制回登录页（与 Web 同语义）
      messenger.showSnackBar(const SnackBar(content: Text('密码已修改，请用新密码重新登录')));
      await ref.read(authControllerProvider.notifier).forceSignOut();
    } on ApiFailure catch (e) {
      if (!mounted) return;
      setState(() => _error = '修改失败：${e.message}');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _revoke(String sid) async {
    final messenger = ScaffoldMessenger.of(context);
    try {
      await ref.read(authRepositoryProvider).api.revokeSession(sid);
      await _loadSessions();
      messenger.showSnackBar(const SnackBar(content: Text('已吊销该会话')));
    } on ApiFailure catch (e) {
      if (!mounted) return;
      setState(() => _error = '吊销失败：${e.message}');
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Scaffold(
      appBar: AppBar(title: const Text('账号安全')),
      body: ListView(
        padding: const EdgeInsets.all(12),
        children: [
          Card(
            margin: EdgeInsets.zero,
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text('修改密码', style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700, color: scheme.onSurface)),
                  const SizedBox(height: 4),
                  Text('修改成功后所有会话需重新登录（本机也不例外）。',
                      style: TextStyle(fontSize: 11.5, color: scheme.onSurfaceVariant)),
                  const SizedBox(height: 10),
                  TextField(controller: _old, obscureText: true, decoration: const InputDecoration(hintText: '当前密码')),
                  const SizedBox(height: 8),
                  TextField(controller: _new1, obscureText: true, decoration: const InputDecoration(hintText: '新密码（至少 6 位）')),
                  const SizedBox(height: 8),
                  TextField(controller: _new2, obscureText: true, decoration: const InputDecoration(hintText: '再输一遍新密码')),
                  const SizedBox(height: 12),
                  FilledButton(
                    onPressed: _busy ? null : _changePass,
                    style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(44)),
                    child: Text(_busy ? '提交中…' : '修改密码'),
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 14),
          Text('活跃会话', style: TextStyle(fontSize: 11, fontWeight: FontWeight.w700, letterSpacing: .05, color: scheme.onSurfaceVariant)),
          const SizedBox(height: 6),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.all(4),
              child: Text(_error!, style: TextStyle(fontSize: 12.5, color: scheme.error)),
            ),
          if (_sessions == null)
            const Padding(padding: EdgeInsets.all(16), child: Center(child: CircularProgressIndicator(strokeWidth: 2)))
          else
            for (final s in _sessions!)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 4),
                child: Card(
                  margin: EdgeInsets.zero,
                  child: ListTile(
                    leading: Icon(smartphoneIcon(s['ua']?.toString() ?? ''), size: 20, color: scheme.onSurfaceVariant),
                    title: Text(
                      s['current'] == true ? '本机（当前会话）' : deviceLabel(s['ua']?.toString() ?? ''),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600),
                    ),
                    subtitle: Text(
                      '${relativeTime((s['lastUsedAt'] as num?)?.toInt() ?? 0)} · ${s['ip'] ?? ''}',
                      style: TextStyle(fontSize: 11.5, color: scheme.onSurfaceVariant),
                    ),
                    trailing:
                        s['current'] == true ? null : TextButton(onPressed: () => _revoke(s['sid'] as String), child: const Text('吊销')),
                  ),
                ),
              ),
        ],
      ),
    );
  }

  IconData smartphoneIcon(String ua) =>
      ua.toLowerCase().contains('mobile') || ua.toLowerCase().contains('android') ? Icons.smartphone : Icons.desktop_windows_outlined;

  String deviceLabel(String ua) {
    if (ua.isEmpty) return '其他会话';
    if (ua.toLowerCase().contains('android')) return 'Android 会话';
    if (ua.toLowerCase().contains('windows')) return 'Windows 会话';
    if (ua.toLowerCase().contains('mac')) return 'Mac 会话';
    return '会话';
  }
}

/// AI 设置（仅管理员）：查看当前配置 + 修改 Key/模型/限额。
class _AiConfigPage extends ConsumerStatefulWidget {
  const _AiConfigPage();

  @override
  ConsumerState<_AiConfigPage> createState() => _AiConfigPageState();
}

class _AiConfigPageState extends ConsumerState<_AiConfigPage> {
  final _key = TextEditingController();
  final _model = TextEditingController();
  final _base = TextEditingController();
  Map<String, dynamic>? _cfg;
  String? _error;
  bool _busy = false;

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
        // 回填全员共用的默认模型（defaultModel）。cfg['model'] 是本人生效模型——管理员配了
        // 个人服务时是个人模型名，拿它回填再随保存提交，会把个人模型名写进共享配置。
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

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Scaffold(
      appBar: AppBar(title: const Text('AI 设置')),
      body: ListView(
        padding: const EdgeInsets.all(12),
        children: [
          if (_error != null)
            Padding(padding: const EdgeInsets.all(4), child: Text(_error!, style: TextStyle(fontSize: 12.5, color: scheme.error))),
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
                            style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700, color: scheme.onSurface))),
                    Text(
                      _cfg == null ? '…' : (_cfg!['configured'] == true ? '已配置' : '未配置'),
                      style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                          color: _cfg?['configured'] == true ? JianjiTokens.ok : scheme.error),
                    ),
                  ]),
                  if (_cfg != null) ...[
                    const SizedBox(height: 6),
                    Text('当前模型：${_cfg!['model'] ?? '—'} · 每日限额：${_cfg!['dailyLimit'] ?? '—'}',
                        style: TextStyle(fontSize: 11.5, color: scheme.onSurfaceVariant)),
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
                  Text('修改配置', style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700, color: scheme.onSurface)),
                  const SizedBox(height: 4),
                  Text('Key 留空 = 不修改现有 Key（防误清空）；查看侧为脱敏显示。',
                      style: TextStyle(fontSize: 11.5, color: scheme.onSurfaceVariant)),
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
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}
