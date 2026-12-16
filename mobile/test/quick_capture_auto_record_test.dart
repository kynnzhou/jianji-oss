import 'package:drift/native.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:record/record.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:jianji_mobile/core/api_client.dart';
import 'package:jianji_mobile/core/models.dart';
import 'package:jianji_mobile/data/app_database.dart';
import 'package:jianji_mobile/features/auth/providers.dart';
import 'package:jianji_mobile/features/capture/capture_service.dart';
import 'package:jianji_mobile/features/capture/quick_capture_page.dart';
import 'package:jianji_mobile/features/lock/lock.dart';
import 'package:jianji_mobile/sync/sync_engine.dart';

/// Round49「点开即录」的守卫测试（AGENTS 12）：应用锁锁定时不开麦，解锁后才开；
/// 非语音入口（autoRecord=false）永不自动开；解锁只放行一次。
///
/// 观测点 = 假录音器的权限查询次数（页面开录的第一步）。组件测试环境里真插件的权限查询
/// 会一直挂着不返回，所以录音器经 audioRecorderFactoryProvider 换成不碰原生通道的假实现。

class _NoopApi extends JianjiApi {
  @override
  Future<({List<NotebookDto> notebooks, List<NoteDto> notes})> getNotes() async =>
      (notebooks: const <NotebookDto>[], notes: const <NoteDto>[]);
}

/// 假录音器：权限一律「被拒」——页面走既有的「麦克风权限被拒绝」提示收场，不真的录。
class _FakeRecorder extends AudioRecorder {
  int permissionChecks = 0;

  @override
  Future<bool> hasPermission({bool request = true}) async {
    permissionChecks++;
    return false;
  }

  @override
  Future<void> dispose() async {}
}

/// 假录音器的基类构造仍会向插件通道发一条「create」：测试里给该通道挂一个有求必应的
/// 处理器，否则这条没人等的调用会以 MissingPluginException 落到测试的错误区。
const _recordChannel = 'com.llfbandit.record/messages';

void _stubRecordChannel(WidgetTester tester) {
  final codec = const StandardMethodCodec();
  tester.binding.defaultBinaryMessenger.setMockMessageHandler(
      _recordChannel, (_) async => codec.encodeSuccessEnvelope(null));
}

void _unstubRecordChannel(WidgetTester tester) {
  tester.binding.defaultBinaryMessenger.setMockMessageHandler(_recordChannel, null);
}

/// 先堵通道、再造假录音器（它的基类构造会立刻向通道发「create」，顺序不能反）。
void _armRecorder(WidgetTester tester) {
  _stubRecordChannel(tester);
  _recorder = _FakeRecorder();
}

late _FakeRecorder _recorder;

void main() {
  late AppDatabase db;
  late SyncEngine engine;
  late ProviderContainer container;

  setUp(() {
    SharedPreferences.setMockInitialValues({});
    db = AppDatabase(NativeDatabase.memory());
    engine = SyncEngine(_NoopApi(), db);
    container = ProviderContainer(overrides: [
      appDatabaseProvider.overrideWithValue(db),
      syncEngineProvider.overrideWithValue(engine),
      audioRecorderFactoryProvider.overrideWithValue((() => _recorder)),
    ]);
  });
  tearDown(() async {
    container.dispose();
    engine.dispose();
    await db.close();
  });

  Future<void> settle(WidgetTester tester) async {
    // 等 _load（笔记本流首值 + 偏好读取）与点开即录的下一帧回调、权限查询落定
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
  }

  Future<void> pumpQuick(WidgetTester tester, {required bool autoRecord}) async {
    await tester.pumpWidget(UncontrolledProviderScope(
      container: container,
      child: MaterialApp(home: QuickCapturePage(autoRecord: autoRecord)),
    ));
    await settle(tester);
  }

  /// 收尾：卸载页面并把提示条的计时器排空（否则「Timer still pending」不变量会挂）
  Future<void> finish(WidgetTester tester) async {
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 3));
    _unstubRecordChannel(tester);
  }

  testWidgets('未锁 + 语音入口：立即尝试开录一次', (tester) async {
    _armRecorder(tester);
    container.read(appLockedProvider.notifier).set(false);
    await pumpQuick(tester, autoRecord: true);
    expect(_recorder.permissionChecks, 1);
    expect(find.textContaining('麦克风权限被拒绝'), findsOneWidget, reason: '被拒时走既有提示，不弹别的');
    await finish(tester);
  });

  testWidgets('锁定 + 语音入口：不开录；解锁后才开，且只开一次', (tester) async {
    _armRecorder(tester);
    await pumpQuick(tester, autoRecord: true);
    expect(container.read(appLockedProvider), isTrue, reason: '锁定态初值是「先当锁着」');
    expect(_recorder.permissionChecks, 0, reason: '锁屏背后不能开麦');
    container.read(appLockedProvider.notifier).set(false);
    await settle(tester);
    expect(_recorder.permissionChecks, 1, reason: '解锁后自动开录');
    // 解锁态重复通知 / 多给几帧都不该再开一次
    container.read(appLockedProvider.notifier).set(true);
    container.read(appLockedProvider.notifier).set(false);
    await settle(tester);
    expect(_recorder.permissionChecks, 1, reason: '已尝试过的页面不重复开录');
    await finish(tester);
  });

  testWidgets('未锁 + 普通入口：不自动开录', (tester) async {
    _armRecorder(tester);
    container.read(appLockedProvider.notifier).set(false);
    await pumpQuick(tester, autoRecord: false);
    expect(_recorder.permissionChecks, 0);
    await finish(tester);
  });
}
