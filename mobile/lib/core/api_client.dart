import 'dart:convert';
import 'dart:io';

import 'package:dio/dio.dart';

import 'attachment_url.dart';
import 'models.dart';
import 'network_errors.dart';
import 'registration_policy.dart';

/// 后端契约（backend/main.py，2026-09-29 逐行核实）：
/// - POST /api/auth/login {name, pass, mode:"token"} → {ok, token, user, users, notes}
///   401 用户名或密码错误 / 403 账号停用 / 429 失败锁定（Retry-After）
/// - GET /api/me → {ok, user}
/// - POST /api/auth/logout（X-Auth-Token）
/// - GET /api/health → {ok, hasUsers, v, appVersion, schemaVersion}（无鉴权）
/// 鉴权走 X-Auth-Token 头通道；头鉴权不受 CSRF 校验约束（main.py:253-256）。
class ApiFailure implements Exception {
  ApiFailure(this.message, {this.statusCode, this.code = ''});

  final String message;
  final int? statusCode;

  /// 后端的稳定错误码（响应头 X-Jianji-Error-Code，Round68）：registration_pending / registration_rejected /
  /// captcha_required / captcha_invalid / rate_limited / invite_only。界面据此走不同分支，文案仍以 message 为准。
  /// 老版本后端没有这个头 = 空串，各处按原来的「只看 message」走。
  final String code;

  bool get isUnauthenticated => statusCode == 401;

  @override
  String toString() => message;
}

class JianjiUser {
  const JianjiUser(
      {required this.id, required this.name, required this.role, this.aiEnabled = true, this.displayName});

  final String id;
  final String name;
  final String role;
  /// Round36：按用户 AI 授权（后端管理员恒下发 true）
  final bool aiEnabled;
  /// Round41：显示名（可空；未设置时 UI 回退登录名 name）
  final String? displayName;

  factory JianjiUser.fromJson(Map<String, dynamic> j) => JianjiUser(
        id: j['id'] as String,
        name: j['name'] as String,
        role: (j['role'] as String?) ?? 'user',
        aiEnabled: (j['aiEnabled'] as bool?) ?? true,
        displayName: j['displayName'] as String?,
      );
}

class JianjiApi {
  JianjiApi({String? token, Dio? dio})
      : _dio = dio ??
            Dio(BaseOptions(
              connectTimeout: const Duration(seconds: 8),
              receiveTimeout: const Duration(seconds: 15),
              sendTimeout: const Duration(seconds: 15),
              responseType: ResponseType.json,
            )) {
    _dio.interceptors.add(InterceptorsWrapper(
      onResponse: (r, handler) {
        _syncClock(r);
        handler.next(r);
      },
    ));
    if (token != null) this.token = token;
  }

  final Dio _dio;

  /// 设置即同步到请求头（鉴权通道 X-Auth-Token，后端 main.py 头解析）。
  String? get token => _token;
  String? _token;

  set token(String? t) {
    _token = t;
    if (t == null) {
      _dio.options.headers.remove('X-Auth-Token');
    } else {
      _dio.options.headers['X-Auth-Token'] = t;
    }
  }

  void setBaseUrl(String url) {
    // 精确匹配协议前缀（审计 L8）：startsWith('http') 会把 'httpfoo://x' 之类误判为绝对地址
    _dio.options.baseUrl = normalizeBaseUrl(url);
  }

  /// 归一化用户手输的服务器地址：trim、全角标点/数字→半角、去内部空格、缺 scheme 补 http://。
  /// 中文键盘高频输入错误：全角冒号 1.0.x 已处理；全角句号漏网致『192。168。0。30』在
  /// 请求期以 unknown 异常爆成「网络异常：unknown」（1.0.27 实机复现），此处一并收口。
  static String normalizeBaseUrl(String url) {
    const fwPunct = {'。': '.', '．': '.', '：': ':', '／': '/', '－': '-', '　': ''};
    final sb = StringBuffer();
    for (final ch in url.trim().runes) {
      final s = String.fromCharCode(ch);
      final mapped = fwPunct[s];
      if (mapped != null) {
        sb.write(mapped);
        continue;
      }
      final code = ch; // 全角数字 ０-９（U+FF10-FF19）→ ASCII
      if (code >= 0xFF10 && code <= 0xFF19) {
        sb.write(String.fromCharCode(code - 0xFEE0));
        continue;
      }
      sb.write(s);
    }
    var u = sb.toString().replaceAll(' ', '');
    // 全角斜杠映射后的残缺 scheme 分隔修齐（Dart replaceFirst 不展开捕获组引用，用显式重拼）：
    // http:/ → http://，http// → http://
    for (final re in [RegExp(r'^(https?):/(?!/)'), RegExp(r'^(https?):(?!/)'), RegExp(r'^(https?)//')]) {
      final m = re.firstMatch(u);
      if (m != null) {
        u = '${m.group(1)}://${u.substring(m.end)}';
        break;
      }
    }
    if (!(u.startsWith('http://') || u.startsWith('https://'))) {
      u = 'http://$u';
    }
    return u;
  }

