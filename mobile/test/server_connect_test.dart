// Round67「手机上用」深链 jianji://connect?server=<地址> 的守卫测试（AGENTS 12）。分三层：
//  1. 纯判断（不碰 Flutter）：地址解析 / 同一台服务器 / 三种情况归类 / 登出前的未同步告知文案；
//  2. 跨文件契约（文本锚点）：安卓清单认这个链接、原生两个入口走同一个收口函数、登出入口都带确认；
//  3. 界面流程（原生通道换成假的）：先确认才生效 / 取消不生效 / 已登录同一台只提示 / 切换先登出再填地址 /
//     启动画面期间先等登录状态。
// 运行：flutter test test/server_connect_test.dart
import 'dart:io';

import 'package:drift/native.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:jianji_mobile/core/api_client.dart';
import 'package:jianji_mobile/core/logout_warning.dart';
import 'package:jianji_mobile/data/app_database.dart';
import 'package:jianji_mobile/features/auth/auth_controller.dart';
import 'package:jianji_mobile/features/auth/login_screen.dart';
import 'package:jianji_mobile/features/auth/providers.dart';
import 'package:jianji_mobile/features/auth/server_connect.dart';
import 'package:jianji_mobile/sync/sync_engine.dart';

const _user = JianjiUser(id: 'u1', name: '周可', role: 'user');

void _pure() {
  group('parseConnectServer', () {
    test('网页端发出来的地址（带协议、可带端口、可带结尾斜杠）原样认', () {
      expect(parseConnectServer('http://192.168.1.30:8008'), 'http://192.168.1.30:8008');
      expect(parseConnectServer('https://notes.example.com:8443'), 'https://notes.example.com:8443');
      expect(parseConnectServer('http://192.168.1.30:8008/'), 'http://192.168.1.30:8008');
      expect(parseConnectServer('  http://[::1]:8008  '), 'http://[::1]:8008');
      expect(parseConnectServer('HTTP://Notes.Example.com'), 'http://notes.example.com');
    });

    test('不像服务器地址的不猜、不替用户补', () {
      for (final bad in [
        null, '', '   ', 'notes.example.com', '192.168.1.30:8008', 'ftp://x', 'javascript:alert(1)',
        'jianji://connect?server=http://x', 'http://user:pw@notes.example.com', 'http://notes.example.com/api',
        'http://notes.example.com?x=1', 'http://notes.example.com#f', 'http://', 'http://notes.example.com:99999',
        'http://notes.example.com:0',
      ]) {
        expect(parseConnectServer(bad), isNull, reason: '$bad');
      }
    });
  });

  group('sameServer / resolveConnect', () {
    test('同一台：大小写、结尾斜杠、缺省端口、手输的全角标点都不算差异', () {
      expect(sameServer('http://192.168.1.30:8008', 'http://192.168.1.30:8008/'), isTrue);
      expect(sameServer('HTTP://Notes.Example.com', 'http://notes.example.com'), isTrue);
      expect(sameServer('https://notes.example.com', 'https://notes.example.com:443'), isTrue);
      expect(sameServer('http：//192。168。1。30：8008', 'http://192.168.1.30:8008'), isTrue,
          reason: '登录时手输的地址可能是全角标点');
    });

    test('不是同一台：协议、主机、端口、路径任一不同', () {
      for (final (a, b) in [
        ('http://a.com', 'https://a.com'), ('http://a.com:8008', 'http://a.com:8009'), ('http://a.com', 'http://b.com'),
        ('http://a.com', 'http://a.com/jianji'), ('http://127.0.0.1:8008', 'http://localhost:8008'),
      ]) {
        expect(sameServer(a, b), isFalse, reason: '$a vs $b');
      }
    });

    test('三种情况 + 不像地址', () {
      final fresh = resolveConnect('http://192.168.1.30:8008', null);
      expect(fresh.decision, ConnectDecision.freshLogin);
      expect(fresh.server, 'http://192.168.1.30:8008');
      expect(resolveConnect('http://192.168.1.30:8008', '   ').decision, ConnectDecision.freshLogin);
      expect(resolveConnect('http://192.168.1.30:8008/', 'http://192.168.1.30:8008').decision,
          ConnectDecision.alreadyConnected);
      expect(resolveConnect('http://192.168.1.30:8008', 'http://192.168.0.5:8008').decision,
          ConnectDecision.switchServer);
      final bad = resolveConnect('javascript:alert(1)', 'http://192.168.0.5:8008');
      expect(bad.decision, ConnectDecision.invalid);
      expect(bad.server, isNull);
    });
  });

  group('unsyncedWarning', () {
    test('有未同步改动或冲突副本才出声；数量与动作如实', () {
      expect(unsyncedWarning(0, 0, action: '退出'), '');
      expect(unsyncedWarning(3, 0, action: '退出'), '有 3 项未同步改动、0 份冲突副本：退出前会先尝试上传，仍失败的将丢失。');
      expect(unsyncedWarning(0, 2, action: '切换'), '有 0 项未同步改动、2 份冲突副本：切换前会先尝试上传，仍失败的将丢失。');
    });
  });
}

