/// 正文 / AI 回复里「自己服务器上的附件」的图片处理（2026-12-22 飞牛商店审核整改）。
///
/// 服务端的附件下载从「地址即凭证」改成了「要登录、且归本人所有」。markdown_widget 默认用
/// `Image.network` 裸取图片，不带任何凭据，会 401。这里换掉库自带的图片节点：表现逐项照旧
/// （套在链接里的图片点击打开链接，其余点击放大，加载失败显示占位），只多一步——自己服务器上的
/// 附件带 X-Auth-Token 头，外链图片照旧不带。
/// 附件链接的点击分流在 safe_link.dart（不交给系统浏览器，改走应用内下载打开）。
/// 规则 11：判定是纯函数（单测直接钉）；取凭据由调用方注入。
library;

import 'package:material_ui/material_ui.dart';
import 'package:markdown_widget/markdown_widget.dart';

import 'api_client.dart';
import 'attachment_url.dart';

/// 应用内打开一个自己服务器上的附件（已带好服务器地址）。
typedef AttachmentOpener = Future<void> Function(Uri attachmentUrl);

/// 加载这张图要带的请求头：自己服务器上的附件 → 带登录令牌；其余（外链、资源图）→ 不带。
Map<String, String> imageHeadersFor(String url, {String? serverBaseUrl, String? authToken}) {
  final token = (authToken ?? '').trim();
  if (token.isEmpty || ownAttachmentUrl(url, serverBaseUrl) == null) return const {};
  return {'X-Auth-Token': token};
}

/// 换掉库自带图片节点的 Markdown 生成器：只接管 img 一项，其余沿用库默认。
MarkdownGenerator attachmentAwareGenerator(Map<String, String> Function(String url) imageHeaders) =>
    MarkdownGenerator(generators: [
      SpanNodeGeneratorWithTag(
        tag: MarkdownTag.img.name,
        generator: (e, config, visitor) =>
            JianjiImageNode(e.attributes, config, visitor, imageHeaders),
      ),
    ]);

/// 编辑器预览与 AI 回复共用的渲染入口：图片节点换成 [JianjiImageNode]。
class JianjiMarkdown extends StatelessWidget {
  const JianjiMarkdown({super.key, required this.data, required this.config, this.api});

  final String data;
  final MarkdownConfig config;
  final JianjiApi? api;

  @override
  Widget build(BuildContext context) => MarkdownBlock(
        // 相对的附件地址先拼成完整地址：编辑器预览与 AI 回复共用这一处（规则 12），
        // 拼成「当前服务器上的附件」后，下面的图片节点才会带登录令牌。
        data: resolveAttachmentUrls(data, api?.baseUrl),
        config: config,
        generator: attachmentAwareGenerator(
            (url) => imageHeadersFor(url, serverBaseUrl: api?.baseUrl, authToken: api?.token)),
      );
}

/// 与库默认 ImageNode 的表现逐项一致，只多一个「自己服务器上的附件带登录令牌」。
class JianjiImageNode extends ImageNode {
  JianjiImageNode(super.attributes, super.config, super.visitor, this.headersOf);

  final Map<String, String> Function(String url) headersOf;

  @override
  InlineSpan build() {
    double? width;
    double? height;
    final w = attributes['width'];
    final h = attributes['height'];
    if (w != null) width = double.tryParse(w);
    if (h != null) height = double.tryParse(h);
    final imageUrl = attributes['src'] ?? '';
    final alt = attributes['alt'] ?? '';
    final isNetImage = imageUrl.startsWith('http');
    final imgWidget = isNetImage
        ? Image.network(imageUrl,
            width: width,
            height: height,
            fit: BoxFit.cover,
            headers: headersOf(imageUrl),
            errorBuilder: (ctx, error, stacktrace) => buildErrorImage(imageUrl, alt, error))
        : Image.asset(imageUrl,
            width: width,
            height: height,
            fit: BoxFit.cover,
            errorBuilder: (ctx, error, stacktrace) => buildErrorImage(imageUrl, alt, error));
    // 套在链接里的图片（[![图](…)](链接)）：点击归链接，不做放大——与库默认一致
    final result = (parent != null && parent is LinkNode)
        ? imgWidget
        : Builder(
            builder: (context) => InkWell(
              onTap: () => _showImage(context, imgWidget),
              child: Hero(tag: imgWidget.hashCode, child: imgWidget),
            ),
          );
    return WidgetSpan(child: config.img.builder?.call(imageUrl, attributes) ?? result);
  }

  /// 点击放大（与库默认同一个全屏查看器）。
  void _showImage(BuildContext context, Widget child) {
    Navigator.of(context).push(PageRouteBuilder(
        opaque: false, pageBuilder: (_, _, _) => ImageViewer(child: child)));
  }
}
