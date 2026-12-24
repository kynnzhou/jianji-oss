import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart' show BuildContext;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../../core/registration_policy.dart';
import 'auth_repository.dart';
import 'providers.dart';

sealed class AuthState {
  const AuthState();
}

/// 启动中：正在用本地 token 恢复会话。
class AuthUnknown extends AuthState {
  const AuthUnknown();
}

class AuthUnauthenticated extends AuthState {
  const AuthUnauthenticated({this.bootError});

  /// 冷启动恢复会话失败的具体原因（非 401：网络/服务器不可达等）；
  /// 401=凭据真失效走静默清凭据，其余失败必须可见（红线 10），由登录页展示一次。
  final String? bootError;
}

class AuthBusy extends AuthState {
  const AuthBusy();
}

/// 冷启动恢复会话进行中：正在用本地令牌向服务器核对身份。
/// 与登录 / 注册进行中的 AuthBusy 分开——启动画面只在本状态（和 AuthUnknown）下显示；
/// 登录进行中登录页必须留在原地，失败时才有人接得住原因并显示出来（2026-12-24 模拟器实测：
/// 此前登录一进行就换成启动画面，登录页被销毁再重建，错误提示丢失、刚填的账号密码被清空）。
class AuthRestoring extends AuthState {
  const AuthRestoring();
}

class AuthAuthenticated extends AuthState {
  const AuthAuthenticated(this.user, this.serverUrl, {this.offlineRestored = false});

  final JianjiUser user;
  final String serverUrl;

  /// Round33 A3：断网冷启动凭缓存身份进入（/api/me 尚未复验通过）。
  /// 联网恢复时由 connectivity 监听触发 reverify() 复验；401 照旧清凭据。
  final bool offlineRestored;
}

class AuthController extends Notifier<AuthState> {
  @override
  AuthState build() {
    Future.microtask(restore);
    return const AuthUnknown();
  }

  AuthRepository get _repo => ref.read(authRepositoryProvider);

  /// 冷启动：有 token 且 /api/me 通过才进主页；401 清凭据回登录页（会话失效统一处理，同 Web api.js）。
  Future<void> restore() async {
    final token = await _repo.readToken();
    final server = await _repo.selectedServer();
    if (token == null || server == null) {
      state = const AuthUnauthenticated();
      return;
    }
    _repo.api
      ..token = token
      ..setBaseUrl(server);
    state = const AuthRestoring();
    try {
      final user = await _repo.api.me();
      // 镜像归属校验（审计 H3）：恢复会话同样可能换人，owner 不符/待补清即全清
      await _bindMirrorOwner(user.id);
      unawaited(_repo.cacheUser(user)); // Round33 A3：老用户升级路径也有离线缓存可用
      state = AuthAuthenticated(user, server);
    } on ApiFailure catch (e) {
      if (e.isUnauthenticated) {
        await _repo.clearSession();
        state = const AuthUnauthenticated();
      } else {
        // Round33 A3：连不上 ≠ 凭据失效——有缓存身份就直接进主界面（本地镜像
        // 照常读写，既有离线横幅承担可见性），联网恢复时 reverify() 自动复验；
        // 无缓存身份（老版本升级首次）维持登录页现状，bootError 展示一次。
        final cached = await _repo.readCachedUser();
        if (cached != null) {
          state = AuthAuthenticated(cached, server, offlineRestored: true);
        } else {
          state = AuthUnauthenticated(bootError: e.message);
        }
      }
    }
  }

  /// Round33 A3：联网恢复时复验离线恢复的会话。成功→更新身份并摘掉离线标记；
  /// 401=凭据真失效照旧清凭据回登录；网络仍不通→保持离线恢复态。
  Future<void> reverify() async {
    final s = state;
    if (s is! AuthAuthenticated || !s.offlineRestored) return;
    try {
      final user = await _repo.api.me();
      await _bindMirrorOwner(user.id);
      state = AuthAuthenticated(user, s.serverUrl);
    } on ApiFailure catch (e) {
      if (e.isUnauthenticated) {
        await _repo.clearSession();
        state = const AuthUnauthenticated();
      }
    } catch (_) {
      // 非 ApiFailure 意外：保持离线恢复态，下次联网再验
    }
  }

  /// 把本地镜像绑定到该账号（审计 H3）：失败不阻断登录，但记录可见。
  Future<void> _bindMirrorOwner(String userId) async {
    try {
      await ref.read(syncEngineProvider).bindAccount(userId);
    } catch (e) {
      debugPrint('镜像归属绑定失败（下次登录重试补做）：$e');
    }
  }

