// 登录失败的反馈守卫（2026-12-24 模拟器实测抓到的老缺陷）：登录进行中登录页必须留在原地。
// 此前 main.dart 一看到「忙碌」状态就换成启动画面，登录页被销毁再重建——服务器返回的原因没人显示、
// 刚填的账号密码也被清空（输错密码只会闪一下回到空白表单）。
// 现在把「启动恢复会话进行中」单独分成一个状态：它才显示启动画面（已登录用户冷启动不会闪一下登录页）。
// 服务器回应用闸门控制时序：真机上要等网络往返、中间隔很多帧；假仓库若同步抛错，「忙碌」一帧内
// 就翻回去，顶掉登录页的缺陷根本露不出来（首版守卫就这样漏过了一次反向验证）。
// 运行：flutter test test/login_flow_test.dart
import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:jianji_mobile/core/api_client.dart';
import 'package:jianji_mobile/features/auth/auth_controller.dart';
import 'package:jianji_mobile/features/auth/auth_repository.dart';
import 'package:jianji_mobile/features/auth/login_screen.dart';
import 'package:jianji_mobile/main.dart';

/// 登录一律回「用户名或密码错误」；核对身份一律回 401。闸门不放开，服务器就一直不回。
class _FakeApi extends JianjiApi {
  int logins = 0;
  int mes = 0;
  Completer<void>? loginGate;
  Completer<void>? meGate;

  @override
  void setBaseUrl(String url) {}

  @override
  Future<({String token, JianjiUser user})> login(String name, String password) async {
    logins++;
    await loginGate?.future;
    throw ApiFailure('用户名或密码错误');
  }

  @override
  Future<JianjiUser> me() async {
    mes++;
    await meGate?.future;
    throw ApiFailure('未登录', statusCode: 401);
  }
}

class _FakeRepo extends AuthRepository {
  _FakeRepo({this.token, this.loginGate, this.meGate}) {
    failing
      ..loginGate = loginGate
      ..meGate = meGate;
  }

  final String? token;
  final Completer<void>? loginGate;
  final Completer<void>? meGate;
  final failing = _FakeApi();
  int clears = 0;

  @override
  JianjiApi get api => failing;

  @override
  Future<String?> readToken() async => token;

  @override
  Future<String?> selectedServer() async => 'http://192.168.1.30:8008';

  @override
  Future<void> clearSession() async {
    clears++;
  }
}

/// 登录状态由测试说了算（只用于直接钉两种状态各自的画面）
class _StateAuth extends AuthController {
  _StateAuth(this._state);

  final AuthState _state;

  @override
  AuthState build() => _state;

  void set(AuthState s) => state = s;
}

Future<void> _pumpFrames(WidgetTester tester, int frames) async {
  for (var i = 0; i < frames; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

void main() {
  setUp(() => SharedPreferences.setMockInitialValues({}));

  testWidgets('登录进行中登录页留在原地；失败后原因显示出来，刚填的账号还在', (tester) async {
    final gate = Completer<void>();
    final repo = _FakeRepo(loginGate: gate);
    await tester.pumpWidget(ProviderScope(
      overrides: [authRepositoryProvider.overrideWith((_) => repo)],
      child: const JianjiApp(),
    ));
    await _pumpFrames(tester, 4); // 启动 → 恢复会话（没有令牌）→ 登录页
    expect(find.text('登 录'), findsOneWidget);
    await tester.enterText(find.byType(TextFormField).at(0), '周可');
    await tester.enterText(find.byType(TextFormField).at(1), 'wrong-pass');
    await tester.tap(find.widgetWithText(FilledButton, '登 录'));

    await _pumpFrames(tester, 3); // 服务器还没回
    expect(repo.failing.logins, 1);
    expect(find.byType(LoginScreen), findsOneWidget, reason: '服务器还没回：登录页不能被启动画面顶掉');
    expect(find.text('登 录'), findsNothing, reason: '按钮在转圈');
    expect(find.text('没有账号？创建新用户'), findsOneWidget);

    gate.complete(); // 服务器回了：密码不对
    await _pumpFrames(tester, 5);
    expect(find.text('用户名或密码错误'), findsOneWidget, reason: '失败原因必须显示');
    expect(tester.widget<EditableText>(find.byType(EditableText).at(0)).controller.text, '周可', reason: '刚填的用户名不该被清掉');
    expect(find.text('登 录'), findsOneWidget, reason: '按钮从转圈恢复成可点');
  });

  testWidgets('恢复会话进行中显示启动画面；登录进行中登录页留在原地', (tester) async {
    final auth = _StateAuth(const AuthRestoring());
    await tester.pumpWidget(ProviderScope(
      overrides: [authControllerProvider.overrideWith(() => auth)],
      child: const JianjiApp(),
    ));
    await tester.pump();
    expect(find.byType(LoginScreen), findsNothing, reason: '恢复会话期间不闪登录页');

    auth.set(const AuthUnauthenticated());
    await _pumpFrames(tester, 4);
    expect(find.byType(LoginScreen), findsOneWidget);

    auth.set(const AuthBusy()); // 用户点了登录、服务器还没回
    await tester.pump();
    expect(find.byType(LoginScreen), findsOneWidget, reason: '登录进行中登录页不能被启动画面顶掉');
    expect(find.text('没有账号？创建新用户'), findsOneWidget);
  });

  testWidgets('已登录的老用户冷启动：核对身份期间显示启动画面，不闪登录页（真实恢复流程）', (tester) async {
    final gate = Completer<void>();
    final repo = _FakeRepo(token: 'stored-token', meGate: gate);
    await tester.pumpWidget(ProviderScope(
      overrides: [authRepositoryProvider.overrideWith((_) => repo)],
      child: const JianjiApp(),
    ));
    await _pumpFrames(tester, 4);
    expect(repo.failing.mes, 1, reason: '确实在用本地令牌核对身份');
    expect(find.byType(LoginScreen), findsNothing, reason: '核对身份期间不闪登录页');
    expect(find.byType(CircularProgressIndicator), findsOneWidget, reason: '此时只有启动画面的转圈');

    gate.complete(); // 服务器回了 401：凭据失效
    await _pumpFrames(tester, 4);
    expect(repo.clears, 1, reason: '凭据失效要清本机令牌');
    expect(find.byType(LoginScreen), findsOneWidget);
  });
}
