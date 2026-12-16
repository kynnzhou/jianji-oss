import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:material_ui/material_ui.dart' show Size;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:jianji_mobile/features/auth/auth_controller.dart';
import 'package:jianji_mobile/main.dart';

const testUser = String.fromEnvironment('TUSER');
const testPass = String.fromEnvironment('TPASS');
const serverUrl = 'http://10.0.2.2:8008';

// 1x1 透明 PNG（合法魔数，通过服务端图片校验）。
final pngBytes = base64Decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M8AAAMBAQDJ/pLvAAAAAABJRU5ErkJggg==');

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('M4 附件上传落库+可下载 & 三栏断点', (tester) async {
    final c = ProviderContainer();
    addTearDown(c.dispose);
    await tester.pumpWidget(UncontrolledProviderScope(container: c, child: const JianjiApp()));
    await tester.pump(const Duration(milliseconds: 300));

    final err = await c
        .read(authControllerProvider.notifier)
        .login(serverUrl: serverUrl, name: testUser, password: testPass);
    expect(err, isNull, reason: '登录失败：$err');
    final api = c.read(authRepositoryProvider).api;

    // —— 1) 附件上传：真实字节 → 服务端落库 → 返回 url 可下载且字节一致 ——
    final url = await api.uploadAttachment('m4test.png', pngBytes);
    expect(url, startsWith('/attachments/'), reason: '应返回相对附件 url');
    final absolute = 'http://10.0.2.2:8008$url';
    final client = HttpClient();
    final req = await client.getUrl(Uri.parse(absolute));
    final resp = await req.close();
    expect(resp.statusCode, 200, reason: '附件应可下载（免鉴权，随机名即凭证）');
    final downloaded = <int>[];
    await for (final chunk in resp) {
      downloaded.addAll(chunk);
    }
    client.close(force: true);
    expect(Uint8List.fromList(downloaded), equals(pngBytes), reason: '下载字节应与上传一致');

    // —— 2) 三栏断点：宽屏（≥840 逻辑像素）左栏常驻，无需开抽屉即可见「全部笔记」——
    await tester.binding.setSurfaceSize(const Size(1200, 900));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(find.text('全部笔记'), findsWidgets, reason: '宽屏应常驻显示侧栏（三栏/双栏）');
    await tester.binding.setSurfaceSize(null);
    await tester.pump();

    // 排空登录后后台 reconcile / 流广播，避免"测试完成后才失败"的晚到异步。
    for (var i = 0; i < 12; i++) {
      await tester.pump(const Duration(milliseconds: 250));
    }
  });
}
