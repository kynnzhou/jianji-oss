import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../auth/auth_controller.dart';
import '../auth/providers.dart';

/// 单条消息。error 角色用于失败可见（红线 10）：未配 Key/限额/网络/超时全走这里。
class AiChatMessage {
  AiChatMessage.user(this.content)
      : role = 'user',
        sources = const [],
        streaming = false;

  AiChatMessage.assistant(this.content, {this.sources = const [], this.streaming = false})
      : role = 'assistant';

  AiChatMessage.error(this.content)
      : role = 'error',
        sources = const [],
        streaming = false;

  final String role;
  final String content;
  final List<AiSource> sources;
  final bool streaming;
}

class AiChatState {
  const AiChatState({
    this.messages = const [],
    this.conversationId = '',
    this.streaming = false,
  });

  final List<AiChatMessage> messages;
  final String conversationId;
  final bool streaming;

  AiChatState copyWith({
    List<AiChatMessage>? messages,
    String? conversationId,
    bool? streaming,
  }) =>
      AiChatState(
        messages: messages ?? this.messages,
        conversationId: conversationId ?? this.conversationId,
        streaming: streaming ?? this.streaming,
      );
}

/// AI 问答控制器（Round27 甲方案：AI 成为一等公民 Tab）。
/// 协议对齐 Web chat.js：120 秒看门狗、停止保留半截回答、错误入聊天流。
class AiChatController extends Notifier<AiChatState> {
  Timer? _watchdog;
  CancelToken? _cancelToken;
  bool _timedOut = false;

  @override
  AiChatState build() => const AiChatState();

  JianjiApi get _api => ref.read(authRepositoryProvider).api;

  void _clearWatchdog() {
    _watchdog?.cancel();
    _watchdog = null;
  }

  /// 空态教学示例（可点直接发问，见交互稿 §三）。
  Future<void> send(String question) async {
    final q = question.trim();
    if (q.isEmpty || state.streaming) return;
    final history = [
      for (final m in state.messages)
        if (m.role == 'user' || m.role == 'assistant') (role: m.role, content: m.content),
    ];
    _timedOut = false;
    _cancelToken = CancelToken();
    _watchdog = Timer(const Duration(seconds: 120), () {
      _timedOut = true;
      _cancelToken?.cancel();
    });
    state = state.copyWith(
      messages: [...state.messages, AiChatMessage.user(q), AiChatMessage.assistant('', streaming: true)],
      streaming: true,
    );

    Stream<AiEvent>? events;
    try {
      events = await _api.aiChat(
        question: q,
        history: history,
        conversationId: state.conversationId,
        onConversationId: (id) => state = state.copyWith(conversationId: id),
      );
      await for (final e in events) {
        switch (e) {
          case AiSourcesEvent():
            _attachSources(e.notes);
          case AiDeltaEvent():
            _appendDelta(e.text);
          case AiErrorEvent():
            _fail(e.message);
            return;
          case AiDoneEvent():
            _finish();
            return;
        }
      }
      // 流自然收尾：正常都由 done 提前返回；漏发 done 的兜底
      _finish();
    } on DioException catch (e) {
      if (CancelToken.isCancel(e)) {
        _finish(); // 用户停止：保留半截回答（服务端同步落库半截，额度已退）
        if (_timedOut) {
          _appendError('请求超时（120 秒），请稍后重试');
        }
        return;
      }
      _fail('网络异常：${e.message ?? e.type.name}');
    } on ApiFailure catch (e) {
      _fail(e.message);
    } catch (e) {
      _fail('AI 助手异常：$e');
    } finally {
      _clearWatchdog();
      _cancelToken = null;
    }
  }

  /// 停止生成（停止按钮）：取消流，保留已生成的部分。
  void stop() {
    if (!state.streaming) return;
    _clearWatchdog();
    _cancelToken?.cancel();
    _cancelToken = null;
  }

  /// 新会话：清空本地消息与当前会话指针；旧会话仍保留在服务端历史里。
  void newConversation() {
    stop();
    state = const AiChatState();
  }

