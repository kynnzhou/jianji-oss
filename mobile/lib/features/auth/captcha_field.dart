import 'dart:convert';
import 'dart:typed_data';

import 'package:material_ui/material_ui.dart';

import '../../core/api_client.dart';
import '../../core/registration_policy.dart';
import '../../core/theme.dart';

/// 图片验证码（Round68）：状态与取图 + 图在左、输入框在右的那一行。
/// 网页与安卓用的是服务端同一张图（GET /api/auth/captcha，5 分钟有效、用一次作废）。

/// 验证码的状态与取图。一个登录页一份。取图有先后顺序保护：慢的那张回来得晚，不许盖掉新的一张。
class CaptchaController extends ChangeNotifier {
  CaptchaController(this._api);

  final JianjiApi _api;

  /// 人填的答案；换图时清空（旧图已经不在了，旧答案没有意义）。
  final answer = TextEditingController();

  CaptchaChallenge? _challenge;
  Uint8List? _bytes;
  bool _loading = false;
  bool _failed = false;
  int _seq = 0;
  bool _disposed = false;

  CaptchaChallenge? get challenge => _challenge;

  /// 图的字节（取图时就解码好；解码失败按「取不到」处理，界面里不抛异常）。
  Uint8List? get bytes => _bytes;

  bool get loading => _loading;

  /// 上一回取图没取到（老版本后端没有这个接口 / 网络抖动 / 响应不完整）：图位显示「点此重试」。
  bool get failed => _failed;

  /// 现在手里有能用的图。没有就不能提交——提交前会拦一句，不发注定失败的请求。
  bool get ready => _challenge != null && !_loading && !_failed;

  /// 取一张新图；原来那张立即作废（提交不了了）、已填的答案清掉。取到新图之前旧图变淡留在原位，图位不闪。
  Future<void> refresh() async {
    final seq = ++_seq;
    _challenge = null;
    _failed = false;
    _loading = true;
    answer.clear();
    _notify();
    try {
      final c = await _api.fetchCaptcha();
      if (_disposed || seq != _seq) return; // 页面已销毁，或更新的一次取图已经在路上
      final bytes = base64Decode(c.pngBase64);
      if (bytes.isEmpty) throw const FormatException('验证码图片是空的');
      _challenge = c;
      _bytes = bytes;
    } catch (_) {
      if (_disposed || seq != _seq) return;
      _failed = true;
      _challenge = null;
      _bytes = null;
    }
    _loading = false;
    _notify();
  }

  /// 作废手里的图、不取新的（换了服务器 / 离开注册页）。路上那一张回来也不认。
  void discard() {
    _seq++;
    _challenge = null;
    _bytes = null;
    _failed = false;
    _loading = false;
    if (!_disposed) answer.clear();
    _notify();
  }

  void _notify() {
    if (!_disposed) notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    answer.dispose();
    super.dispose();
  }
}

/// 问服务器现在是哪种注册方式。取不到一律 null = 维持上一版的样子（老版本后端没有这个接口 / 网络抖动），
/// 提交时听服务端的：要验证码它会回 captcha_required，界面上当场把验证码亮出来。
Future<RegistrationPolicy?> fetchRegistrationPolicy(JianjiApi api, String serverUrl) async {
  try {
    api.setBaseUrl(serverUrl);
    return await api.registrationPolicy();
  } catch (_) {
    return null;
  }
}

/// 验证码一行：图在左（点一下换一张）、输入框在右；下面「看不清？换一张」与「不区分大小写」。
class CaptchaField extends StatelessWidget {
  const CaptchaField({super.key, required this.captcha, required this.onDone});

  final CaptchaController captcha;

  /// 键盘上按「完成」= 提交表单。
  final VoidCallback onDone;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return ListenableBuilder(
      listenable: captcha,
      builder: (context, _) => Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Row(children: [
          _CaptchaImage(captcha: captcha),
          const SizedBox(width: 10),
          Expanded(
            child: TextFormField(
              controller: captcha.answer,
              autocorrect: false,
              enableSuggestions: false,
              textInputAction: TextInputAction.done,
              onFieldSubmitted: (_) => onDone(),
              maxLength: 4,
              style: const TextStyle(letterSpacing: 2),
              decoration: const InputDecoration(hintText: '验证码', counter: SizedBox.shrink()),
            ),
          ),
        ]),
        const SizedBox(height: 2),
        Row(children: [
          TextButton(
            // 图在转圈时不能再点：连点只会排队取一堆用不上的图
            onPressed: captcha.loading ? null : captcha.refresh,
            style: TextButton.styleFrom(
              padding: const EdgeInsets.symmetric(horizontal: 6),
              foregroundColor: scheme.primary,
              textStyle: const TextStyle(fontSize: 12, fontWeight: FontWeight.w500),
            ),
            child: const Text('看不清？换一张'),
          ),
          const Spacer(),
          Text('不区分大小写', style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant)),
        ]),
      ]),
    );
  }
}

class _CaptchaImage extends StatelessWidget {
  const _CaptchaImage({required this.captcha});

  final CaptchaController captcha;

  static const _size = Size(150, 50);

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final bytes = captcha.bytes;
    final Widget face;
    if (bytes != null) {
      face = Opacity(
        opacity: captcha.loading ? 0.35 : 1,
        child: Image.memory(bytes, width: _size.width, height: _size.height, fit: BoxFit.cover, gaplessPlayback: true),
      );
    } else if (captcha.failed) {
      face = Padding(
        padding: const EdgeInsets.symmetric(horizontal: 6),
        child: Text('验证码加载失败\n点此重试',
            textAlign: TextAlign.center, style: TextStyle(fontSize: JianjiType.caption, height: 1.3, color: scheme.onSurfaceVariant)),
      );
    } else {
      face = const Center(child: SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2)));
    }
    return Tooltip(
      message: '看不清就点一下换一张',
      child: Semantics(
        button: true,
        label: '验证码图片，看不清就点一下换一张',
        child: InkWell(
          borderRadius: BorderRadius.circular(8),
          onTap: captcha.loading ? null : captcha.refresh,
          child: Container(
            width: _size.width,
            height: _size.height,
            clipBehavior: Clip.antiAlias,
            decoration: BoxDecoration(
              color: Colors.white, // 验证码是白底图，深色模式下也垫白，不然四边发灰
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: scheme.onSurface.withValues(alpha: 0.12)),
            ),
            child: face,
          ),
        ),
      ),
    );
  }
}