  /// 登录；成功返回 null，被拒返回原因（[ApiFailure.code] 区分「审核中 / 未通过」等，Round68）。
  Future<ApiFailure?> login({required String serverUrl, required String name, required String password}) async {
    state = const AuthBusy();
    try {
      _repo.api.setBaseUrl(serverUrl);
      final r = await _repo.api.login(name, password);
      await _repo.saveSession(token: r.token, serverUrl: serverUrl.trim(), user: r.user);
      await _bindMirrorOwner(r.user.id);
      state = AuthAuthenticated(r.user, serverUrl.trim());
      return null;
    } on ApiFailure catch (e) {
      state = const AuthUnauthenticated();
      return e;
    } catch (e) {
      // 兜底：坏地址等非 Dio 异常（FormatException/ArgumentError/存储失败）也转可见文案，
      // 不外抛——1.0.19 实测外抛会让 _submit 的 _busy 永不复位、按钮无限转圈零提示
      state = const AuthUnauthenticated();
      return ApiFailure('登录失败：$e');
    }
  }

  /// 注册新账号。返回 outcome：success = 已建号并登录；pending = 「需管理员审核」那档，申请已提交、没建号；
  /// failed = 被拒（failure 带原因与错误码）。带不带验证码 / 申请说明由调用方按 RegisterFormSpec 决定。
  Future<({RegisterOutcome outcome, ApiFailure? failure})> register({
    required String serverUrl,
    required String name,
    required String password,
    String inviteToken = '',
    String captchaId = '',
    String captchaAnswer = '',
    String note = '',
  }) async {
    state = const AuthBusy();
    try {
      _repo.api.setBaseUrl(serverUrl);
      await _repo.api.register(
        name: name,
        password: password,
        inviteToken: inviteToken,
        captchaId: captchaId,
        captchaAnswer: captchaAnswer,
        note: note,
      );
    } on ApiFailure catch (e) {
      state = const AuthUnauthenticated();
      final pending = isRegisterPending(e.code);
      return (outcome: pending ? RegisterOutcome.pending : RegisterOutcome.failed, failure: e);
    } catch (e) {
      state = const AuthUnauthenticated();
      return (outcome: RegisterOutcome.failed, failure: ApiFailure('注册失败：$e'));
    }
    final failed = await login(serverUrl: serverUrl, name: name, password: password);
    return (outcome: failed == null ? RegisterOutcome.success : RegisterOutcome.failed, failure: failed);
  }

  /// 会话在运行中失效（401）：只清凭据回登录页，本地镜像保留——
  /// 同一用户重新登录后 pullAndReconcile 会按服务端清单对账。
  Future<void> forceSignOut() async {
    await _repo.clearSession();
    state = const AuthUnauthenticated();
  }

  Future<void> logout() async {
    try {
      await _repo.api.logout();
    } on ApiFailure {
      // 服务器不可达也要完成本机登出；会话由服务端超时兜底
    }
    // R6 审计 P1：清库前先尽力把未推送改动推上去（对齐 Web 登出「先等落盘最多 5 秒」
    // 语义）——失败/离线不阻断登出，剩余未推送项由登出确认弹窗如实告知会丢失。
    try {
      await ref.read(syncEngineProvider).push();
    } catch (_) {
      // 尽力而为：push 内部已接住 ApiFailure/意外异常，这里只兜装配层意外
    }
    // 清空本机镜像库：共用设备上 A 登出后，B 登录（或离线期间）不应看到 A 的笔记——
    // 对齐 Web 端登出清扫语义（2026-09-30 审计 M2）。清库失败不阻断登出，但必须
    // 记录并留补做标记（审计 H3）：下次登录 bindAccount 按 owner/pending_wipe 统一清。
    try {
      await ref.read(syncEngineProvider).clearMirror();
    } catch (e) {
      debugPrint('登出清镜像失败，已记补做标记待下次登录处理：$e');
      try {
        await ref.read(syncEngineProvider).markPendingWipe();
      } catch (_) {
        // 标记也写不进：owner 校验在换账号登录时仍是最后防线
      }
    }
    await _repo.clearSession();
    state = const AuthUnauthenticated();
  }
}

final authRepositoryProvider = Provider<AuthRepository>((ref) => AuthRepository());

/// 页面里直接取全局共享的 API 实例（当前服务器地址 + 登录令牌）。
/// 正文预览 / AI 回复渲染 Markdown 时用它：自己服务器上的附件要带令牌加载。
JianjiApi apiOf(BuildContext context) =>
    ProviderScope.containerOf(context, listen: false).read(authRepositoryProvider).api;

final authControllerProvider =
    NotifierProvider<AuthController, AuthState>(AuthController.new);