  /// 地址形状校验：不合法返回面向用户的错误文案，合法返回 null（红线 10：入口处可见）。
  /// 文案回显归一化结果——用户能看到自己输入被理解成了什么（全角标点等隐形问题立现）。
  static String? validateBaseUrl(String url) {
    final n = normalizeBaseUrl(url);
    final u = Uri.tryParse(n);
    if (u == null || u.host.isEmpty) {
      return '服务器地址格式不对（识别为「$n」）：应为 http://IP:端口，例如 http://192.168.1.100:18000';
    }
    final p = u.port;
    if (p != 0 && (p < 1 || p > 65535)) {
      return '服务器端口不合法（1-65535）：$n';
    }
    return null;
  }

  /// 服务器时间校准（审计 M6）：设备时钟慢的用户若用本地时间打 updatedAt，
  /// 写回会被服务端 updated_at 守卫永远判 stale。从任意响应 Date 头算
  /// offset=服务器毫秒-本地毫秒，同步引擎打时间戳走 nowMs()。
  int get clockOffsetMs => _clockOffsetMs;
  int _clockOffsetMs = 0;

  /// 校准后的当前 epoch 毫秒（本地时钟 + 服务器偏差）。
  int nowMs() => DateTime.now().millisecondsSinceEpoch + _clockOffsetMs;

  void _syncClock(Response response) {
    final date = response.headers.value('date');
    if (date == null) return;
    try {
      // Date 头 1 秒精度足够：时钟危害以分钟计（stale 误判阈值远大于 1s）
      final serverMs = HttpDate.parse(date).millisecondsSinceEpoch;
      _clockOffsetMs = serverMs - DateTime.now().millisecondsSinceEpoch;
    } on FormatException {
      // 畸形 Date 头：保持本地时钟，不做危险校准
    }
  }

  /// 当前服务器绝对基址（预览相对 url 时拼接用）。
  String get baseUrl => _dio.options.baseUrl;

  Future<void> close() async => _dio.close(force: true);

  /// 统一错误出口：后端 {detail} 优先，网络/超时/证书/DNS 走单一分类器（network_errors.dart）。
  /// 后端带了错误码响应头（X-Jianji-Error-Code）时一并带出（Dio 的响应头名一律小写）。
  Future<T> _guard<T>(Future<T> Function() run) async {
    try {
      return await run();
    } on DioException catch (e) {
      throw ApiFailure(friendlyDioError(e),
          statusCode: e.response?.statusCode, code: e.response?.headers.value('x-jianji-error-code') ?? '');
    }
  }

  Future<({bool hasUsers, String appVersion})> health() => _guard(() async {
        final r = await _dio.get<Map<String, dynamic>>('/api/health');
        final j = r.data ?? const {};
        return (hasUsers: j['hasUsers'] == true, appVersion: (j['appVersion'] ?? '').toString());
      });

  /// R7 三期：应用内更新——触发服务端代下载（key 白名单在服务端强制）
  Future<void> updateDownloadStart(String key) => _guard(() async {
        await _dio.post<void>('/api/update/download', data: {'key': key});
      });

  /// 下载进度/状态：{state, received, error, file}
  Future<Map<String, dynamic>> updateDownloadStatus() => _guard(() async {
        final r = await _dio.get<Map<String, dynamic>>('/api/update/download/status');
        return r.data ?? const {};
      });

  /// 从 NAS 快通道流式拉取已就绪的更新包到 [savePath]（60MB 不再整包进内存），
  /// onProgress(received, total) 按字节回报（total=Content-Length）。
  Future<void> updateDownloadFileTo(String savePath,
          {void Function(int received, int total)? onProgress}) =>
      _guard(() async {
        await _dio.download('/api/update/download/file', savePath,
            options: Options(responseType: ResponseType.bytes),
            onReceiveProgress: onProgress);
      });

  /// 下载自己服务器上的附件到 [savePath]（附件下载要登录且归本人，2026-12-22 审核）。
  /// 只接受当前服务器上的附件地址——登录令牌只发给当前配置的服务器，绝不跟着外链发出去。
  /// 返回响应头里的 Content-Disposition（含上传时的原文件名），没有则返回 null。
  Future<String?> attachmentDownloadTo(String url, String savePath,
          {void Function(int received, int total)? onProgress}) =>
      _guard(() async {
        if (ownAttachmentUrl(url, baseUrl) == null) {
          throw ApiFailure('只能下载当前服务器上的附件');
        }
        final r = await _dio.download(url, savePath,
            options: Options(responseType: ResponseType.bytes),
            onReceiveProgress: onProgress);
        return r.headers.value('content-disposition');
      });

  Future<({String token, JianjiUser user})> login(String name, String password) => _guard(() async {
        final r = await _dio.post<Map<String, dynamic>>('/api/auth/login',
            data: {'name': name, 'pass': password, 'mode': 'token'});
        final j = r.data ?? const {};
        final token = j['token'] as String?;
        if (token == null || j['ok'] != true || j['user'] == null) {
          throw ApiFailure('登录响应缺少 token（服务器版本过旧？）');
        }
        this.token = token;
        return (token: token, user: JianjiUser.fromJson(j['user'] as Map<String, dynamic>));
      });

