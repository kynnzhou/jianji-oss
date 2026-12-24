/// 「连接到这台服务器」深链（Round67；设计稿 design/round67-mobile-entry.html 第四节）。
///
/// 网页端设置里「手机上用」的二维码与扫码落地页会发出 jianji://connect?server=<地址>，安卓在这里接住，
/// 按现状处理，不悄悄把人切走：
///   已登录的就是这台 → 提示一句；已登录另一台 → 问一句，确认后登出并把地址填进登录页；
///   还没登录 → 问一句，确认后把地址填进登录页。
/// 这个链接任何网页、其它 App 都能发，所以地址一律先给用户过目、确认了才生效；
/// 地址像不像服务器只在这一处判（parseConnectServer），原生侧只负责暂存与转交。
library;

import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/logout_warning.dart';
import 'auth_controller.dart';
import 'providers.dart';

enum ConnectDecision { invalid, alreadyConnected, switchServer, freshLogin }

class ConnectPlan {
  const ConnectPlan._(this.decision, this.server);

  final ConnectDecision decision;

  /// 规范化后的目标地址；请求不像地址时为 null
  final String? server;
}

/// 深链里的 server → 规范化后的服务器地址。只认完整的 http(s) 地址（协议 + 主机，可带端口），
/// 不像就返回 null——不猜、不替用户补：登录页手输才走 normalizeBaseUrl 的容错，这里来自 App 外部。
String? parseConnectServer(String? raw) {
  final s = raw?.trim() ?? '';
  if (s.isEmpty) return null;
  final uri = Uri.tryParse(s);
  if (uri == null || (uri.scheme != 'http' && uri.scheme != 'https')) return null;
  if (uri.host.isEmpty || uri.userInfo.isNotEmpty) return null;
  if (uri.hasQuery || uri.hasFragment) return null;
  if (uri.path.isNotEmpty && uri.path != '/') return null;
  if (uri.hasPort && uri.port == 0) return null;
  if (JianjiApi.validateBaseUrl(s) != null) return null;
  return uri.replace(path: '').toString();
}

/// 用户手输或登录时存下的地址 → 解析结果。已经是完整 http(s) 地址的照原样解析（大小写由 Uri 归一），
/// 其余才走 normalizeBaseUrl 的容错（全角标点、缺协议）。
Uri? _serverUri(String s) {
  final direct = Uri.tryParse(s.trim());
  if (direct != null && (direct.scheme == 'http' || direct.scheme == 'https')) return direct;
  return Uri.tryParse(JianjiApi.normalizeBaseUrl(s));
}

/// 两份地址是不是同一台服务器：协议、主机、端口、路径逐项比；大小写、结尾斜杠、缺省端口不算差异。
bool sameServer(String a, String b) {
  final x = _serverUri(a);
  final y = _serverUri(b);
  if (x == null || y == null || x.host.isEmpty || y.host.isEmpty) return false;
  return x.scheme == y.scheme &&
      x.host == y.host &&
      x.port == y.port &&
      (x.path == '/' ? '' : x.path) == (y.path == '/' ? '' : y.path);
}

/// 深链到了该怎么做。[currentServer] = 当前登录的服务器地址，未登录传 null。
ConnectPlan resolveConnect(String? raw, String? currentServer) {
  final server = parseConnectServer(raw);
  if (server == null) return const ConnectPlan._(ConnectDecision.invalid, null);
  if (currentServer == null || currentServer.trim().isEmpty) {
    return ConnectPlan._(ConnectDecision.freshLogin, server);
  }
  return ConnectPlan._(
      sameServer(currentServer, server) ? ConnectDecision.alreadyConnected : ConnectDecision.switchServer,
      server);
}

/// 确认连接后要填进登录页的地址。登录页取走即清，只填一次。
class ConnectPrefillNotifier extends Notifier<String?> {
  @override
  String? build() => null;

  void set(String? url) => state = url;
}

final connectPrefillProvider =
    NotifierProvider<ConnectPrefillNotifier, String?>(ConnectPrefillNotifier.new);

/// 连接前的确认框。还没登录 = 「连接」；已登录另一台 = 「切换」，并说清要重新登录、旧服务器上的笔记不动。
/// [warning]：有未同步改动时带上会丢多少（unsyncedWarning），没有就传空串。
Future<bool> confirmConnect(
  BuildContext context, {
  required String server,
  required String? current,
  String warning = '',
}) async {
  final scheme = Theme.of(context).colorScheme;
  final switching = current != null;
  final ok = await showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: Text(switching ? '切换到这台服务器？' : '连接到这台服务器？'),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(switching
              ? '要把简记连到下面这台吗？切换后需要重新登录，旧服务器上的笔记不会被改动。'
              : '要把简记连到下面这台吗？确认后在登录页填好地址，输入账号密码就能用。'),
          const SizedBox(height: 12),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
            decoration: BoxDecoration(
              color: scheme.surfaceContainer,
              borderRadius: BorderRadius.circular(10),
            ),
            child: Text(server,
                style: TextStyle(fontFamily: 'monospace', fontSize: 12, color: scheme.onSurface)),
          ),
          if (switching) ...[
            const SizedBox(height: 6),
            Text('当前连的是 $current', style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant)),
          ],
          if (warning.isNotEmpty) ...[
            const SizedBox(height: 10),
            Text(warning, style: TextStyle(fontSize: 12, color: scheme.error)),
          ],
        ],
      ),
      actions: [
        TextButton(onPressed: () => Navigator.of(ctx).pop(false), child: const Text('取消')),
        FilledButton(onPressed: () => Navigator.of(ctx).pop(true), child: Text(switching ? '切换' : '连接')),
      ],
    ),
  );
  return ok == true;
}

