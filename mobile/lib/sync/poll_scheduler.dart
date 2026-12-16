import 'dart:async';

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../features/auth/auth_controller.dart';
import '../features/auth/providers.dart';

/// 前台轮询（Round42 PC→安卓同步盲区）：App 前台每 30s 推脏行 + 拉对账，
/// 进后台/销毁即停。安卓无 SSE 实时通道，远端（Web/他机）的变更此前只能靠
/// 手动刷新感知（用户实测 2026-10-07：两端同开一篇编辑，PC 改了安卓看不见）。
/// 未登录不碰引擎——401 会触发装配层登出清扫，轮询不得成为登出源。
class PollScheduler {
  PollScheduler(this._ref);
  final WidgetRef _ref;
  Timer? _timer;
  AppLifecycleListener? _lifecycle;

  static const _interval = Duration(seconds: 30);

  void start() {
    _lifecycle = AppLifecycleListener(
      onResume: _startTimer,
      onPause: _stopTimer,
      onDetach: _stopTimer,
    );
    _startTimer(); // 装配时本就在前台：立即起搏并先对账一次
  }

  void _startTimer() {
    _stopTimer();
    _tick();
    _timer = Timer.periodic(_interval, (_) => _tick());
  }

  void _stopTimer() {
    _timer?.cancel();
    _timer = null;
  }

  void _tick() {
    final auth = _ref.read(authControllerProvider);
    if (auth is! AuthAuthenticated) return;
    final engine = _ref.read(syncEngineProvider);
    engine.push();
    engine.pullAndReconcile();
  }

  void dispose() {
    _stopTimer();
    _lifecycle?.dispose();
  }
}