  /// POST /api/auth/register {name, pass, inviteToken, captchaId, captchaAnswer, note}；非空库需邀请令牌或 admin 会话，
  /// 被拒时后端给可读 detail（401/403/400/429）并在响应头带错误码，原样上抛展示。
  /// Round68：验证码与申请说明只有自助注册（需审核 / 自由注册）才带，带没带由 RegisterFormSpec 决定。
  /// 响应不含 token，建号成功后须再 login；「需审核」回 403 + registration_pending，不建号。
  Future<void> register({
    required String name,
    required String password,
    String inviteToken = '',
    String captchaId = '',
    String captchaAnswer = '',
    String note = '',
  }) =>
      _guard(() async {
        await _dio.post<Map<String, dynamic>>('/api/auth/register', data: {
          'name': name,
          'pass': password,
          'inviteToken': inviteToken,
          if (captchaId.isNotEmpty) 'captchaId': captchaId,
          if (captchaId.isNotEmpty) 'captchaAnswer': captchaAnswer,
          if (note.isNotEmpty) 'note': note,
        });
      });

  /// 注册方式（GET /api/auth/policy，无鉴权；Round68）。
  Future<RegistrationPolicy> registrationPolicy() => _guard(() async =>
      RegistrationPolicy.fromJson((await _dio.get<Map<String, dynamic>>('/api/auth/policy')).data ?? const {}));

  /// 取一张图片验证码（GET /api/auth/captcha；Round68）：5 分钟有效、用一次作废。
  Future<CaptchaChallenge> fetchCaptcha() => _guard(() async =>
      CaptchaChallenge.fromJson((await _dio.get<Map<String, dynamic>>('/api/auth/captcha')).data ?? const {}));

  Future<JianjiUser> me() => _guard(() async {
        final r = await _dio.get<Map<String, dynamic>>('/api/me');
        final j = r.data ?? const {};
        return JianjiUser.fromJson(j['user'] as Map<String, dynamic>);
      });

  Future<void> logout() => _guard(() async {
        await _dio.post<Map<String, dynamic>>('/api/auth/logout');
      });

  /// 全量拉取（GET /api/notes）→ {notebooks, notes}。
  Future<({List<NotebookDto> notebooks, List<NoteDto> notes})> getNotes() => _guard(() async {
        final r = await _dio.get<Map<String, dynamic>>('/api/notes');
        final j = r.data ?? const {};
        return (
          notebooks: ((j['notebooks'] as List?) ?? const [])
              .map((e) => NotebookDto.fromJson(e as Map<String, dynamic>))
              .toList(),
          notes: ((j['notes'] as List?) ?? const [])
              .map((e) => NoteDto.fromJson(e as Map<String, dynamic>))
              .toList(),
        );
      });

  /// 增量回写（POST /api/notes/sync）。返回 applied 摘要供冲突判定。
  Future<SyncApplied> syncNotes({
    List<NoteDto> upsertNotes = const [],
    List<NotebookDto> upsertNotebooks = const [],
    List<String> deleteNoteIds = const [],
    Map<String, int> deleteNoteVersions = const {},
    List<String> deleteNotebookIds = const [],
  }) =>
      _guard(() async {
        final r = await _dio.post<Map<String, dynamic>>('/api/notes/sync', data: {
          'upsertNotes': upsertNotes.map((e) => e.toUpsertJson()).toList(),
          'upsertNotebooks': upsertNotebooks.map((e) => e.toUpsertJson()).toList(),
          'deleteNoteIds': deleteNoteIds,
          'deleteNoteVersions': deleteNoteVersions,
          'deleteNotebookIds': deleteNotebookIds,
          // 客户端标记：服务端据此记「最近一次写正文的来源」（历史版本里显示「来自 安卓端」）。
          'client': 'android',
        });
        final data = r.data;
        if (data == null || data['applied'] is! Map<String, dynamic>) {
          throw ApiFailure('同步结果不完整，已保留本机改动', statusCode: r.statusCode);
        }
        return SyncApplied.fromJson(data['applied'] as Map<String, dynamic>,
            noteVersions: (data['noteVersions'] as Map?)?.cast<String, int>() ?? const {});
      });

  /// 全文搜索（GET /api/search）。scope: all/title/body/tag。
  Future<List<SearchHit>> searchNotes(String q,
      {String scope = 'all', String? notebookId, String? tag, int limit = 50}) =>
      _guard(() async {
        final r = await _dio.get<Map<String, dynamic>>('/api/search', queryParameters: {
          'q': q,
          'scope': scope,
          if (notebookId != null && notebookId.isNotEmpty) 'notebookId': notebookId,
          if (tag != null && tag.isNotEmpty) 'tag': tag,
          'limit': limit,
        });
        final hits = ((r.data ?? const {})['hits'] as List?) ?? const [];
        return hits.map((e) => SearchHit.fromJson(e as Map<String, dynamic>)).toList();
      });

  /// 置顶/取消置顶（PUT /api/notes/{id}/pin）。元数据操作，不动 updated_at。
  Future<bool> setPinned(String noteId, bool pinned) => _guard(() async {
        final r = await _dio.put<Map<String, dynamic>>('/api/notes/$noteId/pin', data: {'pinned': pinned});
        return (r.data ?? const {})['pinned'] == true;
      });

  /// 单篇笔记「不参与 AI」开关（Round63）。
  Future<bool> setNoteAiExcluded(String noteId, bool excluded) => _guard(() async {
        final r = await _dio.put<Map<String, dynamic>>('/api/notes/$noteId/ai-excluded', data: {'excluded': excluded});
        return (r.data ?? const {})['aiExcluded'] == true;
      });

