// Round68 安卓注册流程的守卫（AGENTS 12）：服务器设成「仅邀请 / 需管理员审核 / 自由注册」时注册页各长什么样、
// 提交之后怎么走、取不到注册方式或验证码时怎么兜底。分三层：
//  1. 界面流程（服务器换成假的）：三种方式的表单 / 答错换图 / 申请已提交 / 登录时的审核说明 / 老版本后端兜底 /
//     连点只发一次 / 换服务器后旧图作废；
//  2. 接口契约（真实 JianjiApi + 假网络层）：请求体带什么、错误码怎么从响应头带出；
//  3. 源码契约：注册规则只在 core/registration_policy.dart 判一次，登录相关文件不超过 300 行。
// 运行：flutter test test/register_flow_test.dart
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:drift/native.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:jianji_mobile/core/api_client.dart';
import 'package:jianji_mobile/core/registration_policy.dart';
import 'package:jianji_mobile/core/theme.dart';
import 'package:jianji_mobile/data/app_database.dart';
import 'package:jianji_mobile/features/auth/auth_controller.dart';
import 'package:jianji_mobile/features/auth/auth_repository.dart';
import 'package:jianji_mobile/features/auth/auth_shell.dart';
import 'package:jianji_mobile/features/auth/captcha_field.dart';
import 'package:jianji_mobile/features/auth/login_screen.dart';
import 'package:jianji_mobile/features/auth/providers.dart';
import 'package:jianji_mobile/features/auth/register_extras.dart';
import 'package:jianji_mobile/features/auth/server_connect.dart';
import 'package:jianji_mobile/sync/sync_engine.dart';

const _invite = RegistrationPolicy(mode: 'invite', hasUsers: true, captcha: false);
const _inviteFresh = RegistrationPolicy(mode: 'invite', hasUsers: false, captcha: false);
const _approve = RegistrationPolicy(mode: 'approve', hasUsers: true, captcha: true);
const _open = RegistrationPolicy(mode: 'open', hasUsers: true, captcha: true);

const _inviteNote = '这台服务器只接受邀请注册：请找管理员要邀请链接，打开链接后再设置用户名和密码。';
const _approveNote = '提交后需要管理员审核，通过后才能登录。';
const _pendingDetail = '账号正在等待管理员审核，通过后才能登录。';
const _rejectedDetail = '申请未通过审核：请用真实姓名重新申请';
const _failedFace = '验证码加载失败\n点此重试';

/// 一张 1×1 的合法 PNG：界面只关心「有没有图」，测试里不用真的把它画出来。
const _png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==';

/// 服务器由测试说了算。policy 为 null = 老版本后端（没有「注册方式」这个接口）。
class _FakeApi extends JianjiApi {
  RegistrationPolicy? policy;
  int policies = 0;
  Completer<void>? policyGate;

  bool captchaDown = false;
  int captchas = 0;
  Completer<void>? captchaGate;

  final registers = <Map<String, dynamic>>[];
  Completer<void>? registerGate;
  String registerCode = ''; // '' = 建号成功
  String registerDetail = '';

  int logins = 0;
  bool loginOk = true;
  String loginCode = '';
  String loginDetail = '';

  @override
  void setBaseUrl(String url) {}

  @override
  Future<JianjiUser> me() async => throw ApiFailure('未登录', statusCode: 401);

  @override
  Future<RegistrationPolicy> registrationPolicy() async {
    policies++;
    await policyGate?.future;
    final p = policy;
    if (p == null) throw ApiFailure('Not Found', statusCode: 404);
    return p;
  }

  @override
  Future<CaptchaChallenge> fetchCaptcha() async {
    captchas++;
    await captchaGate?.future;
    if (captchaDown) throw ApiFailure('服务器暂不可用', statusCode: 503);
    return CaptchaChallenge(id: 'cap-$captchas', pngBase64: _png);
  }

  @override
  Future<void> register({
    required String name,
    required String password,
    String inviteToken = '',
    String captchaId = '',
    String captchaAnswer = '',
    String note = '',
  }) async {
    registers.add({
      'name': name,
      'pass': password,
      'inviteToken': inviteToken,
      'captchaId': captchaId,
      'captchaAnswer': captchaAnswer,
      'note': note,
    });
    await registerGate?.future;
    if (registerCode.isNotEmpty) throw ApiFailure(registerDetail, statusCode: 403, code: registerCode);
  }

