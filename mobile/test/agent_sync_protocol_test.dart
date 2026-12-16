import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:drift/native.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/api_client.dart';
import 'package:jianji_mobile/data/app_database.dart';
import 'package:jianji_mobile/features/ai/agent_proposal_list.dart';
import 'package:jianji_mobile/features/ai/agent_sheet.dart';
import 'package:jianji_mobile/features/auth/providers.dart';
import 'package:jianji_mobile/sync/sync_engine.dart';
import 'package:material_ui/material_ui.dart';

import 'sync_engine_test.dart' show FakeApi, dirtyNote;

void main() {
  late AppDatabase db;
  late JianjiApi api;
  late List<RequestOptions> requests;
  const state = {
    'title': '中文标题', 'contentHash': 'abc', 'tags': ['工作'], 'notebookId': 'nb',
    'deletedAt': null, 'updatedAt': 123, 'titleEdited': true, 'pinned': false,
  };
  const action = AgentAction(op: 'append', noteId: 'a', text: '新增段落');

  setUp(() {
    db = AppDatabase(NativeDatabase.memory());
    requests = [];
    final dio = Dio();
    dio.interceptors.add(InterceptorsWrapper(onRequest: (request, handler) {
      requests.add(request);
      if (request.path == '/api/ai/agent') {
        final data = jsonEncode({
          'type': 'final', 'reply': '整理建议', 'actions': [action.toJson()],
          'expectedStates': {'a': state, 'other': state},
        });
        final bytes = utf8.encode('data: $data\n\n');
        final chunks = bytes.map((b) => Uint8List.fromList([b]));
        handler.resolve(Response<ResponseBody>(requestOptions: request,
            data: ResponseBody(Stream.fromIterable(chunks), 200)));
        return;
      }
      final result = switch (request.path) {
        '/api/notes/sync' => {'applied': {'stale': 1, 'staleDeleteNoteIds': ['a']}, 'noteVersions': {'b': 99}},
        '/api/ai/agent/apply' => {'batchId': 'batch', 'applied': 1},
        '/api/ai/agent/revert' => {'skipped': 2, 'reverted': 0},
        _ => throw StateError(request.path),
      };
      handler.resolve(Response<Map<String, dynamic>>(requestOptions: request, data: result));
    }));
    api = JianjiApi(dio: dio);
  });
  tearDown(() async {
    await api.close();
    await db.close();
  });

  test('F02 实际请求发送 deleteNoteVersions，响应同时读取顶层版本与过期删除', () async {
    final applied = await api.syncNotes(deleteNoteIds: ['a'], deleteNoteVersions: {'a': 42});
    expect(requests.single.data['deleteNoteVersions'], {'a': 42});
    expect(applied.noteVersions, {'b': 99});
    expect(applied.staleDeleteNoteIds, ['a']);
    expect(applied.hasConflict, isFalse);
  });

  test('提案生成后本地变更，执行仍透传原始快照，只附带勾选目标', () async {
    final event = (await (await api.aiAgent(question: '整理')).single) as AgentFinalEvent;
    final view = await AgentProposalView.load(db, event);
    expect(view.titleOf('a'), '中文标题');
    await db.into(db.notes).insert(dirtyNote('a', title: '新标题'));
    await api.agentApply(view.actions, expectedStates: view.expectedStates);
    expect(requests.last.data['expectedStates'], {'a': state});
    expect(await api.agentRevert('batch'), 2);
  });

  test('旧提案缺快照时锁定展示时的本地原文，未知目标不能执行，创建来源不列入写入', () async {
    await db.into(db.notes).insert(dirtyNote('a', dirty: 0));
    final view = await AgentProposalView.load(db, const AgentFinalEvent(reply: '', actions: [action]));
    await db.delete(db.notes).go();
    await api.agentApply([action], expectedStates: view.expectedStates);
    expect(requests.single.data['expectedStates'], {
      'a': {'title': 't', 'content': 'c', 'tags': ['x'], 'notebookId': 'nb1', 'deletedAt': null, 'updatedAt': 2000},
    });
    expect(() => selectedAgentStates([action], {}), throwsA(isA<ApiFailure>()));
    expect(selectedAgentStates([const AgentAction(op: 'create', sourceNoteIds: ['a'])], {}), isEmpty);
  });

  testWidgets('整理面板在撤销后显示中文跳过数量，不再声称全部恢复', (tester) async {
    final engine = SyncEngine(FakeApi(), db);
    addTearDown(engine.dispose);
    await tester.pumpWidget(ProviderScope(overrides: [
      appDatabaseProvider.overrideWithValue(db), apiClientProvider.overrideWithValue(api),
      syncEngineProvider.overrideWithValue(engine),
    ], child: const MaterialApp(home: Scaffold(body: AgentSheet()))));
    await tester.enterText(find.byType(TextField), '整理');
    await tester.tap(find.text('开始整理'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('执行所选（1 项）'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('撤销整批'));
    await tester.pumpAndSettle();
    expect(find.text('有 2 项未撤销，已保留后续改动'), findsOneWidget);
    expect(find.textContaining('恢复原样'), findsNothing);
  });
}