  /// 笔记本级「不参与 AI」开关（Round63）。
  Future<bool> setNotebookAiExcluded(String nbId, bool excluded) => _guard(() async {
        final r = await _dio.put<Map<String, dynamic>>('/api/notebooks/$nbId/ai-excluded', data: {'excluded': excluded});
        return (r.data ?? const {})['aiExcluded'] == true;
      });

  // ---------- 回收站（服务端权威，需联网）----------

  Future<({List<TrashItem> items, int ttlDays})> getTrash() => _guard(() async {
        final r = await _dio.get<Map<String, dynamic>>('/api/trash');
        final j = r.data ?? const {};
        return (
          items: ((j['items'] as List?) ?? const [])
              .map((e) => TrashItem.fromJson(e as Map<String, dynamic>))
              .toList(),
          ttlDays: (j['ttlDays'] as num?)?.toInt() ?? 30,
        );
      });

  Future<void> restoreTrash(String noteId) => _guard(() async {
        await _dio.post<Map<String, dynamic>>('/api/trash/$noteId/restore');
      });

  Future<void> purgeTrash(String noteId) => _guard(() async {
        await _dio.delete<Map<String, dynamic>>('/api/trash/$noteId');
      });

  Future<void> emptyTrash() => _guard(() async {
        await _dio.post<Map<String, dynamic>>('/api/trash/empty');
      });

  // ---------- 版本历史（服务端，需联网）----------

  Future<List<Revision>> getRevisions(String noteId) => _guard(() async {
        final r = await _dio.get<Map<String, dynamic>>('/api/notes/$noteId/revisions');
        final items = ((r.data ?? const {})['items'] as List?) ?? const [];
        return items.map((e) => Revision.fromJson(e as Map<String, dynamic>)).toList();
      });

  Future<RevisionDetail> getRevision(String noteId, int rid) => _guard(() async {
        final r = await _dio.get<Map<String, dynamic>>('/api/notes/$noteId/revisions/$rid');
        return RevisionDetail.fromJson(((r.data ?? const {})['revision']) as Map<String, dynamic>);
      });

  Future<NoteDto> restoreRevision(String noteId, int rid) => _guard(() async {
        final r = await _dio.post<Map<String, dynamic>>('/api/notes/$noteId/revisions/$rid/restore');
        return NoteDto.fromJson(((r.data ?? const {})['note']) as Map<String, dynamic>);
      });

  /// 附件上传（POST /api/attachments/{filename}，原始字节流）。返回服务器相对 url。
  Future<String> uploadAttachment(String filename, List<int> bytes) => _guard(() async {
        final r = await _dio.post<Map<String, dynamic>>(
          '/api/attachments/${Uri.encodeComponent(filename)}',
          // R6 审计 P2：整块字节直接作 body——旧写法逐字节切片成约 10⁷ 个流事件，
          // 10MB 图片上传可见秒级到分钟级的无谓卡顿（字节本就已整块读进内存）。
          data: bytes,
          options: Options(headers: {
            Headers.contentLengthHeader: bytes.length,
            'Content-Type': 'application/octet-stream',
          }),
        );
        final url = (r.data ?? const {})['url'] as String?;
        if (url == null) throw ApiFailure('上传响应缺少 url');
        return url;
      });

  // ---------- AI 问答（服务端 FTS 检索 + DeepSeek 流式代理；契约 main.py:4598-4770） ----------

  /// 语音转写（POST /api/ai/transcribe，原始音频字节流；Round29 A1 速记浮层用）。
  /// 未配置语音服务/限额 429 时抛 ApiFailure（detail 可读）。
  Future<String> transcribeFile(String path) => _guard(() async {
        final bytes = await File(path).readAsBytes();
        final r = await _dio.post<Map<String, dynamic>>(
          '/api/ai/transcribe',
          data: Stream.fromIterable([bytes]),
          options: Options(headers: {
            Headers.contentLengthHeader: bytes.length,
            'Content-Type': 'audio/wav',
          }),
        );
        final text = (r.data ?? const {})['text'] as String?;
        if (text == null || text.isEmpty) throw ApiFailure('转写结果为空');
        return text.trim();
      });

  /// 网页标题抓取（分享捕获的来源标题；5 秒超时，失败由调用方兜底域名）。
  Future<String> fetchPageTitle(String url) async {
    try {
      final resp = await _dio.get<String>(url,
          options: Options(responseType: ResponseType.plain, headers: {'Accept': 'text/html'}));
      final m = RegExp(r'<title[^>]*>([^<]{1,120})</title>', caseSensitive: false).firstMatch(resp.data ?? '');
      return (m?.group(1) ?? '').trim();
    } catch (_) {
      return '';
    }
  }