void _contracts() {
  test('安卓清单认这个链接，且浏览器能直接拉起', () {
    final manifest = File('android/app/src/main/AndroidManifest.xml').readAsStringSync();
    final filters = RegExp(r'<intent-filter>([\s\S]*?)</intent-filter>')
        .allMatches(manifest)
        .map((m) => m.group(0)!)
        .where((b) => b.contains('android:host="connect"'))
        .toList();
    expect(filters, hasLength(1));
    for (final needle in ['android.intent.action.VIEW', 'android.intent.category.BROWSABLE', 'android:scheme="jianji"']) {
      expect(filters.single, contains(needle));
    }
  });

  test('原生：冷启动与已在前台两个入口都走同一个收口函数，新增深链不会只认一半', () {
    final kt = File('android/app/src/main/kotlin/com/jianji/jianji_mobile/MainActivity.kt').readAsStringSync();
    String block(String from, String to) => kt.substring(kt.indexOf(from), kt.indexOf(to));
    final onCreate = block('override fun onCreate(', 'override fun onNewIntent(');
    final onNewIntent = block('override fun onNewIntent(', 'private fun takeIntents(');
    for (final entry in [onCreate, onNewIntent]) {
      expect(entry, contains('takeIntents(intent)'), reason: '入口必须经过收口函数');
    }
    // 深链解析只能在收口函数里被调用：新写一个入口绕开它，这里会红
    final body = RegExp(r'private fun takeIntents\(intent: Intent\?\) \{([\s\S]*?)\n\s*\}').firstMatch(kt)!;
    final inner = body.group(1)!;
    final start = body.start + body.group(0)!.indexOf(inner), end = start + inner.length;
    final calls = RegExp(r'^\s*consume\w+DeepLink\(', multiLine: true).allMatches(kt).map((m) => m.start).toList();
    expect(calls.length, 3, reason: '速记 / 笔记 / 连接三条深链');
    for (final pos in calls) {
      expect(pos >= start && pos < end, isTrue, reason: '第 $pos 个字符处有深链解析绕开了 takeIntents');
    }
    final dart = File('lib/features/auth/server_connect.dart').readAsStringSync();
    expect(kt, contains('MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "jianji/connect")'));
    expect(dart, contains("MethodChannel('jianji/connect')"));
    expect(kt, contains('"consumeConnect"'));
    expect(kt, contains('invokeMethod("pendingConnect"'));
    expect(dart, contains("invokeMethod<String>('consumeConnect')"));
    expect(dart, contains("call.method == 'pendingConnect'"));
  });

  test('会登出的地方都带确认与未同步告知：句子只在一处定义', () {
    final source = 'lib/core/logout_warning.dart';
    final callers = <String>[];
    for (final f in Directory('lib').listSync(recursive: true).whereType<File>()) {
      if (!f.path.endsWith('.dart')) continue;
      final path = f.path.replaceAll('\\', '/');
      final src = f.readAsStringSync();
      if (src.contains('.logout()')) callers.add(path);
      if (path.endsWith('features/notes/drawer.dart') || path.endsWith('features/auth/server_connect.dart')) {
        expect(src, contains('unsyncedWarning('), reason: '$path 要从 $source 取告知文案');
        expect(src, isNot(contains('份冲突副本')), reason: '$path 自己拼了告知文案');
      }
    }
    expect(callers.toSet(), {
      'lib/features/auth/auth_controller.dart', // 定义处（内部登出服务器会话）
      'lib/features/notes/drawer.dart', // 「退出登录？」
      'lib/features/auth/server_connect.dart', // 「切换到这台服务器？」
    }, reason: '新写一个登出入口必须先确认：未推送的改动会丢');
  });

  test('接住处包在主页最外层，登录页挂的是拆出来的服务器地址条', () {
    final main = File('lib/main.dart').readAsStringSync();
    expect(main, contains('home: ConnectRequestBridge('));
    final login = File('lib/features/auth/login_screen.dart').readAsStringSync();
    expect(login, contains('ref.listen<String?>(connectPrefillProvider'));
    expect(login, contains('服务器地址已自动填好'));
    expect(login.split('\n').length, lessThan(300));
    for (final f in ['lib/features/auth/server_connect.dart', 'lib/features/auth/server_dialog.dart']) {
      expect(File(f).readAsStringSync().split('\n').length, lessThan(300), reason: '$f 超过 300 行');
    }
  });
}

