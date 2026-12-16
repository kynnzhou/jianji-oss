/// 系统入口意图桥（Round29 A1；Round49 从 main.dart 拆出，守 300 行规则）——
/// 把系统层入口（分享面板 / 桌面组件 / 快捷设置磁贴的深链）转成 App 内导航。
library;

import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:receive_sharing_intent/receive_sharing_intent.dart';

import '../auth/auth_controller.dart';
import '../notes/editor_screen.dart';
import 'capture_intent_page.dart';
import 'quick_capture_page.dart';

/// Round29 A1：分享面板接收的载荷（text + 可选图片路径）。
class SharedPayload {
  const SharedPayload(this.text, this.imagePath);
  final String text;
  final String? imagePath;
}

class SharedPayloadNotifier extends Notifier<SharedPayload?> {
  @override
  SharedPayload? build() => null;
  void set(SharedPayload? p) => state = p;
}

final sharedPayloadProvider =
    NotifierProvider<SharedPayloadNotifier, SharedPayload?>(SharedPayloadNotifier.new);

/// Round29 A1：登录后的意图桥——
/// ① 分享面板 SEND 载荷 → 推轻捕获页；② widget/深链 jianji://quick → 推速记浮层
/// （record=1 时点开即录，见 QuickCapturePage.autoRecord）。
class IntentBridge extends ConsumerStatefulWidget {
  const IntentBridge({super.key, required this.child});

  final Widget child;

  @override
  ConsumerState<IntentBridge> createState() => _IntentBridgeState();
}

class _IntentBridgeState extends ConsumerState<IntentBridge> with WidgetsBindingObserver {
  static const _intentChannel = MethodChannel('jianji/intent');
  bool _capturing = false;
  bool _quick = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    // App 已在前台时收到新意图，原生侧会主动喊一声——不只靠 resumed 生命周期事件
    //（那是窗口焦点变化的副产物，不该依赖；两种触发发重了也无妨，消费是幂等的）。
    _intentChannel.setMethodCallHandler((call) async {
      if (call.method == 'pendingIntent') _consumeAll();
    });
    _listenShared();
    WidgetsBinding.instance.addPostFrameCallback((_) => _consumeAll());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _intentChannel.setMethodCallHandler(null);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _consumeAll();
  }

  Future<void> _listenShared() async {
    try {
      ReceiveSharingIntent.instance.getMediaStream().listen(_onShared, onError: (_) {});
      final initial = await ReceiveSharingIntent.instance.getInitialMedia();
      if (initial.isNotEmpty) _onShared(initial);
    } catch (_) {
      // 插件不可用（旧机型/热重载）不阻断主流程
    }
  }

  void _onShared(List<SharedMediaFile> items) {
    String? text;
    String? imagePath;
    for (final m in items) {
      if (text == null && m.type == SharedMediaType.text) text = m.path;
      if (imagePath == null && m.type == SharedMediaType.image) imagePath = m.path;
    }
    if (text == null && imagePath == null) return;
    ref.read(sharedPayloadProvider.notifier).set(SharedPayload(text ?? '', imagePath));
    _openCapture();
  }

  Future<void> _consumeAll() async {
    try {
      final quick = await _intentChannel.invokeMethod<bool>('consumeQuick');
      // Round49：「语音速记」磁贴的深链带 record=1——原生侧单独暂存，这里一次性取走
      final record = quick == true && (await _intentChannel.invokeMethod<bool>('consumeQuickRecord')) == true;
      if (!mounted) return;
      if (quick == true) {
        // 速记浮层已开着就保持现状：原先会先把旧浮层弹掉、又因 _quick 守卫不再开新的，
        // 结果是浮层被关掉却什么都没出现。
        if (!mounted || _quick) return;
        while (Navigator.of(context).canPop()) {
          Navigator.of(context).pop();
        }
        _openQuick(autoRecord: record);
      }
    } catch (_) {}
    try {
      // Round42：最近笔记组件条目深链——回到根后直达该笔记编辑器
      final noteId = await _intentChannel.invokeMethod<String>('consumeNote');
      if (!mounted || noteId == null || noteId.isEmpty) return;
      while (Navigator.of(context).canPop()) {
        Navigator.of(context).pop();
      }
      final auth = ref.read(authControllerProvider);
      if (auth is! AuthAuthenticated) return; // 未登录不进编辑器
      Navigator.of(context).push(MaterialPageRoute(
        builder: (_) => EditorScreen(noteId: noteId),
      ));
    } catch (_) {}
  }

  void _openCapture() {
    if (_capturing) return;
    final payload = ref.read(sharedPayloadProvider);
    if (payload == null) return;
    _capturing = true;
    Navigator.of(context)
        .push(MaterialPageRoute(
          fullscreenDialog: true,
          builder: (_) => CaptureIntentPage(sharedText: payload.text, imagePath: payload.imagePath),
        ))
        .whenComplete(() {
      _capturing = false;
      ref.read(sharedPayloadProvider.notifier).set(null);
    });
  }

  void _openQuick({bool autoRecord = false}) {
    if (_quick) return;
    _quick = true;
    Navigator.of(context)
        .push(PageRouteBuilder(
          opaque: false,
          barrierColor: Colors.black54,
          transitionDuration: const Duration(milliseconds: 280),
          reverseTransitionDuration: const Duration(milliseconds: 200),
          pageBuilder: (_, _, _) => QuickCapturePage(autoRecord: autoRecord),
          // Round33 A3：M3 Expressive 摘果——弹簧缩放入场（easeOutBack 轻回弹）
          transitionsBuilder: (_, animation, _, child) {
            final fade = CurvedAnimation(parent: animation, curve: Curves.easeOut, reverseCurve: Curves.easeOut);
            final scale = CurvedAnimation(parent: animation, curve: Curves.easeOutBack, reverseCurve: Curves.easeOut);
            return FadeTransition(
              opacity: fade,
              child: ScaleTransition(scale: Tween(begin: 0.94, end: 1.0).animate(scale), child: child),
            );
          },
        ))
        .whenComplete(() => _quick = false);
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