  /// AI 问答流（POST /api/ai/chat，SSE：sources → delta* → done/error）。
  /// 服务端在响应头回传 X-Conversation-Id（首轮提问自动新建会话），经 onConversationId 回调。
  /// 业务错误（未配 Key/限额 429/问题为空）抛 ApiFailure 且 detail 可读（红线 10）；
  /// 用户主动取消（cancelToken）上抛 DioException cancel，由调用方识别为「停止生成」。
  Future<Stream<AiEvent>> aiChat({
    required String question,
    required List<({String role, String content})> history,
    String? conversationId,
    void Function(String conversationId)? onConversationId,
    CancelToken? cancelToken,
  }) async {
    final Response<ResponseBody> r;
    try {
      r = await _dio.post<ResponseBody>(
        '/api/ai/chat',
        data: {
          'messages': [
            ...history.map((m) => {'role': m.role, 'content': m.content}),
            {'role': 'user', 'content': question},
          ],
          'modelKind': 'chat',
          'topK': 4,
          'conversationId': conversationId ?? '',
        },
        options: Options(
          responseType: ResponseType.stream,
          // SSE 长流按「块间隔」计 receiveTimeout，15s 全局死线会掐断慢速生成
          receiveTimeout: const Duration(minutes: 10),
          headers: {'Accept': 'text/event-stream'},
        ),
        cancelToken: cancelToken,
      );
    } on DioException catch (e) {
      if (CancelToken.isCancel(e)) rethrow;
      // 非 2xx：错误体可能是流（ResponseType.stream 下也走这里），读出 {detail}
      var detail = '';
      final data = e.response?.data;
      if (data is ResponseBody) {
        try {
          final body = utf8.decode(await data.stream.expand((b) => b).toList());
          final j = jsonDecode(body);
          if (j is Map && j['detail'] is String) detail = j['detail'] as String;
        } catch (_) {/* 空体/非 JSON：落到底部兜底文案 */}
      } else if (data is Map && data['detail'] is String) {
        detail = data['detail'] as String;
      }
      if (detail.isNotEmpty) {
        throw ApiFailure(detail, statusCode: e.response?.statusCode);
      }
      if (e.type == DioExceptionType.connectionTimeout || e.type == DioExceptionType.connectionError) {
        throw ApiFailure('无法连接服务器，请确认地址与简记服务状态');
      }
      throw ApiFailure('网络异常：${e.message ?? e.type.name}');
    }
    final conv = r.headers.value('X-Conversation-Id');
    if (conv != null && conv.isNotEmpty) onConversationId?.call(conv);
    final decoder = AiSseDecoder();
    Stream<AiEvent> events() async* {
      await for (final chunk in r.data!.stream) {
        for (final e in decoder.push(chunk)) {
          yield e;
        }
      }
      // 服务端正常以 \n\n 收尾；截断尾帧兜底（残帧 JSON 解析失败自然跳过）
      for (final e in decoder.flush()) {
        yield e;
      }
    }

    return events();
  }

  /// 历史会话列表（GET /api/ai/conversations，服务端限最近 20 条）。
  Future<List<AiConversationItem>> aiConversations() => _guard(() async {
        final r = await _dio.get<Map<String, dynamic>>('/api/ai/conversations');
        final items = ((r.data ?? const {})['items'] as List?) ?? const [];
        return items.map((e) => AiConversationItem.fromJson(e as Map<String, dynamic>)).toList();
      });

  /// 会话消息（GET /api/ai/conversations/{id}/messages）。
  /// items 形如 Web chat.js 消费序列：{type:'sources',noteIds} 与 {role,content,createdAt} 交替。
  Future<List<Map<String, dynamic>>> aiConversationMessages(String conversationId) => _guard(() async {
        final r = await _dio.get<Map<String, dynamic>>('/api/ai/conversations/$conversationId/messages');
        final items = ((r.data ?? const {})['items'] as List?) ?? const [];
        return items.cast<Map<String, dynamic>>();
      });

  /// 删除整个会话（DELETE /api/ai/conversations/{id}，连带消息）。
  Future<void> aiDeleteConversation(String conversationId) => _guard(() async {
        await _dio.delete<void>('/api/ai/conversations/$conversationId');
      });

  // ---------- Round44：AI 动手模式（提案制：服务端工具循环 SSE → 批准执行 → 可撤销） ----------

  /// 动手指令（POST /api/ai/agent，SSE：progress* → final / error）。
  Future<Stream<AgentEvent>> aiAgent({
    required String question,
    String noteId = '',
    CancelToken? cancelToken,
  }) async {
    final Response<ResponseBody> r;
    try {
      r = await _dio.post<ResponseBody>(
        '/api/ai/agent',
        data: {'question': question, 'noteId': noteId},
        options: Options(
          responseType: ResponseType.stream,
          receiveTimeout: const Duration(minutes: 10),
          headers: {'Accept': 'text/event-stream'},
        ),
        cancelToken: cancelToken,
      );
    } on DioException catch (e) {
      if (CancelToken.isCancel(e)) rethrow;
      var detail = '';
      final data = e.response?.data;
      if (data is ResponseBody) {
        try {
          final body = utf8.decode(await data.stream.expand((b) => b).toList());
          final j = jsonDecode(body);
          if (j is Map && j['detail'] is String) detail = j['detail'] as String;
        } catch (_) {/* 空体/非 JSON：落到底部兜底文案 */}
      } else if (data is Map && data['detail'] is String) {
        detail = data['detail'] as String;
      }
      if (detail.isNotEmpty) {
        throw ApiFailure(detail, statusCode: e.response?.statusCode);
      }
      if (e.type == DioExceptionType.connectionTimeout || e.type == DioExceptionType.connectionError) {
        throw ApiFailure('无法连接服务器，请确认地址与简记服务状态');
      }
      throw ApiFailure('网络异常：${e.message ?? e.type.name}');
    }
    final decoder = _AgentSseDecoder();
    Stream<AgentEvent> events() async* {
      // SSE 可能在中文码点中间分块，不能逐块独立解码提案或状态。
      await for (final chunk in utf8.decoder.bind(r.data!.stream)) {
        for (final e in decoder.push(chunk)) {
          yield e;
        }
      }
      for (final e in decoder.flush()) {
        yield e;
      }
    }

    return events();
  }