// ---------- 界面流程：原生通道换成假的 ----------

const _channel = MethodChannel('jianji/connect');
const _codec = StandardMethodCodec();

/// 登录状态由测试说了算；登出只记一笔。
class _FakeAuth extends AuthController {
  _FakeAuth(this._state);

  final AuthState _state;
  int logouts = 0;

  @override
  AuthState build() => _state;

  void set(AuthState s) => state = s;

  @override
  Future<void> logout() async {
    logouts++;
    state = const AuthUnauthenticated();
  }
}

/// 未同步数量由测试说了算。
class _FakeEngine extends SyncEngine {
  _FakeEngine(super.api, super.db);

  int pending = 0;
  int conflicts = 0;

  @override
  Future<(int pending, int conflicts)> pendingAndConflictCounts() async => (pending, conflicts);
}

/// 与 main.dart 同样的结构：登录状态换页面，接住处包在最外层。
class _App extends ConsumerWidget {
  const _App();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(authControllerProvider);
    return MaterialApp(
      home: ConnectRequestBridge(
        child: switch (state) {
          AuthUnknown() || AuthRestoring() => const Scaffold(body: Center(child: Text('启动画面'))),
          AuthAuthenticated() => Builder(
              builder: (ctx) => Scaffold(
                body: Column(children: [
                  const Text('主界面'),
                  TextButton(
                    onPressed: () => Navigator.of(ctx)
                        .push(MaterialPageRoute<void>(builder: (_) => const Scaffold(body: Text('笔记页')))),
                    child: const Text('打开笔记页'),
                  ),
                ]),
              ),
            ),
          _ => const LoginScreen(),
        },
      ),
    );
  }
}