  @override
  Future<({String token, JianjiUser user})> login(String name, String password) async {
    logins++;
    if (!loginOk) throw ApiFailure(loginDetail, statusCode: 403, code: loginCode);
    return (token: 'tok-1', user: JianjiUser(id: 'u1', name: name, role: 'user'));
  }
}

class _FakeRepo extends AuthRepository {
  _FakeRepo(this._api);

  final _FakeApi _api;

  @override
  JianjiApi get api => _api;

  @override
  Future<String?> readToken() async => null;

  @override
  Future<String?> selectedServer() async => 'http://192.168.1.30:8008';

  @override
  Future<void> saveSession({required String token, required String serverUrl, JianjiUser? user}) async {}

  @override
  Future<void> clearSession() async {}
}

/// 镜像归属绑定不碰库：这里只验登录/注册流程。
class _FakeEngine extends SyncEngine {
  _FakeEngine(super.api, super.db);

  @override
  Future<void> bindAccount(String userId) async {}
}

class _Harness {
  _Harness(this.api, this.container);

  final _FakeApi api;
  final ProviderContainer container;

  AuthState get auth => container.read(authControllerProvider);
}

Future<void> _frames(WidgetTester tester, [int n = 4]) async {
  for (var i = 0; i < n; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

/// 按输入框的占位文字找输入框（TextFormField 不公开 decoration，读它里面那个 TextField 的）。
Finder _field(String hint) =>
    find.byWidgetPredicate((w) => w is TextField && (w.decoration?.hintText ?? '') == hint);

String _textOf(WidgetTester tester, String hint) => tester
    .widget<EditableText>(find.descendant(of: _field(hint), matching: find.byType(EditableText)))
    .controller
    .text;

Future<void> _fill(WidgetTester tester, String hint, String text) async {
  await tester.enterText(_field(hint), text);
  await tester.pump();
}

/// 先滚到看得见的位置再点：手机上表单比一屏长，按钮在下面。
Future<void> _tap(WidgetTester tester, Finder finder) async {
  await tester.ensureVisible(finder);
  await tester.pump();
  await tester.tap(finder);
  await _frames(tester);
}

Future<void> _submit(WidgetTester tester, String label) =>
    _tap(tester, find.widgetWithText(FilledButton, label));

Future<void> _toRegister(WidgetTester tester) => _tap(tester, find.text('没有账号？创建新用户'));

Future<void> _fillAccount(WidgetTester tester) async {
  await _fill(tester, '用户名', 'zhangsan');
  await _fill(tester, '密码（至少 8 位）', 'pass1234');
  await _fill(tester, '确认密码', 'pass1234');
}

AuthBanner _banner(WidgetTester tester) => tester.widget<AuthBanner>(find.byType(AuthBanner));

String? _captchaId(WidgetTester tester) =>
    tester.widget<CaptchaField>(find.byType(CaptchaField)).captcha.challenge?.id;

Finder _image() => find.byTooltip('看不清就点一下换一张');

Future<_Harness> _pump(WidgetTester tester, _FakeApi api,
    {Size logical = const Size(360, 800), double textScale = 1}) async {
  tester.view.physicalSize = logical * 3;
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  final db = AppDatabase(NativeDatabase.memory());
  final engine = _FakeEngine(api, db);
  addTearDown(() async {
    engine.dispose();
    await db.close();
  });
  await tester.pumpWidget(ProviderScope(
    overrides: [
      authRepositoryProvider.overrideWith((_) => _FakeRepo(api)),
      syncEngineProvider.overrideWithValue(engine),
    ],
    child: MaterialApp(
      theme: jianjiLightTheme(),
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(context).copyWith(textScaler: TextScaler.linear(textScale)),
        child: child!,
      ),
      home: const LoginScreen(),
    ),
  ));
  await _frames(tester, 5);
  return _Harness(api, ProviderScope.containerOf(tester.element(find.byType(LoginScreen))));
}

void main() {
  setUp(() => SharedPreferences.setMockInitialValues({}));

  group('三种注册方式下的注册页', () {
    testWidgets('仅邀请：和上一版一样，只在顶部多一句说明；提交带邀请码、不取验证码', (tester) async {
      final api = _FakeApi()..policy = _invite;
      final h = await _pump(tester, api);
      expect(find.text(_inviteNote), findsNothing, reason: '登录页不显示注册说明');
      await _toRegister(tester);
      expect(find.text(_inviteNote), findsOneWidget);
      expect(_banner(tester).tone, AuthBannerTone.warn);
      expect(_field('邀请码（可选）'), findsOneWidget);
      expect(_field('验证码'), findsNothing);
      expect(_field('申请说明'), findsNothing);
      expect(find.text('创建并进入'), findsOneWidget);
      expect(api.captchas, 0, reason: '仅邀请不取验证码');

      await _fillAccount(tester);
      await _fill(tester, '邀请码（可选）', 'abc123');
      await _submit(tester, '创建并进入');
      expect(api.registers.single,
          {'name': 'zhangsan', 'pass': 'pass1234', 'inviteToken': 'abc123', 'captchaId': '', 'captchaAnswer': '', 'note': ''});
      expect(api.logins, 1, reason: '建号成功后用同一口令自动登录');
      expect(h.auth, isA<AuthAuthenticated>());
    });

    testWidgets('新装、还没有账号的服务器：不显示「只接受邀请」', (tester) async {
      final api = _FakeApi()..policy = _inviteFresh;
      await _pump(tester, api);
      await _toRegister(tester);
      expect(find.text(_inviteNote), findsNothing);
      expect(find.byType(AuthBanner), findsNothing);
      expect(_field('邀请码（可选）'), findsOneWidget);
    });

    testWidgets('需审核：验证码 + 申请说明 +「提交申请」；验证码没填不发送', (tester) async {
      final api = _FakeApi()..policy = _approve;
      await _pump(tester, api);
      await _toRegister(tester);
      expect(find.text(_approveNote), findsOneWidget);
      expect(_banner(tester).tone, AuthBannerTone.info);
      expect(find.byType(Image), findsOneWidget, reason: '验证码图取到了');
      expect(api.captchas, 1);
      expect(_field('验证码'), findsOneWidget);
      expect(_field('申请说明'), findsOneWidget);
      expect(_field('邀请码（可选）'), findsNothing, reason: '这一档填邀请码没有用');
      expect(find.text('提交申请'), findsOneWidget);

      await _fillAccount(tester);
      await _fill(tester, '申请说明', '我是张三，产品部的');
      await _submit(tester, '提交申请');
      expect(find.text('请输入验证码'), findsOneWidget);
      expect(api.registers, isEmpty, reason: '没填验证码不发请求');
    });

    testWidgets('自由注册：验证码、没有申请说明和说明条；提交带验证码后直接进入', (tester) async {
      final api = _FakeApi()..policy = _open;
      final h = await _pump(tester, api);
      await _toRegister(tester);
      expect(find.byType(AuthBanner), findsNothing);
      expect(_field('申请说明'), findsNothing);
      expect(_field('邀请码（可选）'), findsNothing);
      expect(_field('验证码'), findsOneWidget);
      expect(find.byType(Image), findsOneWidget);
      expect(find.text('创建并进入'), findsOneWidget);

      await _fillAccount(tester);
      await _fill(tester, '验证码', 'K7KM');
      await _submit(tester, '创建并进入');
      expect(api.registers.single, {
        'name': 'zhangsan',
        'pass': 'pass1234',
        'inviteToken': '',
        'captchaId': 'cap-1',
        'captchaAnswer': 'K7KM',
        'note': '',
      });
      expect(h.auth, isA<AuthAuthenticated>());
    });
  });

  group('提交之后', () {
    testWidgets('验证码答错：显示原因、换一张图、其余已填的不丢；再提交进入「申请已提交」，回去登录时用户名已填好', (tester) async {
      final api = _FakeApi()
        ..policy = _approve
        ..registerCode = 'captcha_invalid'
        ..registerDetail = '验证码不对，请重新输入';
      final h = await _pump(tester, api);
      await _toRegister(tester);
      await _fillAccount(tester);
      await _fill(tester, '验证码', 'k7km');
      await _fill(tester, '申请说明', '我是张三，产品部的');
      await _submit(tester, '提交申请');
      expect(find.text('验证码不对，请重新输入'), findsOneWidget);
      expect(api.captchas, 2, reason: '答错后换了一张');
      expect(_textOf(tester, '验证码'), isEmpty, reason: '旧答案清掉');
      expect(_textOf(tester, '用户名'), 'zhangsan', reason: '其余已填的不丢');
      expect(_textOf(tester, '密码（至少 8 位）'), 'pass1234');
      expect(_textOf(tester, '申请说明'), '我是张三，产品部的');

      api
        ..registerCode = 'registration_pending'
        ..registerDetail = _pendingDetail;
      await _fill(tester, '验证码', 'k7km');
      await _submit(tester, '提交申请');
      expect(find.text('申请已提交'), findsOneWidget);
      expect(
          find.text('管理员审核通过后，用刚才设置的账号和密码就能登录。\n审核期间尝试登录，会看到「正在等待管理员审核」。'),
          findsOneWidget);
      expect(api.registers.last['captchaId'], 'cap-2', reason: '带的是新图的编号');
      expect(api.registers.last['captchaAnswer'], 'k7km');
      expect(api.registers.last['note'], '我是张三，产品部的');
      expect(api.logins, 0, reason: '没建号，不去登录');
      expect(h.auth, isA<AuthUnauthenticated>());
      expect(api.captchas, 2, reason: '提交成功不用再换图');

      await _tap(tester, find.text('返回登录'));
      expect(find.text('登 录'), findsOneWidget);
      expect(find.text('申请已提交'), findsNothing);
      expect(_textOf(tester, '用户名'), 'zhangsan', reason: '用户名已填好');
      expect(_textOf(tester, '密码'), isEmpty, reason: '密码不留');
    });

    testWidgets('登录时：审核中显示琥珀色说明条，开始改输入就收起；未通过显示红色；密码输错仍是红字', (tester) async {
      final api = _FakeApi()..policy = _approve;
      await _pump(tester, api);
      await _fill(tester, '用户名', 'zhangsan');
      api
        ..loginOk = false
        ..loginCode = 'registration_pending'
        ..loginDetail = _pendingDetail;
      await _fill(tester, '密码', 'pass1234');
      await _submit(tester, '登 录');
      expect(find.text(_pendingDetail), findsOneWidget);
      expect(find.byType(LoginStatusBanner), findsOneWidget);
      expect(_banner(tester).tone, AuthBannerTone.warn);
      expect(find.byType(AuthErrorText), findsNothing, reason: '等审核是待处理，不是出错');

      // 改一下输入（输入没变化时不算改）就收起
      await _fill(tester, '用户名', 'zhangsan2');
      expect(find.byType(AuthBanner), findsNothing, reason: '一开始改输入就收起');

      api
        ..loginCode = 'registration_rejected'
        ..loginDetail = _rejectedDetail;
      await _submit(tester, '登 录');
      expect(find.text(_rejectedDetail), findsOneWidget);
      expect(_banner(tester).tone, AuthBannerTone.bad);

      api
        ..loginCode = ''
        ..loginDetail = '用户名或密码错误';
      await _submit(tester, '登 录');
      expect(find.text('用户名或密码错误'), findsOneWidget);
      expect(find.byType(AuthBanner), findsNothing, reason: '没有错误码的老后端照旧走红字');

      await _fill(tester, '密码', 'pass12345');
      expect(find.text('用户名或密码错误'), findsOneWidget, reason: '普通红字留到下一次提交，行为不变');
    });
  });

  group('取不到注册方式 / 取不到验证码', () {
    testWidgets('老版本后端（没有注册方式接口）：维持上一版的样子；服务端要验证码时当场亮出来', (tester) async {
      final api = _FakeApi()
        ..registerCode = 'captcha_required'
        ..registerDetail = '注册需要先输入验证码，请更新 App 后重试';
      final h = await _pump(tester, api);
      await _toRegister(tester);
      expect(_field('邀请码（可选）'), findsOneWidget);
      expect(_field('验证码'), findsNothing);
      expect(find.byType(AuthBanner), findsNothing);
      expect(api.captchas, 0, reason: '不知道要不要验证码就不取');

      await _fillAccount(tester);
      await _submit(tester, '创建并进入');
      expect(find.text('注册需要先输入验证码，请更新 App 后重试'), findsOneWidget);
      expect(_field('验证码'), findsOneWidget, reason: '当场亮出验证码，不用退出重进');
      expect(_field('邀请码（可选）'), findsNothing);
      expect(api.captchas, 1);
      expect(_textOf(tester, '用户名'), 'zhangsan', reason: '已填的不丢');

      api.registerCode = '';
      await _fill(tester, '验证码', 'k7km');
      await _submit(tester, '创建并进入');
      expect(api.registers.last['captchaId'], 'cap-1');
      expect(api.registers.last['inviteToken'], '', reason: '验证码亮出来之后不再带邀请码');
      expect(h.auth, isA<AuthAuthenticated>());
    });

    testWidgets('服务端回 invite_only：亮出「只接受邀请」和邀请码框', (tester) async {
      final api = _FakeApi()
        ..registerCode = 'invite_only'
        ..registerDetail = '这台服务器只接受邀请注册';
      await _pump(tester, api);
      await _toRegister(tester);
      await _fillAccount(tester);
      await _submit(tester, '创建并进入');
      expect(find.text(_inviteNote), findsOneWidget);
      expect(_field('邀请码（可选）'), findsOneWidget);
      expect(_field('验证码'), findsNothing);
      expect(_textOf(tester, '用户名'), 'zhangsan');
    });

    testWidgets('验证码取不到：图位显示「点此重试」，提交前拦一句；点图重试后恢复', (tester) async {
      final api = _FakeApi()
        ..policy = _open
        ..captchaDown = true;
      await _pump(tester, api);
      await _toRegister(tester);
      expect(find.text(_failedFace), findsOneWidget);
      expect(find.byType(Image), findsNothing);

      await _fillAccount(tester);
      await _submit(tester, '创建并进入');
      expect(find.text('验证码还没加载出来：请点一下图片重试'), findsOneWidget);
      expect(api.registers, isEmpty, reason: '手里没有能用的图就不发');

      api.captchaDown = false;
      await _tap(tester, _image());
      expect(find.byType(Image), findsOneWidget);
      expect(find.text(_failedFace), findsNothing);
      expect(api.captchas, 2);
    });

    testWidgets('点图和点「看不清？换一张」都换新图，旧答案清掉；取到新图前旧图变淡留在原位', (tester) async {
      final api = _FakeApi()..policy = _open;
      await _pump(tester, api);
      await _toRegister(tester);
      await _fill(tester, '验证码', 'k7km');
      api.captchaGate = Completer<void>();
      await _tap(tester, find.text('看不清？换一张'));
      expect(api.captchas, 2);
      expect(find.byType(Image), findsOneWidget, reason: '换图途中图位不闪');
      expect(_textOf(tester, '验证码'), isEmpty, reason: '旧图上的答案没有意义');

      api.captchaGate!.complete();
      await _frames(tester, 4);
      expect(_captchaId(tester), 'cap-2');

      await _fill(tester, '验证码', 'k7km');
      await _tap(tester, _image());
      expect(api.captchas, 3);
      expect(_captchaId(tester), 'cap-3');
      expect(_textOf(tester, '验证码'), isEmpty);
    });

    testWidgets('「操作太频繁」：图不换（还有效），原因照显示', (tester) async {
      final api = _FakeApi()
        ..policy = _open
        ..registerCode = 'rate_limited'
        ..registerDetail = '操作太频繁，请 3 分钟后再试';
      await _pump(tester, api);
      await _toRegister(tester);
      await _fillAccount(tester);
      await _fill(tester, '验证码', 'k7km');
      await _submit(tester, '创建并进入');
      expect(find.text('操作太频繁，请 3 分钟后再试'), findsOneWidget);
      expect(api.captchas, 1, reason: '服务端在核销之前就拦了，图还有效');
      expect(_captchaId(tester), 'cap-1');
    });
  });

  group('手快与换服务器', () {
    testWidgets('连点提交只发一次', (tester) async {
      final api = _FakeApi()..policy = _open;
      final gate = api.registerGate = Completer<void>();
      final h = await _pump(tester, api);
      await _toRegister(tester);
      await _fillAccount(tester);
      await _fill(tester, '验证码', 'k7km');
      final btn = find.widgetWithText(FilledButton, '创建并进入');
      await tester.ensureVisible(btn);
      await tester.pump();
      await tester.tap(btn);
      await tester.tap(btn); // 连点，中间不过帧
      await _frames(tester, 4);
      expect(api.registers.length, 1);

      gate.complete();
      await _frames(tester, 4);
      expect(api.registers.length, 1);
      expect(api.logins, 1);
      expect(h.auth, isA<AuthAuthenticated>());
    });

    testWidgets('换了服务器：注册方式重问、手里的图作废、上一台路上那张回来也不认', (tester) async {
      final api = _FakeApi()..policy = _approve;
      final h = await _pump(tester, api);
      await _toRegister(tester);
      await _fill(tester, '验证码', 'k7km');
      final staleGate = api.captchaGate = Completer<void>();
      await _tap(tester, find.text('看不清？换一张'));
      expect(api.captchas, 2);

      api.policyGate = Completer<void>();
      api.captchaGate = Completer<void>(); // 新服务器那张图自己的一道路闸
      h.container.read(connectPrefillProvider.notifier).set('http://10.0.0.2:8008');
      await _frames(tester, 4);
      expect(api.policies, 2, reason: '换了服务器，注册方式重问');
      expect(find.byType(CaptchaField), findsNothing, reason: '上一台的验证码不作数');
      expect(find.byType(Image), findsNothing);
      expect(_field('邀请码（可选）'), findsOneWidget, reason: '还没问到注册方式：按上一版的样子显示');
      expect(find.text('服务器地址已自动填好'), findsOneWidget);

      api.policyGate!.complete();
      await _frames(tester, 4);
      expect(find.byType(CaptchaField), findsOneWidget);
      expect(api.captchas, 3, reason: '按新服务器重新取图');
      expect(_captchaId(tester), isNull, reason: '新图还在路上');
      expect(_field('邀请码（可选）'), findsNothing);

      api.captchaGate!.complete();
      await _frames(tester, 4);
      expect(_captchaId(tester), 'cap-3');
      await _fill(tester, '验证码', 'k7km');

      staleGate.complete(); // 上一台那张图现在才回来
      await _frames(tester, 4);
      expect(_captchaId(tester), 'cap-3', reason: '晚回来的旧图不许盖掉新的');
      expect(_textOf(tester, '验证码'), 'k7km', reason: '也不许清掉刚填的答案');
    });

    testWidgets('窄屏 + 大字号：表单滚得到底、按钮点得到，不出布局异常', (tester) async {
      final api = _FakeApi()..policy = _approve;
      await _pump(tester, api, logical: const Size(360, 640), textScale: 1.3);
      await _toRegister(tester);
      expect(find.byType(Image), findsOneWidget);
      await _fillAccount(tester);
      await _submit(tester, '提交申请');
      expect(tester.takeException(), isNull);
      expect(find.text('请输入验证码'), findsOneWidget, reason: '滚到底也拦得住');
      expect(api.registers, isEmpty);
    });
  });

  group('接口契约（真实 JianjiApi + 假网络层）', () {
    test('注册请求体：验证码与申请说明有才带；邀请码照旧总带', () async {
      final net = _Net((o) async => const _Reply(200, {'ok': true}));
      final api = net.api;
      await api.register(name: 'zhangsan', password: 'pass1234');
      expect(net.last.data, {'name': 'zhangsan', 'pass': 'pass1234', 'inviteToken': ''});
      await api.register(
          name: 'zhangsan', password: 'pass1234', inviteToken: 'inv', captchaId: 'cap-1', captchaAnswer: 'k7km', note: '我是张三');
      expect(net.last.data, {
        'name': 'zhangsan',
        'pass': 'pass1234',
        'inviteToken': 'inv',
        'captchaId': 'cap-1',
        'captchaAnswer': 'k7km',
        'note': '我是张三',
      });
      expect(net.last.method, 'POST');
      expect(net.last.uri.path, '/api/auth/register');
    });

    test('被拒时：后端文字原样给界面，错误码从响应头带出；老版本后端没有这个头 = 空串', () async {
      final refused = await _fails(_Net((o) async => const _Reply(403, {'detail': _pendingDetail}, code: 'registration_pending'))
          .api
          .login('zhangsan', 'pass1234'));
      expect(refused.message, _pendingDetail);
      expect(refused.code, 'registration_pending');
      expect(refused.statusCode, 403);

      final old = await _fails(_Net((o) async => const _Reply(403, {'detail': '注册需要邀请'})).api
          .register(name: 'zhangsan', password: 'pass1234'));
      expect(old.message, '注册需要邀请');
      expect(old.code, '', reason: '没有错误码的按原来的「只看文字」走');
      expect(old.statusCode, 403);
    });

    test('注册方式与验证码：正常解析；响应不完整 / 接口不存在时抛出，不给出半张图', () async {
      final ok = _Net((o) async => switch (o.uri.path) {
            '/api/auth/policy' => const _Reply(200, {'ok': true, 'mode': 'approve', 'hasUsers': true, 'captcha': true}),
            _ => const _Reply(200, {'ok': true, 'id': 'cap-1', 'png': _png, 'expiresMs': 300000}),
          });
      final policy = await ok.api.registrationPolicy();
      expect(policy.mode, 'approve');
      expect(policy.captcha, isTrue);
      final cap = await ok.api.fetchCaptcha();
      expect(cap.id, 'cap-1');
      expect(base64Decode(cap.pngBase64).take(4), [0x89, 0x50, 0x4E, 0x47], reason: '原样是服务端给的 PNG');

      final broken = _Net((o) async => const _Reply(200, {'ok': true, 'id': 'cap-2'}));
      await expectLater(broken.api.fetchCaptcha(), throwsFormatException);

      final gone = _Net((o) async => const _Reply(404, {'detail': 'Not Found'}));
      final e = await _fails(gone.api.registrationPolicy());
      expect(e.statusCode, 404);
      expect(e.message, 'Not Found');
    });

    test('连不上服务器：转成可见文字，错误码为空', () async {
      final down = _Net((o) async => throw DioException.connectionError(requestOptions: o, reason: 'network unreachable'));
      final e = await _fails(down.api.fetchCaptcha());
      expect(e.message, '无法连接服务器，请确认地址与简记服务状态');
      expect(e.code, '');
    });
  });

  test('注册规则只有一处：登录页只调用 core/registration_policy.dart 的判断，界面件里不另写错误码分支', () {
    final login = File('lib/features/auth/login_screen.dart').readAsStringSync();
    for (final needle in [
      'registerFormSpec(',
      'registerProblem(',
      'policyAfterRegisterFailure(',
      'captchaStaleAfter(',
      'isReviewStatus(',
      'fetchRegistrationPolicy(',
    ]) {
      expect(login, contains(needle), reason: '登录页应当通过 registration_policy.dart 的 $needle 判断，不自己另写一套');
    }
    final screens = [
      'lib/features/auth/login_screen.dart',
      'lib/features/auth/register_extras.dart',
      'lib/features/auth/captcha_field.dart',
      'lib/features/auth/auth_shell.dart',
    ];
    for (final f in screens) {
      final src = File(f).readAsStringSync();
      for (final code in ["'registration_pending'", "'registration_rejected'", "'captcha_required'", "'captcha_invalid'", "'invite_only'"]) {
        expect(src, isNot(contains(code)), reason: '$f 里不该出现写死的错误码 $code');
      }
      expect(src.split('\n').length, lessThan(300), reason: '$f 超过 300 行');
    }
    final controller = File('lib/features/auth/auth_controller.dart').readAsStringSync();
    expect(controller, contains('isRegisterPending(e.code)'));
    expect(controller, isNot(contains("'registration_pending'")));
    expect(controller.split('\n').length, lessThan(300));
    // 换服务器后旧验证码作废、注册方式重问：深链确认填入、手动改地址两个入口都走同一条路
    expect(login, contains('_rebindServer(url, autoFilled: true);'));
    expect(login, contains('_rebindServer(url.trim(), autoFilled: false);'));
  });
}

Future<ApiFailure> _fails(Future<Object?> f) async {
  try {
    await f;
    fail('应该被拒');
  } on ApiFailure catch (e) {
    return e;
  }
}

class _Reply {
  const _Reply(this.status, this.body, {this.code = ''});

  final int status;
  final Object body;
  final String code;
}

typedef _Handler = Future<_Reply> Function(RequestOptions o);

/// 假网络层：请求不出本机，按路径由测试回话；错误码照后端的做法放进响应头。
class _Net {
  _Net(this.handler) {
    api = JianjiApi(dio: Dio()..httpClientAdapter = _FakeAdapter(handler, this));
    api.setBaseUrl('http://192.168.1.30:8008');
  }

  final _Handler handler;
  late final JianjiApi api;
  final requests = <RequestOptions>[];

  RequestOptions get last => requests.last;
}

class _FakeAdapter implements HttpClientAdapter {
  _FakeAdapter(this.handler, this.net);

  final _Handler handler;
  final _Net net;

  @override
  Future<ResponseBody> fetch(RequestOptions options, Stream<Uint8List>? requestStream, Future<void>? cancelFuture) async {
    net.requests.add(options);
    final r = await handler(options);
    return ResponseBody.fromString(jsonEncode(r.body), r.status, headers: {
      Headers.contentTypeHeader: [Headers.jsonContentType],
      if (r.code.isNotEmpty) 'x-jianji-error-code': [r.code],
    });
  }

  @override
  void close({bool force = false}) {}
}