  /// 执行一批提案（POST /api/ai/agent/apply；服务端单事务 + 前状态日志，可整批撤销）。
  Future<({String batchId, int applied})> agentApply(List<AgentAction> actions,
          {required AgentStates expectedStates}) =>
      _guard(() async {
        final r = await _dio.post<Map<String, dynamic>>('/api/ai/agent/apply',
            data: {
              'actions': [for (final a in actions) a.toJson()],
              'expectedStates': selectedAgentStates(actions, expectedStates),
            });
        final d = r.data ?? const {};
        return (
          batchId: (d['batchId'] as String?) ?? '',
          applied: (d['applied'] as int?) ?? 0,
        );
      });

  /// 整批撤销（POST /api/ai/agent/revert；按前状态反向还原，一批只能撤一次）。
  Future<int> agentRevert(String batchId) => _guard(() async {
        final response = await _dio.post<Map<String, dynamic>>('/api/ai/agent/revert', data: {'batchId': batchId});
        return (response.data?['skipped'] as int?) ?? 0;
      });

  // ---------- 分享 / AI 助手（契约 main.py:5185-5283, 5328-5361） ----------

  /// 分享状态（GET share）→ {shared, token, expiresAt, hasPassword, views}。
  Future<Map<String, dynamic>> shareStatus(String noteId) => _guard(() async {
        final r = await _dio.get<Map<String, dynamic>>('/api/notes/$noteId/share');
        return r.data ?? const {};
      });

  /// 创建/刷新分享（POST share）→ 分享 token（永久有效；移动端不设密码/有效期，与存量行为一致）。
  Future<String> shareCreate(String noteId) => _guard(() async {
        final r = await _dio.post<Map<String, dynamic>>('/api/notes/$noteId/share');
        final token = (r.data ?? const {})['token'] as String?;
        if (token == null || token.isEmpty) throw ApiFailure('分享响应缺少 token');
        return token;
      });

  /// 撤销分享（DELETE share）。
  Future<void> shareRevoke(String noteId) => _guard(() async {
        await _dio.delete<void>('/api/notes/$noteId/share');
      });

  /// AI 摘要与标签建议（POST /api/ai/assist {noteId}）→ {summary, tags[]}。
  /// 服务端按标题+正文生成；上游失败 502 detail 可读。
  Future<({String summary, List<String> tags})> aiAssist(String noteId) => _guard(() async {
        final r = await _dio.post<Map<String, dynamic>>('/api/ai/assist', data: {'noteId': noteId});
        final j = r.data ?? const {};
        return (
          summary: (j['summary'] ?? '').toString(),
          tags: ((j['tags'] as List?) ?? const []).map((e) => e.toString()).toList(),
        );
      });

  // ---------- 设置（改密/会话/AI 配置；契约 main.py:2044-2085, 2169+, 4433+） ----------

  /// 改密（POST /api/auth/change-pass {oldPass,newPass}）。成功后凭据版本递增、
  /// 当前令牌失效 → 调用方必须强制重登录（与 Web 同语义）。
  Future<void> changePass(String oldPass, String newPass) => _guard(() async {
        await _dio.post<void>('/api/auth/change-pass', data: {'oldPass': oldPass, 'newPass': newPass});
      });

  /// 活跃会话列表（GET /api/sessions）→ [{sid,ua,ip,createdAt,lastUsedAt,current}]。
  Future<List<Map<String, dynamic>>> sessions() => _guard(() async {
        final r = await _dio.get<Map<String, dynamic>>('/api/sessions');
        return (((r.data ?? const {})['items'] as List?) ?? const []).cast<Map<String, dynamic>>();
      });

  /// 吊销指定会话（DELETE /api/sessions/{sid}）。
  Future<void> revokeSession(String sid) => _guard(() async {
        await _dio.delete<void>('/api/sessions/$sid');
      });

  /// AI 配置查看（GET /api/ai/config；Key 脱敏）。
  Future<Map<String, dynamic>> aiConfigGet() => _guard(() async {
        final r = await _dio.get<Map<String, dynamic>>('/api/ai/config');
        return r.data ?? const {};
      });

  /// AI 配置修改（PUT /api/ai/config；传 null/空 = 不改该字段，Key 空串语义=不改防误清）。
  Future<void> aiConfigPut({String? apiKey, String? model, String? baseUrl}) => _guard(() async {
        await _dio.put<void>('/api/ai/config', data: {
          if (apiKey != null && apiKey.isNotEmpty) 'apiKey': apiKey,
          if (model != null && model.isNotEmpty) 'model': model,
          if (baseUrl != null && baseUrl.isNotEmpty) 'baseUrl': baseUrl,
        });
      });

