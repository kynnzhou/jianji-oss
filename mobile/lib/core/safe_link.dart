/// 正文与 AI 回复里的链接：点击前的协议白名单（2026-11 安全专项自查·低危）。
///
/// markdown_widget 默认把链接原样交给系统打开——`tel:` `sms:` `market:` 与各类应用深链
/// 一次点击即被拉起。正文可能来自分享、导入、剪藏与 AI 回复，不全是本人写的，这里只放行
/// 网页与邮件地址。规则 11：判定是纯函数（编辑器预览与 AI 对话两处共用，单测直接钉）；
/// 打开动作与界面反馈单独一层，互不掺和。
library;

import 'package:material_ui/material_ui.dart';
import 'package:markdown_widget/markdown_widget.dart';
import 'package:url_launcher/url_launcher.dart';

typedef LinkLauncher = Future<bool> Function(Uri uri);

/// 只有 http(s) 与 mailto 算「可以打开的链接」。
bool isAllowedLink(String url) {
  final lower = url.trim().toLowerCase();
  return lower.startsWith('http://') ||
      lower.startsWith('https://') ||
      lower.startsWith('mailto:');
}

/// 用系统里对应的应用（浏览器 / 邮件）打开链接。返回是否交给了系统。
Future<bool> openAllowedLink(String url, {LinkLauncher? launcher}) async {
  if (!isAllowedLink(url)) return false;
  final open = launcher ?? (uri) => launchUrl(uri, mode: LaunchMode.externalApplication);
  try {
    return await open(Uri.parse(url.trim()));
  } catch (_) {
    return false; // 地址畸形（端口非法等）：parse 或打开会抛，交给调用方给反馈
  }
}

/// 在主题配置之上接管链接点击：白名单内的交给系统打开，其余通知 [onBlocked]。
/// markdown_widget 的 `copy` 会按标签覆盖，其余配置（标题/代码块等）沿用 [base]。
MarkdownConfig safeMarkdownConfigWith(
  MarkdownConfig base, {
  VoidCallback? onBlocked,
  LinkLauncher? launcher,
}) =>
    base.copy(configs: [
      LinkConfig(
        onTap: (url) {
          if (!isAllowedLink(url)) {
            onBlocked?.call();
            return;
          }
          openAllowedLink(url, launcher: launcher);
        },
      ),
    ]);

/// 页面直接用的入口：按当前明暗取主题配置，被拦下时在当前页面给一条提示。
MarkdownConfig safeMarkdownConfig(BuildContext context, bool isDark) =>
    safeMarkdownConfigWith(
      isDark ? MarkdownConfig.darkConfig : MarkdownConfig.defaultConfig,
      onBlocked: () => showLinkBlocked(context),
    );

void showLinkBlocked(BuildContext context) {
  ScaffoldMessenger.maybeOf(context)
      ?.showSnackBar(const SnackBar(content: Text('未打开这个链接：笔记里的链接只支持网页和邮件地址')));
}