void _flow() {
  late _FakeAuth auth;
  late AppDatabase db;
  late _FakeEngine engine;
  final requests = <String?>[]; // 原生侧暂存的请求，按先后被取走

  setUp(() {
    SharedPreferences.setMockInitialValues({});
    auth = _FakeAuth(const AuthUnauthenticated());
    db = AppDatabase(NativeDatabase.memory());
    engine = _FakeEngine(JianjiApi(), db);
    requests.clear();
  });

  tearDown(() async {
    engine.dispose();
    await db.close();
  });

  Future<void> pumpApp(WidgetTester tester, {AuthState? as}) async {
    if (as != null) auth = _FakeAuth(as);
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(_channel, (call) async {
      if (call.method != 'consumeConnect') return null;
      return requests.isEmpty ? null : requests.removeAt(0);
    });
    addTearDown(() => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(_channel, null));
    await tester.pumpWidget(ProviderScope(
      overrides: [
        authControllerProvider.overrideWith(() => auth),
        syncEngineProvider.overrideWithValue(engine),
      ],
      child: const _App(),
    ));
    await tester.pump();
    await tester.pump();
  }

  /// 模拟原生侧喊一声「有新的连接请求」（App 已在前台时收到链接）
  Future<void> nativeNotify(WidgetTester tester) async {
    tester.binding.channelBuffers.push(
        _channel.name, _codec.encodeMethodCall(const MethodCall('pendingConnect')), (ByteData? _) {});
    await tester.pump();
    await tester.pump();
  }

  Future<void> drainSnackBar(WidgetTester tester) async {
    await tester.pump(const Duration(seconds: 5));
    await tester.pumpAndSettle();
  }

  testWidgets('还没登录：先问一句，确认后才填进登录页；取消什么都不改', (tester) async {
    await pumpApp(tester);
    requests.add('http://192.168.1.30:8008');
    await nativeNotify(tester);
    expect(find.text('连接到这台服务器？'), findsOneWidget);
    expect(find.text('http://192.168.1.30:8008'), findsOneWidget, reason: '确认框里要看到将连到哪台');
    expect(find.text('服务器地址已自动填好'), findsNothing);
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();
    expect(find.text('服务器地址已自动填好'), findsNothing);
    expect(find.text('未设置服务器地址'), findsOneWidget);
    expect((await SharedPreferences.getInstance()).getString('jianji.server'), isNull);

    requests.add('http://192.168.1.30:8008');
    await nativeNotify(tester);
    await tester.tap(find.widgetWithText(FilledButton, '连接'));
    await tester.pumpAndSettle();
    expect(find.text('服务器地址已自动填好'), findsOneWidget);
    expect(find.text('http://192.168.1.30:8008'), findsOneWidget);
    expect((await SharedPreferences.getInstance()).getString('jianji.server'), 'http://192.168.1.30:8008',
        reason: '登录没成功、登录页重建时仍要填着它');
    expect(auth.logouts, 0);
  });

  testWidgets('已登录的就是这台：不问、不登出，提示一句', (tester) async {
    await pumpApp(tester, as: const AuthAuthenticated(_user, 'http://192.168.1.30:8008/'));
    requests.add('http://192.168.1.30:8008');
    await nativeNotify(tester);
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('已连接这台服务器：http://192.168.1.30:8008'), findsOneWidget);
    expect(find.byType(AlertDialog), findsNothing);
    expect(auth.logouts, 0);
    await drainSnackBar(tester);
  });

  testWidgets('已登录另一台：问一句；取消不动，确认后收起上面的页面、登出、把地址填进登录页', (tester) async {
    await pumpApp(tester, as: const AuthAuthenticated(_user, 'http://192.168.0.5:8008'));
    await tester.tap(find.text('打开笔记页'));
    await tester.pumpAndSettle();
    requests.add('http://192.168.1.30:8008');
    await nativeNotify(tester);
    expect(find.text('切换到这台服务器？'), findsOneWidget);
    expect(find.textContaining('当前连的是 http://192.168.0.5:8008'), findsOneWidget);
    expect(find.textContaining('份冲突副本'), findsNothing, reason: '没有未同步改动就不提');
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();
    expect(auth.logouts, 0);
    expect(find.text('笔记页'), findsOneWidget, reason: '取消后停在原来的页面');

    requests.add('http://192.168.1.30:8008');
    await nativeNotify(tester);
    await tester.tap(find.widgetWithText(FilledButton, '切换'));
    await tester.pumpAndSettle();
    expect(auth.logouts, 1);
    expect(find.text('笔记页'), findsNothing, reason: '登录页不能被旧页面盖住');
    expect(find.text('服务器地址已自动填好'), findsOneWidget);
    expect(find.text('http://192.168.1.30:8008'), findsOneWidget);
    expect((await SharedPreferences.getInstance()).getString('jianji.server'), 'http://192.168.1.30:8008');
  });

  testWidgets('切换时有没推上去的改动：确认框里如实说会丢多少', (tester) async {
    engine.pending = 3;
    engine.conflicts = 1;
    await pumpApp(tester, as: const AuthAuthenticated(_user, 'http://192.168.0.5:8008'));
    requests.add('http://192.168.1.30:8008');
    await nativeNotify(tester);
    expect(find.text('有 3 项未同步改动、1 份冲突副本：切换前会先尝试上传，仍失败的将丢失。'), findsOneWidget);
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();
  });

  testWidgets('不像服务器地址的请求：什么都不发生', (tester) async {
    await pumpApp(tester);
    for (final bad in ['javascript:alert(1)', 'ftp://192.168.1.30:8008', 'http://user:pw@192.168.1.30:8008', '', '192.168.1.30:8008']) {
      requests.add(bad);
      await nativeNotify(tester);
    }
    expect(find.byType(AlertDialog), findsNothing);
    expect(find.text('服务器地址已自动填好'), findsNothing);
    expect(find.text('未设置服务器地址'), findsOneWidget);
  });

  testWidgets('冷启动时链接已经在原生侧等着：不等通知，自己取', (tester) async {
    requests.add('http://192.168.1.30:8008');
    await pumpApp(tester);
    expect(find.text('连接到这台服务器？'), findsOneWidget);
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();
  });

  testWidgets('App 回到前台时也会取', (tester) async {
    await pumpApp(tester);
    requests.add('http://192.168.1.30:8008');
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pump();
    await tester.pump();
    expect(find.text('连接到这台服务器？'), findsOneWidget);
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();
  });

  testWidgets('启动画面期间收到的请求：等登录状态定下来再处理，不会把「其实已登录」当成没登录', (tester) async {
    requests.add('http://192.168.1.30:8008');
    await pumpApp(tester, as: const AuthUnknown());
    expect(find.byType(AlertDialog), findsNothing, reason: '状态没定之前不动');
    auth.set(const AuthAuthenticated(_user, 'http://192.168.1.30:8008'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('已连接这台服务器：http://192.168.1.30:8008'), findsOneWidget);
    expect(find.byType(AlertDialog), findsNothing);
    await drainSnackBar(tester);
  });

  testWidgets('确认框开着时又来一个：不叠第二个框，关掉后接着处理', (tester) async {
    await pumpApp(tester);
    requests.addAll(['http://192.168.1.30:8008', 'http://192.168.1.31:8008']);
    await nativeNotify(tester);
    await nativeNotify(tester);
    expect(find.byType(AlertDialog), findsOneWidget);
    expect(find.text('http://192.168.1.30:8008'), findsOneWidget);
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();
    expect(find.text('连接到这台服务器？'), findsOneWidget);
    expect(find.text('http://192.168.1.31:8008'), findsOneWidget);
    await tester.tap(find.text('取消'));
    await tester.pumpAndSettle();
  });
}

void main() {
  _pure();
  _contracts();
  _flow();
}