  /// 个人 AI 偏好读取（GET /api/ai/prefs，含个人 AI 指令 customInstructions）。
  Future<Map<String, dynamic>> aiPrefsGet() => _guard(() async {
        final r = await _dio.get<Map<String, dynamic>>('/api/ai/prefs');
        return r.data ?? const {};
      });

  /// 个人 AI 偏好更新（PUT /api/ai/prefs）。
  Future<Map<String, dynamic>> aiPrefsPut({String? customInstructions, bool? autoSummary, String? autoTagMode}) =>
      _guard(() async {
        final r = await _dio.put<Map<String, dynamic>>('/api/ai/prefs', data: {
          'customInstructions': ?customInstructions,
          'autoSummary': ?autoSummary,
          'autoTagMode': ?autoTagMode,
        });
        return r.data ?? const {};
      });

  /// AI 服务连通测试（POST /api/ai/test）。
  Future<Map<String, dynamic>> aiTest({
    String target = 'global',
    String? baseUrl,
    String? apiKey,
    String? model,
    String? protocol,
  }) =>
      _guard(() async {
        final r = await _dio.post<Map<String, dynamic>>('/api/ai/test', data: {
          'target': target,
          'baseUrl': ?baseUrl,
          'apiKey': ?apiKey,
          'model': ?model,
          'protocol': ?protocol,
        });
        return r.data ?? const {};
      });
}

/// AI 问答检索命中的笔记（服务端 sources 事件下发，title 供引用卡直接显示）。
class AiSource {
  const AiSource({required this.id, required this.title, required this.notebookId});

  final String id;
  final String title;
  final String notebookId;

  factory AiSource.fromJson(Map<String, dynamic> j) => AiSource(
        id: (j['id'] ?? '').toString(),
        title: (j['title'] ?? '').toString(),
        notebookId: (j['notebookId'] ?? '').toString(),
      );
}

/// 历史会话条目（GET /api/ai/conversations）。
class AiConversationItem {
  const AiConversationItem({required this.id, required this.title, required this.count, required this.updatedAt});

  final String id;
  final String title;
  final int count;
  final int updatedAt;

  factory AiConversationItem.fromJson(Map<String, dynamic> j) => AiConversationItem(
        id: (j['id'] ?? '').toString(),
        title: (j['title'] ?? '').toString(),
        count: (j['count'] as num?)?.toInt() ?? 0,
        updatedAt: (j['updatedAt'] as num?)?.toInt() ?? 0,
      );
}

/// AI SSE 事件（main.py:_ai_sse_events 协议）。
sealed class AiEvent {}

class AiSourcesEvent extends AiEvent {
  AiSourcesEvent(this.notes);

  final List<AiSource> notes;
}

class AiDeltaEvent extends AiEvent {
  AiDeltaEvent(this.text);

  final String text;
}

class AiDoneEvent extends AiEvent {}

class AiErrorEvent extends AiEvent {
  AiErrorEvent(this.message);

  final String message;
}

/// SSE 增量解码器：feed 字节块 → 完整事件列表。`\n\n` 分帧、`data:` 前缀 JSON，
/// 与 Web chat.js 的浏览器解析逐行等价；坏帧静默跳过。帧按字节缓冲，
/// 完整帧内不会再有跨块 UTF-8 码点截断问题。
class AiSseDecoder {
  final List<int> _buf = [];

  /// 喂入新字节，返回至此凑齐的完整事件（按序）。
  List<AiEvent> push(List<int> chunk) {
    _buf.addAll(chunk);
    return _drain();
  }

  /// 流自然结束后的残余冲刷（服务端漏发尾帧的兜底；截断帧 JSON 失败即跳过）。
  List<AiEvent> flush() {
    if (_buf.isEmpty) return const [];
    final events = _parseFrame(_buf);
    _buf.clear();
    return events;
  }

  List<AiEvent> _drain() {
    final events = <AiEvent>[];
    while (true) {
      final idx = _indexOfDoubleLf(_buf);
      if (idx < 0) return events;
      final frame = _buf.sublist(0, idx);
      _buf.removeRange(0, idx + 2);
      events.addAll(_parseFrame(frame));
    }
  }

  static int _indexOfDoubleLf(List<int> b) {
    for (var i = 0; i + 1 < b.length; i++) {
      if (b[i] == 10 && b[i + 1] == 10) return i;
    }
    return -1;
  }

  static List<AiEvent> _parseFrame(List<int> frame) {
    final events = <AiEvent>[];
    var lineStart = 0;
    for (var i = 0; i <= frame.length; i++) {
      if (i != frame.length && frame[i] != 10) continue;
      var line = utf8.decode(frame.sublist(lineStart, i), allowMalformed: true);
      lineStart = i + 1;
      if (line.endsWith('\r')) line = line.substring(0, line.length - 1);
      if (!line.startsWith('data:')) continue;
      final Object? j;
      try {
        j = jsonDecode(line.substring(5).trim());
      } on FormatException {
        continue;
      }
      if (j is! Map) continue;
      switch (j['type']) {
        case 'sources':
          events.add(AiSourcesEvent(
            ((j['notes'] as List?) ?? const [])
                .whereType<Map>()
                .map((n) => AiSource.fromJson(Map<String, dynamic>.from(n)))
                .toList(),
          ));
        case 'delta':
          events.add(AiDeltaEvent((j['text'] ?? '').toString()));
        case 'error':
          events.add(AiErrorEvent((j['message'] ?? 'AI 服务错误').toString()));
        case 'done':
          events.add(AiDoneEvent());
      }
    }
    return events;
  }
}