  /// 载入历史会话。失败抛 ApiFailure 由界面展示（红线 10）。
  Future<void> loadConversation(String id) async {
    stop();
    final items = await _api.aiConversationMessages(id);
    final db = ref.read(appDatabaseProvider);
    final msgs = <AiChatMessage>[];
    List<String>? pendingSourceIds;
    for (final it in items) {
      if ((it['type'] ?? '') == 'sources') {
        final ids = (it['noteIds'] as List?) ?? const [];
        pendingSourceIds = ids.map((e) => e.toString()).toList();
        continue;
      }
      final role = (it['role'] ?? '').toString();
      final content = (it['content'] ?? '').toString();
      if (role == 'user') {
        msgs.add(AiChatMessage.user(content));
      } else if (role == 'assistant') {
        var sources = const <AiSource>[];
        if (pendingSourceIds != null && pendingSourceIds.isNotEmpty) {
          final srcIds = pendingSourceIds;
          // 历史消息只存 noteIds：标题从本地镜像反查（不在本机时给占位名）
          final rows = await (db.select(db.notes)..where((t) => t.id.isIn(srcIds))).get();
          final titleOf = {for (final r in rows) r.id: r.title};
          sources = [
            for (final nid in srcIds)
              AiSource(id: nid, title: titleOf[nid] ?? '笔记（不在本机）', notebookId: ''),
          ];
        }
        msgs.add(AiChatMessage.assistant(content, sources: sources));
      }
      pendingSourceIds = null;
    }
    state = AiChatState(messages: msgs, conversationId: id);
  }

  /// 删除历史会话（连带消息，服务端语义）。
  Future<void> deleteConversation(String id) => _api.aiDeleteConversation(id);

  /// 历史会话列表（底部弹层用）。
  Future<List<AiConversationItem>> fetchConversations() => _api.aiConversations();

  void _appendDelta(String text) {
    final msgs = [...state.messages];
    if (msgs.isEmpty) return;
    final last = msgs.last;
    if (last.role != 'assistant' || !last.streaming) return;
    msgs[msgs.length - 1] = AiChatMessage.assistant(last.content + text, sources: last.sources, streaming: true);
    state = state.copyWith(messages: msgs);
  }

  void _attachSources(List<AiSource> notes) {
    final msgs = [...state.messages];
    if (msgs.isEmpty) return;
    final last = msgs.last;
    if (last.role != 'assistant' || !last.streaming) return;
    msgs[msgs.length - 1] = AiChatMessage.assistant(last.content, sources: notes, streaming: true);
    state = state.copyWith(messages: msgs);
  }

  void _finish() {
    final msgs = [...state.messages];
    if (msgs.isNotEmpty) {
      final last = msgs.last;
      if (last.role == 'assistant' && last.streaming) {
        // 半截空回答（停止极早）：整条移除，不留空泡
        if (last.content.trim().isEmpty && last.sources.isEmpty) {
          msgs.removeLast();
        } else {
          msgs[msgs.length - 1] = AiChatMessage.assistant(last.content, sources: last.sources);
        }
      }
    }
    state = state.copyWith(messages: msgs, streaming: false);
  }

  /// 失败可见（红线 10）：流中占位泡替换/补充为错误条目。
  void _fail(String message) {
    _clearWatchdog();
    final msgs = [...state.messages];
    if (msgs.isNotEmpty && msgs.last.role == 'assistant' && msgs.last.streaming) {
      final partial = msgs.last;
      msgs
        ..removeLast()
        ..add(AiChatMessage.assistant(partial.content, sources: partial.sources));
    }
    msgs.add(AiChatMessage.error(message));
    state = state.copyWith(messages: msgs, streaming: false);
  }

  void _appendError(String message) {
    state = state.copyWith(messages: [...state.messages, AiChatMessage.error(message)]);
  }
}

final aiChatProvider = NotifierProvider<AiChatController, AiChatState>(AiChatController.new);