/// 深链的接住处。挂在主页最外层（启动画面 / 登录页 / 主界面切换时它不重建），
/// 所以 App 在任何状态下收到连接请求都不会漏；接住后等登录状态定下来再处理。
class ConnectRequestBridge extends ConsumerStatefulWidget {
  const ConnectRequestBridge({super.key, required this.child});

  final Widget child;

  @override
  ConsumerState<ConnectRequestBridge> createState() => _ConnectRequestBridgeState();
}

class _ConnectRequestBridgeState extends ConsumerState<ConnectRequestBridge>
    with WidgetsBindingObserver {
  static const _channel = MethodChannel('jianji/connect');

  /// 已从原生取走、还没处理的请求（登录状态未定时先等）
  String? _pending;

  /// 确认框开着或正在切换：期间不叠第二个框
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    // App 已在前台时收到新链接，原生侧会主动喊一声——不只靠 resumed（那是窗口焦点变化的副产物）
    _channel.setMethodCallHandler((call) async {
      if (call.method == 'pendingConnect') _take();
    });
    // 冷启动时链接已经在原生侧等着
    WidgetsBinding.instance.addPostFrameCallback((_) => _take());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _channel.setMethodCallHandler(null);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _take();
  }

  @override
  Widget build(BuildContext context) {
    // 启动画面期间取到的请求：登录状态一定下来就处理
    ref.listen<AuthState>(authControllerProvider, (previous, next) => _resolvePending());
    return widget.child;
  }

  /// 向原生取走请求（取走即清：原生侧不留旧的）。
  Future<void> _take() async {
    if (!mounted) return;
    final String? raw;
    try {
      raw = await _channel.invokeMethod<String>('consumeConnect');
    } catch (_) {
      return; // 原生侧没有这个方法（热重载 / 旧引擎）：没有请求可接
    }
    if (!mounted || raw == null) return;
    _pending = raw;
    _resolvePending();
  }

  void _resolvePending() {
    if (!mounted || _pending == null || _busy) return;
    // 启动画面期间（登录状态未定）先等：现在就把「其实已登录」当成「还没登录」会走错分支
    final auth = ref.read(authControllerProvider);
    if (auth is! AuthAuthenticated && auth is! AuthUnauthenticated) return;
    final raw = _pending!;
    _pending = null;
    _busy = true;
    _resolve(raw).whenComplete(() {
      _busy = false;
      _resolvePending(); // 处理期间又来了一个：接着处理
    });
  }

  Future<void> _resolve(String raw) async {
    final auth = ref.read(authControllerProvider);
    final current = auth is AuthAuthenticated ? auth.serverUrl : null;
    final plan = resolveConnect(raw, current);
    final server = plan.server;
    if (server == null) return; // 不像服务器地址：什么都不做
    if (plan.decision == ConnectDecision.alreadyConnected) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('已连接这台服务器：$server')));
      return;
    }
    // 切换服务器 = 登出：有没推上去的改动要先说清会丢多少（与抽屉「退出登录？」是同一句话）
    String warning = '';
    if (current != null) {
      try {
        final (pending, conflicts) = await ref.read(syncEngineProvider).pendingAndConflictCounts();
        warning = unsyncedWarning(pending, conflicts, action: '切换');
      } catch (_) {
        // 读不到数量不挡确认框；登出流程里的推送与清库照常按原有方式处理
      }
    }
    if (!mounted) return;
    // 后面要等登出完成：先把句柄攥在手里——期间界面可能整个换掉
    final authNotifier = ref.read(authControllerProvider.notifier);
    final repo = ref.read(authRepositoryProvider);
    final ok = await confirmConnect(context, server: server, current: current, warning: warning);
    if (!ok || !mounted) return;
    // 先记下要填的地址再登出：登录页是在登出完成后才建出来的
    ref.read(connectPrefillProvider.notifier).set(server);
    if (current != null) {
      // 先把压在上面的页面收起再登出（否则登录页会被旧页面盖住）
      while (mounted && Navigator.of(context).canPop()) {
        Navigator.of(context).pop();
      }
      if (!mounted) return;
      await authNotifier.logout();
    }
    // 记为「上次用的服务器」：登录没成功、登录页重建时仍然填着它，而不是退回旧服务器
    await repo.setSelectedServer(server);
  }
}
