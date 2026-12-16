/// Round29 A1：捕获保存服务——速记浮层与分享轻捕获页共用的落库口。
/// 走既有 sync_engine.upsertNoteLocal（本地库 + dirty 标记 + 自动增量推送），
/// 离线时留待同步队列（列表页同步指示器可见），不新增任何同步语义。
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:record/record.dart';

import '../../core/tags.dart';
import '../auth/providers.dart' show syncEngineProvider;
import 'capture_text.dart';

/// 无笔记本时兜底创建的默认笔记本（与 Web 端 restore 兜底同名语义）。
const defaultCaptureNotebook = '收集箱';

/// 速记页用的录音器工厂（Round49）。默认用 record 插件；
/// 测试里 override 成不碰原生通道的假实现——组件测试环境下插件的权限查询会一直挂着不返回。
final audioRecorderFactoryProvider =
    Provider<AudioRecorder Function()>((_) => AudioRecorder.new);

Future<String> saveCapture(
  WidgetRef ref, {
  required String content,
  required List<String> tags,
  String? notebookId,
}) async {
  final engine = ref.read(syncEngineProvider);
  var nbId = notebookId;
  if (nbId == null || nbId.isEmpty) {
    final first = await engine.watchNotebooks().first;
    if (first.isEmpty) {
      await engine.upsertNotebookLocal(id: randomHexId(), name: defaultCaptureNotebook);
      final again = await engine.watchNotebooks().first;
      nbId = again.first.id;
    } else {
      nbId = first.first.id;
    }
  }
  final now = DateTime.now().millisecondsSinceEpoch;
  final id = randomHexId();
  await engine.upsertNoteLocal(
    id: id,
    notebookId: nbId,
    title: deriveCaptureTitle(content),
    content: content,
    tags: tags,
    createdAt: now,
    titleEdited: 1,
  );
  return id;
}