// ---------- Round44：AI 动手模式（提案制 agent）事件与模型 ----------

/// 一条操作提案（六件套之一；字段随 op 取用，服务端 apply 时重新校验归属与钳制）。
class AgentAction {
  const AgentAction({
    required this.op,
    this.noteIds = const [],
    this.add = const [],
    this.remove = const [],
    this.notebookId = '',
    this.noteId = '',
    this.title = '',
    this.content = '',
    this.text = '',
    this.tags = const [],
    this.sourceNoteIds = const [],
  });

  factory AgentAction.fromJson(Map<String, dynamic> j) => AgentAction(
        op: (j['op'] ?? '').toString(),
        noteIds: [for (final x in (j['noteIds'] as List?) ?? const []) x.toString()],
        add: [for (final x in (j['add'] as List?) ?? const []) x.toString()],
        remove: [for (final x in (j['remove'] as List?) ?? const []) x.toString()],
        notebookId: (j['notebookId'] ?? '').toString(),
        noteId: (j['noteId'] ?? '').toString(),
        title: (j['title'] ?? '').toString(),
        content: (j['content'] ?? '').toString(),
        text: (j['text'] ?? '').toString(),
        tags: [for (final x in (j['tags'] as List?) ?? const []) x.toString()],
        sourceNoteIds: [for (final x in (j['sourceNoteIds'] as List?) ?? const []) x.toString()],
      );

  final String op;
  final List<String> noteIds;
  final List<String> add;
  final List<String> remove;
  final String notebookId;
  final String noteId;
  final String title;
  final String content;
  final String text;
  final List<String> tags;
  /// create 的来源笔记（服务端校验后回传；apply 时原样带回，服务端幂等重接来源块）
  final List<String> sourceNoteIds;

  Map<String, dynamic> toJson() => {
        'op': op,
        'noteIds': noteIds,
        'add': add,
        'remove': remove,
        'notebookId': notebookId,
        'noteId': noteId,
        'title': title,
        'content': content,
        'text': text,
        'tags': tags,
        'sourceNoteIds': sourceNoteIds,
      };
}

typedef AgentStates = Map<String, Map<String, dynamic>>;

/// 只核对实际写入目标。create 的来源笔记只是引用，执行时不改动它们。
Set<String> agentTargets(Iterable<AgentAction> actions) => {
  for (final action in actions.where((a) => a.op != 'create')) ...[
    ...action.noteIds, if (action.noteId.isNotEmpty) action.noteId,
  ],
};

AgentStates selectedAgentStates(Iterable<AgentAction> actions, AgentStates states) {
  final ids = agentTargets(actions);
  if (ids.any((id) => states[id]?.isNotEmpty != true)) {
    throw ApiFailure('缺少笔记原文，请重新获取笔记后再生成提案');
  }
  return {for (final id in ids) id: states[id]!};
}

sealed class AgentEvent {
  const AgentEvent();
}

/// 一轮工具动作的进度（step 从 1 起，hits = 该轮检索命中数）。
class AgentProgressEvent extends AgentEvent {
  const AgentProgressEvent({required this.step, required this.note, this.hits = 0});
  final int step;
  final String note;
  final int hits;
}

/// 提案就绪（reply 给用户看，actions 待勾选执行）。
class AgentFinalEvent extends AgentEvent {
  const AgentFinalEvent({required this.reply, required this.actions, this.expectedStates});
  final AgentStates? expectedStates;
  final String reply;
  final List<AgentAction> actions;
}

class AgentErrorEvent extends AgentEvent {
  const AgentErrorEvent(this.message);
  final String message;
}

/// 动手 SSE 解码：帧 = data: {json}，空行分隔（progress* → final|error）。
class _AgentSseDecoder {
  String _buf = '';

  List<AgentEvent> push(String chunk) {
    _buf += chunk;
    return _drain();
  }

  List<AgentEvent> flush() => _drain();

  List<AgentEvent> _drain() {
    final out = <AgentEvent>[];
    while (true) {
      final i = _buf.indexOf('\n\n');
      if (i < 0) break;
      final frame = _buf.substring(0, i).trim();
      _buf = _buf.substring(i + 2);
      if (!frame.startsWith('data:')) continue;
      try {
        final j = jsonDecode(frame.substring(5).trim());
        if (j is! Map) continue;
        switch (j['type']) {
          case 'progress':
            out.add(AgentProgressEvent(
              step: (j['step'] as int?) ?? 0,
              note: (j['note'] ?? '').toString(),
              hits: (j['hits'] as int?) ?? 0,
            ));
          case 'final':
            out.add(AgentFinalEvent(
              reply: (j['reply'] ?? '').toString(),
              expectedStates: (j['expectedStates'] as Map?)?.cast<String, Map<String, dynamic>>(),
              actions: [
                for (final a in (j['actions'] as List?) ?? const [])
                  AgentAction.fromJson(a as Map<String, dynamic>),
              ],
            ));
          case 'error':
            out.add(AgentErrorEvent((j['message'] ?? 'AI 服务错误').toString()));
        }
      } catch (_) {/* 残帧/非 JSON：跳过 */}
    }
    return out;
  }
}
