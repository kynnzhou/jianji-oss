import 'dart:async';

import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'core/theme.dart';
import 'features/ai/ai_chat_screen.dart';
import 'features/auth/auth_controller.dart';
import 'features/auth/login_screen.dart';
import 'features/auth/providers.dart';
import 'features/auth/server_connect.dart';
import 'features/notes/notes_list_screen.dart';
import 'features/settings/settings_screen.dart';
import 'features/capture/intent_bridge.dart';
import 'sync/poll_scheduler.dart';
import 'features/lock/lock.dart';

void main() {
  runApp(const ProviderScope(child: JianjiApp()));
}


class JianjiApp extends ConsumerWidget {
  const JianjiApp({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(authControllerProvider);
    return MaterialApp(
      title: '简记',
      debugShowCheckedModeBanner: false,
      theme: jianjiLightTheme(),
      darkTheme: jianjiDarkTheme(),
      themeMode: ref.watch(themeModeProvider),
      // LockGate 放 builder 层：遮罩必须盖住 Navigator 推上去的所有路由
      //（否则锁定态下分享意图推起的捕获页会浮在锁屏之上，绕过生物锁）。
      // 外层的 MaterialUiCompatibilityBridge 是 Flutter 3.50.1 迁移的第三步（官方迁移指南）：
      // 第三方包（markdown_widget / share_plus 等）仍在用 package:flutter/material.dart，
      // 由它把主题与本地化桥接给这些旧组件——去掉后深色模式下旧组件会退回默认浅色主题。
      builder: (context, child) => MaterialUiCompatibilityBridge( // ignore: deprecated_member_use
        child: LockGate(child: child ?? const SizedBox.shrink()),
      ),
      home: ConnectRequestBridge(
        // Round67：「手机上用」深链的接住处包在最外层——启动画面 / 登录页 / 主界面切换时它不重建，
        // App 在任何状态下收到「连到这台服务器」都不会漏
        // 启动画面只在「启动恢复会话」期间出现。登录 / 注册进行中（AuthBusy）登录页要留在原地：
        // 换成启动画面会把它销毁，登录失败时原因没人显示（2026-12-24 模拟器实测抓到）
        child: switch (state) {
          AuthUnknown() || AuthRestoring() => const _Splash(),
          _ => AuthGate(state: state),
        },
      ),
    );
  }
}

class AuthGate extends StatelessWidget {
  const AuthGate({super.key, required this.state});

  final AuthState state;

  @override
  Widget build(BuildContext context) => state is AuthAuthenticated
      ? const IntentBridge(child: HomeShell())
      : const LoginScreen();
}


/// 导航壳（Round36 C 第一批 + 复核修正）：宽屏（≥600）左侧 NavigationRail——
/// 补齐此前挂账的平板 AI/设置入口；手机底部双 Tab 笔记 | AI，设置回归抽屉
///（1.0.32 实机反馈：设置低频不占底部黄金位）。
/// IndexedStack 保两端状态（切 Tab 不丢滚动位/会话）。
class HomeShell extends ConsumerStatefulWidget {
  const HomeShell({super.key});

  @override
  ConsumerState<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends ConsumerState<HomeShell> {
  StreamSubscription<List<ConnectivityResult>>? _connSub;
  late final PollScheduler _poll;
  bool _hadNetwork = true;

  @override
  void initState() {
    super.initState();
    // Round33 A3：断网→有网瞬间自动闭环——推脏行 + 拉对账 + 复验离线恢复的会话
    _connSub = Connectivity().onConnectivityChanged.listen((results) {
      final hasNet = results.any((r) => r != ConnectivityResult.none);
      final wasOffline = !_hadNetwork;
      _hadNetwork = hasNet;
      if (hasNet && wasOffline) {
        final engine = ref.read(syncEngineProvider);
        engine.push();
        engine.pullAndReconcile();
        ref.read(authControllerProvider.notifier).reverify();
      }
    });
    // Round42：前台轮询——安卓无 SSE，远端变更此前只能手动刷新感知
    _poll = PollScheduler(ref)..start();
  }

  @override
  void dispose() {
    _poll.dispose();
    _connSub?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final wide = MediaQuery.sizeOf(context).width >= 600;
    final tab = ref.watch(homeTabProvider);
    final destinations = const [
      NavigationDestination(
        icon: Icon(Icons.description_outlined),
        selectedIcon: Icon(Icons.description),
        label: '笔记',
      ),
      NavigationDestination(
        icon: Icon(Icons.chat_bubble_outline),
        selectedIcon: Icon(Icons.chat_bubble),
        label: 'AI',
      ),
      NavigationDestination(
        icon: Icon(Icons.settings_outlined),
        selectedIcon: Icon(Icons.settings),
        label: '设置',
      ),
    ];
    if (wide) {
      return Scaffold(
        body: Row(
          children: [
            SafeArea(
              child: NavigationRail(
                selectedIndex: tab,
                onDestinationSelected: (i) => ref.read(homeTabProvider.notifier).select(i),
                labelType: NavigationRailLabelType.all,
                leading: Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: IconButton(
                    tooltip: '新建笔记',
                    icon: const Icon(Icons.add_circle, size: 30, color: JianjiTokens.accent),
                    onPressed: () => ref.read(selectedNoteProvider.notifier).create(),
                  ),
                ),
                destinations: const [
                  NavigationRailDestination(icon: Icon(Icons.description_outlined), selectedIcon: Icon(Icons.description), label: Text('笔记')),
                  NavigationRailDestination(icon: Icon(Icons.chat_bubble_outline), selectedIcon: Icon(Icons.chat_bubble), label: Text('AI')),
                  NavigationRailDestination(icon: Icon(Icons.settings_outlined), selectedIcon: Icon(Icons.settings), label: Text('设置')),
                ],
              ),
            ),
            const VerticalDivider(width: 1),
            Expanded(
              child: IndexedStack(
                index: tab,
                children: const [NotesListScreen(), AiChatScreen(), SettingsScreen()],
              ),
            ),
          ],
        ),
      );
    }
    // 手机：底部双 Tab（笔记 | AI）——设置回归抽屉（1.0.32 实机反馈：设置低频，
    // 不占底部黄金位）；平板 rail 的设置入口保留。
    return Scaffold(
      body: IndexedStack(
        index: tab.clamp(0, 1),
        children: const [NotesListScreen(), AiChatScreen()],
      ),
      bottomNavigationBar: NavigationBar(
        height: 62,
        selectedIndex: tab.clamp(0, 1),
        onDestinationSelected: (i) => ref.read(homeTabProvider.notifier).select(i),
        destinations: destinations.sublist(0, 2),
      ),
    );
  }
}

class _Splash extends StatelessWidget {
  const _Splash();

  @override
  Widget build(BuildContext context) => const Scaffold(
        body: Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(Icons.description_outlined, size: 56, color: JianjiTokens.accent),
              SizedBox(height: 16),
              SizedBox(width: 28, height: 28, child: CircularProgressIndicator(strokeWidth: 2.5)),
            ],
          ),
        ),
      );
}
