// 2026-12-22 飞牛商店审核整改：附件下载改为「要登录、且归本人」后的安卓端守卫。
// 1. 「是不是自己服务器上的附件」判定（令牌只发给当前服务器，绝不跟外链出去）；
// 2. 图片加载：自己服务器上的附件带 X-Auth-Token，外链不带；库默认的点击放大 / 套链接不放大照旧；
// 3. 链接分流：自己服务器上的附件交给注入的打开动作，不进系统浏览器；没注入时按普通链接处理。
// 4. 正文里相对的附件地址由渲染入口统一拼成完整地址（2026-09-30 起「$1」回引不生效的老缺陷）。
// 测试宿主需要旧界面库的 Material（Markdown 库给「外套链接的图片」包的点击组件只认它）；应用代码一律用 material_ui。
// ignore: deprecated_member_use
import 'package:flutter/material.dart' as legacy;
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/api_client.dart';
import 'package:jianji_mobile/core/attachment_url.dart';
import 'package:jianji_mobile/core/markdown_media.dart';
import 'package:jianji_mobile/core/safe_link.dart';
import 'package:markdown_widget/markdown_widget.dart';
import 'package:material_ui/material_ui.dart';

const _base = 'http://192.168.0.30:8000';
const _own = '$_base/attachments/202612/0123456789abcdef0123456789abcdef.png';

/// 与应用根部（main.dart 的 JianjiApp）同样的宿主：Markdown 库仍用旧界面库，
/// 必须套兼容桥把主题与本地化桥接过去，否则渲染节点在构建时就报缺本地化。
/// 再垫一层旧界面库的 Material：库给「外套链接的图片」自己包的点击组件要求有它（库的既有行为）。
Widget _host(Widget child) => MaterialApp(
      builder: (context, child) => MaterialUiCompatibilityBridge( // ignore: deprecated_member_use
        child: child ?? const SizedBox.shrink(),
      ),
      home: Scaffold(
        body: legacy.Material(child: SingleChildScrollView(child: child)),
      ),
    );

NetworkImage _onlyNetworkImage(WidgetTester tester) =>
    tester.widget<Image>(find.byType(Image)).image as NetworkImage;

