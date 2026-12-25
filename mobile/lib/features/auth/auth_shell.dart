import 'package:material_ui/material_ui.dart';

import '../../core/brand_mark.dart';
import '../../core/theme.dart';

/// 登录 / 注册 / 「申请已提交」三屏共用的门面与说明条（Round68 从 login_screen.dart 拆出：
/// 那份文件贴近单文件 300 行上限，新的界面件一律放这里或 register_extras.dart）。

/// 居中的一栏（最宽 360），可滚动：手机横屏、字号放大时表单不会被裁掉。
class AuthScaffold extends StatelessWidget {
  const AuthScaffold({super.key, required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) => Scaffold(
    body: SafeArea(
      child: Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 32),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 360),
            child: child,
          ),
        ),
      ),
    ),
  );
}

/// 品牌标记 + 名称 + 标语。
class AuthHeader extends StatelessWidget {
  const AuthHeader({super.key});

  @override
  Widget build(BuildContext context) {
    return Container(
      constraints: const BoxConstraints(minHeight: 168),
      padding: const EdgeInsets.all(20),
      alignment: Alignment.bottomLeft,
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(20),
        color: JianjiTokens.darkBgPage,
        image: const DecorationImage(
          image: AssetImage('assets/lake.webp'),
          fit: BoxFit.cover,
          alignment: Alignment(0.0, -.32),
          colorFilter: ColorFilter.mode(Color(0x240B293F), BlendMode.srcATop),
        ),
      ),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(12),
          gradient: const LinearGradient(
            colors: [Color(0xF2103046), Color(0xDC103046)],
          ),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            const BrandMark(size: 32),
            const SizedBox(width: 10),
            Flexible(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '简记',
                    style: JianjiType.display.copyWith(
                      fontSize: 22,
                      color: Colors.white,
                    ),
                  ),
                  const Text(
                    '三栏笔记 · 多用户 · AI 助手',
                    style: TextStyle(fontSize: 12, color: Color(0xFFD2E4ED)),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// 登录 / 注册之间的切换 + 底部那句固定的说明。
class AuthFooter extends StatelessWidget {
  const AuthFooter({
    super.key,
    required this.switchLabel,
    required this.onSwitch,
  });

  final String switchLabel;
  final VoidCallback? onSwitch;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Column(
      children: [
        const SizedBox(height: 6),
        TextButton(onPressed: onSwitch, child: Text(switchLabel)),
        Center(
          child: Text(
            '忘记密码请联系管理员重置；登录令牌仅存本机 Keystore；内网 http 为明文连接，公网访问请部署 HTTPS',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant),
          ),
        ),
      ],
    );
  }
}

/// 提交按钮：忙时转圈、不可点。
class AuthSubmitButton extends StatelessWidget {
  const AuthSubmitButton({
    super.key,
    required this.label,
    required this.busy,
    required this.onPressed,
  });

  final String label;
  final bool busy;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) => FilledButton(
    onPressed: busy ? null : onPressed,
    child: busy
        ? const SizedBox(
            width: 20,
            height: 20,
            child: CircularProgressIndicator(
              strokeWidth: 2.2,
              color: Colors.white,
            ),
          )
        : Text(label),
  );
}

/// 表单下面那句红字。
class AuthErrorText extends StatelessWidget {
  const AuthErrorText(this.text, {super.key});

  final String text;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 10),
    child: Text(
      text,
      style: TextStyle(
        color: Theme.of(context).colorScheme.error,
        fontSize: 13,
      ),
    ),
  );
}

enum AuthBannerTone { info, warn, bad }

/// 一句说明条：注册方式提示（蓝）/ 账号在审核中（琥珀）/ 申请未通过（红）。
/// 文字是后端给的整句，一律纯文本，只有 [bold] 这几个字加粗——拼进来的内容不会被当成标记。
class AuthBanner extends StatelessWidget {
  const AuthBanner({
    super.key,
    required this.text,
    required this.icon,
    required this.tone,
    this.bold,
    this.top = 0,
  });

  final String text;
  final IconData icon;
  final AuthBannerTone tone;

  /// 要加粗的那几个字；文字里没有就不加。
  final String? bold;

  /// 上方留白（登录页里说明条紧挨着密码框，注册页里由外层统一留）。
  final double top;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final (ink, tint) = switch (tone) {
      AuthBannerTone.info => (scheme.primary, scheme.primary),
      AuthBannerTone.warn => (scheme.warningInk, scheme.warningInk),
      AuthBannerTone.bad => (scheme.error, scheme.error),
    };
    final style = TextStyle(fontSize: 13, height: 1.5, color: scheme.onSurface);
    return Padding(
      padding: EdgeInsets.only(top: top, bottom: 12),
      child: Container(
        width: double.infinity,
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: Color.alphaBlend(
            tint.withValues(alpha: tone == AuthBannerTone.warn ? 0.10 : 0.08),
            scheme.surface,
          ),
          borderRadius: BorderRadius.circular(10),
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Icon(icon, size: 16, color: ink),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Text.rich(
                TextSpan(children: boldSpans(text, bold, style)),
                style: style,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// 把 [text] 里每一处 [keyword] 加粗。只切字符串，不拼接任何标记。
List<TextSpan> boldSpans(String text, String? keyword, TextStyle style) {
  final spans = <TextSpan>[];
  if (keyword == null || keyword.isEmpty || !text.contains(keyword)) {
    return [TextSpan(text: text)];
  }
  var rest = text;
  while (true) {
    final i = rest.indexOf(keyword);
    if (i < 0) break;
    if (i > 0) spans.add(TextSpan(text: rest.substring(0, i)));
    spans.add(
      TextSpan(
        text: keyword,
        style: const TextStyle(fontWeight: FontWeight.w700),
      ),
    );
    rest = rest.substring(i + keyword.length);
  }
  if (rest.isNotEmpty) spans.add(TextSpan(text: rest));
  return spans;
}
