import 'dart:io';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:jianji_mobile/features/auth/auth_controller.dart';
import 'package:jianji_mobile/main.dart';

// 凭据经 --dart-define 运行时注入，绝不写进文件（红线：密码不落盘）。
const testUser = String.fromEnvironment('TUSER');
const testPass = String.fromEnvironment('TPASS');

Future<bool> waitFor(WidgetTester tester, Finder finder, {int maxSeconds = 20}) async {
  for (var i = 0; i < maxSeconds * 10; i++) {
    if (finder.evaluate().isNotEmpty) return true;
    await tester.pump(const Duration(milliseconds: 100));
  }
  return finder.evaluate().isNotEmpty;
}

Future<void> doLogin(WidgetTester tester, ProviderContainer c) async {
  await c.read(authControllerProvider.notifier).logout(); // 幂等：清残留会话
  await tester.pump(const Duration(milliseconds: 300));
  expect(await waitFor(tester, find.text('登 录')), isTrue, reason: '登出后未回登录页');
  if (find.text('未设置服务器地址').evaluate().isNotEmpty) {
    await tester.tap(find.text('切换'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField).last, 'http://10.0.2.2:8008');
    await tester.pump();
    await tester.tap(find.text('使用'));
    await tester.pumpAndSettle();
  }
  await tester.enterText(find.widgetWithText(TextFormField, '用户名'), testUser);
  await tester.enterText(find.widgetWithText(TextFormField, '密码'), testPass);
  await tester.tap(find.text('登 录'));
  expect(await waitFor(tester, find.textContaining('已连接 http://')), isTrue,
      reason: '登录后未进入主页');
}

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  const flow = String.fromEnvironment('FLOW', defaultValue: 'lifecycle');

  if (flow == 'seedcold') {
    // 登录成功后 exit(0) 杀掉 App 进程（磁盘数据与 Keystore 留存），
    // 供外部 `am start` 验证真实冷启动会话恢复。harness 会报失败，属预期。
    testWidgets('M0 seedcold：登录→自杀', (tester) async {
      final c = ProviderContainer();
      await tester.pumpWidget(UncontrolledProviderScope(
          container: c, child: const JianjiApp()));
      await tester.pump(const Duration(milliseconds: 300));
      if (await waitFor(tester, find.textContaining('已连接 http://'), maxSeconds: 8)) {
        exit(0); // 已是登录态，直接留证
      }
      await doLogin(tester, c);
      await tester.pump(const Duration(seconds: 1));
      exit(0);
    });
    return;
  }

  testWidgets('M0 全生命周期：登录→token持久化→恢复→登出→再登录', (tester) async {
    final c = ProviderContainer();
    addTearDown(c.dispose);
    await tester.pumpWidget(UncontrolledProviderScope(
        container: c, child: const JianjiApp()));
    await tester.pump(const Duration(milliseconds: 300));

    // 1) 登录（若冷启动已恢复会话则先登出，保证幂等）
    if (await waitFor(tester, find.textContaining('已连接 http://'), maxSeconds: 8)) {
      await tester.tap(find.byIcon(Icons.logout));
      expect(await waitFor(tester, find.text('登 录')), isTrue, reason: '登出后未回登录页');
    }
    await doLogin(tester, c);

    // 2) token 确实写入了 Keystore 背书的存储（非内存态）
    final token = await c.read(authRepositoryProvider).readToken();
    expect(token, isNotNull, reason: '登录后 token 未持久化');
    expect(token!.length, 64, reason: 'token 应为后端签发的 64 位 hex');

    // 3) 内存清空后走 restore()：用持久化 token 打真实 /api/me 恢复会话
    c.read(authRepositoryProvider).api.token = null;
    await c.read(authControllerProvider.notifier).restore();
    expect(c.read(authControllerProvider), isA<AuthAuthenticated>(),
        reason: 'restore() 未能凭持久化 token 恢复会话');

    // 4) 登出：本机清凭据 + 回登录页
    await c.read(authControllerProvider.notifier).logout();
    expect(await waitFor(tester, find.text('登 录')), isTrue, reason: '登出后未回登录页');
    expect(await c.read(authRepositoryProvider).readToken(), isNull,
        reason: '登出后 token 应被清除');

    // 5) 再登录收尾：让 App 停在已登录主页，供外部强杀进程做真实冷启动验证
    await doLogin(tester, c);
  });
}