void main() {
  group('ownAttachmentUrl', () {
    test('当前服务器上的附件地址才算', () {
      expect(ownAttachmentUrl(_own, _base).toString(), _own);
      expect(ownAttachmentUrl('  $_own  ', _base).toString(), _own);
      expect(ownAttachmentUrl(_own, '$_base/').toString(), _own, reason: '服务器地址带不带末尾斜杠都认');
    });

    test('别的服务器、路径相近、未配置服务器地址都不算', () {
      for (final bad in [
        'https://evil.example/attachments/202612/0123456789abcdef0123456789abcdef.png',
        '$_base.evil.example/attachments/202612/0123456789abcdef0123456789abcdef.png',
        '$_base/other/attachments/202612/0123456789abcdef0123456789abcdef.png',
        '$_base/attachments',
        '/attachments/202612/0123456789abcdef0123456789abcdef.png',
        'mailto:a@b.com',
        '',
      ]) {
        expect(ownAttachmentUrl(bad, _base), isNull, reason: bad);
      }
      expect(ownAttachmentUrl(_own, null), isNull);
      expect(ownAttachmentUrl(_own, ''), isNull);
      expect(ownAttachmentUrl(_own, '   '), isNull);
    });
  });

  group('imageHeadersFor', () {
    test('自己服务器上的附件带登录令牌', () {
      expect(imageHeadersFor(_own, serverBaseUrl: _base, authToken: 'tok1'), {'X-Auth-Token': 'tok1'});
    });

    test('外链图片不带；没登录不带', () {
      expect(imageHeadersFor('https://cdn.example/a.png', serverBaseUrl: _base, authToken: 'tok1'), isEmpty);
      expect(imageHeadersFor(_own, serverBaseUrl: _base), isEmpty);
      expect(imageHeadersFor(_own, serverBaseUrl: _base, authToken: '  '), isEmpty);
    });
  });

  group('safeMarkdownConfigWith 链接分流', () {
    test('自己服务器上的附件交给注入的打开动作，不进系统浏览器', () async {
      final opened = <Uri>[];
      var launches = 0;
      final cfg = safeMarkdownConfigWith(
        MarkdownConfig.defaultConfig,
        serverBaseUrl: _base,
        openAttachment: (u) async => opened.add(u),
        launcher: (_) async {
          launches++;
          return true;
        },
      );
      cfg.a.onTap!('$_base/attachments/202612/0123456789abcdef0123456789abcdef.pdf');
      cfg.a.onTap!('https://example.com/page');
      await pumpEventQueue();
      expect(opened.single.toString(), '$_base/attachments/202612/0123456789abcdef0123456789abcdef.pdf');
      expect(launches, 1, reason: '只有普通网页链接进系统浏览器');
    });

    test('没注入打开动作时按普通链接处理（不至于点了没反应）', () async {
      final launched = <String>[];
      final cfg = safeMarkdownConfigWith(
        MarkdownConfig.defaultConfig,
        serverBaseUrl: _base,
        launcher: (u) async {
          launched.add(u.toString());
          return true;
        },
      );
      cfg.a.onTap!('$_base/attachments/202612/0123456789abcdef0123456789abcdef.pdf');
      await pumpEventQueue();
      expect(launched, ['$_base/attachments/202612/0123456789abcdef0123456789abcdef.pdf']);
    });

    test('不知道服务器地址时不误判普通链接', () async {
      final opened = <Uri>[];
      final launched = <String>[];
      final cfg = safeMarkdownConfigWith(
        MarkdownConfig.defaultConfig,
        openAttachment: (u) async => opened.add(u),
        launcher: (u) async {
          launched.add(u.toString());
          return true;
        },
      );
      cfg.a.onTap!(_own);
      await pumpEventQueue();
      expect(opened, isEmpty);
      expect(launched, [_own]);
    });
  });

  group('resolveAttachmentUrls', () {
    const rel = '/attachments/202612/0123456789abcdef0123456789abcdef.png';

    test('相对的附件地址（图片、文件链接）拼成当前服务器上的完整地址', () {
      expect(resolveAttachmentUrls('![图]($rel)', _base), '![图]($_base$rel)');
      expect(resolveAttachmentUrls('[文稿]($rel) 和 ![图]($rel)', _base), '[文稿]($_base$rel) 和 ![图]($_base$rel)');
      expect(resolveAttachmentUrls('![图]($rel "标题")', _base), '![图]($_base$rel "标题")', reason: '链接标题原样保留');
      expect(resolveAttachmentUrls('![图]($rel)', '$_base/'), '![图]($_base$rel)', reason: '服务器地址带末尾斜杠不拼出双斜杠');
    });

    test('完整地址、外链、别的相对路径原样不动；重复执行结果不变', () {
      const untouched = '![图](https://cdn.example/a.png) [站内](/notes/1) [文稿]($_base$rel)';
      expect(resolveAttachmentUrls(untouched, _base), untouched);
      final once = resolveAttachmentUrls('![图]($rel)', _base);
      expect(resolveAttachmentUrls(once, _base), once);
    });

    test('没配置服务器地址时原样返回；正文里的美元符号不被当成回引', () {
      expect(resolveAttachmentUrls('![图]($rel)', null), '![图]($rel)');
      expect(resolveAttachmentUrls('![图]($rel)', '  '), '![图]($rel)');
      expect(resolveAttachmentUrls('价格 \$1 与 \$base', _base), '价格 \$1 与 \$base');
    });
  });

  group('JianjiMarkdown 图片节点', () {
    testWidgets('正文里写相对地址的图片：拼成当前服务器的完整地址并带登录令牌', (tester) async {
      // 2026-09-30 起，预览把地址拼成了字面的「服务器地址$1」（replaceAll 不认回引），图片从没加载过
      await tester.pumpWidget(_host(JianjiMarkdown(
        data: '![图](/attachments/202612/0123456789abcdef0123456789abcdef.png)',
        config: MarkdownConfig.defaultConfig,
        api: _Api(_base, 'tok1'),
      )));
      await tester.pump();
      final image = _onlyNetworkImage(tester);
      expect(image.url, _own);
      expect(image.headers, {'X-Auth-Token': 'tok1'});
    });

    testWidgets('没配置服务器地址时相对地址不做猜测（不当成网络图片去请求）', (tester) async {
      await tester.pumpWidget(_host(JianjiMarkdown(
        data: '![图](/attachments/202612/0123456789abcdef0123456789abcdef.png)',
        config: MarkdownConfig.defaultConfig,
        api: _Api('', null),
      )));
      await tester.pump();
      expect(tester.widget<Image>(find.byType(Image)).image, isA<AssetImage>());
    });

    testWidgets('自己服务器上的附件图片带登录令牌，点击放大照旧', (tester) async {
      await tester.pumpWidget(_host(JianjiMarkdown(
        data: '![图]($_own)',
        config: MarkdownConfig.defaultConfig,
        api: _Api(_base, 'tok1'),
      )));
      await tester.pump();
      final image = _onlyNetworkImage(tester);
      expect(image.url, _own);
      expect(image.headers, {'X-Auth-Token': 'tok1'});
      expect(find.byType(Hero), findsOneWidget, reason: '没套链接的图片点击应放大（库默认行为）');
      expect(find.byType(InkWell), findsOneWidget);
    });

    testWidgets('外链图片不带令牌', (tester) async {
      await tester.pumpWidget(_host(JianjiMarkdown(
        data: '![外链](https://cdn.example/a.png)',
        config: MarkdownConfig.defaultConfig,
        api: _Api(_base, 'tok1'),
      )));
      await tester.pump();
      final image = _onlyNetworkImage(tester);
      expect(image.url, 'https://cdn.example/a.png');
      expect(image.headers ?? const {}, isEmpty);
    });

    testWidgets('没登录（没有令牌）时不带头', (tester) async {
      await tester.pumpWidget(_host(JianjiMarkdown(
        data: '![图]($_own)',
        config: MarkdownConfig.defaultConfig,
        api: _Api(_base, null),
      )));
      await tester.pump();
      expect(_onlyNetworkImage(tester).headers ?? const {}, isEmpty);
    });

    testWidgets('套在链接里的图片点击归链接、不做放大（库默认行为）', (tester) async {
      await tester.pumpWidget(_host(JianjiMarkdown(
        data: '[![图]($_own)](https://example.com/page)',
        config: MarkdownConfig.defaultConfig,
        api: _Api(_base, 'tok1'),
      )));
      await tester.pump();
      expect(_onlyNetworkImage(tester).headers, {'X-Auth-Token': 'tok1'});
      expect(find.byType(Hero), findsNothing, reason: '外套链接的图片不做放大（放大包装不在），点击归链接');
    });
  });
}

/// 只提供服务器地址与令牌的测试替身（不发任何请求）。
class _Api implements JianjiApi {
  _Api(this.baseUrl, this.token);

  @override
  final String baseUrl;

  @override
  final String? token;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
