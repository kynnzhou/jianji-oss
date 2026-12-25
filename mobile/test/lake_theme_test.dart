import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:jianji_mobile/core/theme.dart';
import 'package:jianji_mobile/features/auth/auth_shell.dart';
import 'package:jianji_mobile/features/search/search_screen.dart';

void main() {
  for (final light in [true, false]) {
    final theme = light ? jianjiLightTheme() : jianjiDarkTheme();
    final scheme = theme.colorScheme;
    test('湖山 ${scheme.brightness.name}：正文、状态和按钮对比度', () {
      void readable(Color fg, Color bg) {
        final a = fg.computeLuminance() + .05;
        final b = bg.computeLuminance() + .05;
        expect(
          a > b ? a / b : b / a,
          greaterThanOrEqualTo(4.5),
          reason: '$fg on $bg',
        );
      }

      for (final ink in [
        scheme.primary,
        scheme.onSurface,
        scheme.onSurfaceVariant,
        scheme.successInk,
        scheme.warningInk,
        scheme.error,
      ]) {
        readable(ink, scheme.surface);
        readable(ink, scheme.surfaceContainerLow);
      }
      readable(scheme.onPrimary, scheme.primary);
      final style = theme.filledButtonTheme.style!;
      readable(
        style.foregroundColor!.resolve({})!,
        style.backgroundColor!.resolve({})!,
      );
      expect(style.minimumSize!.resolve({})!.height, greaterThanOrEqualTo(48));
      expect(JianjiInputs.bare().focusedBorder, InputBorder.none);
      expect(theme.textTheme.bodySmall!.fontSize, greaterThanOrEqualTo(12));
    });
    test('晨雾 ${scheme.brightness.name}：搜索状态和浮层使用当前主题色', () {
      expect(searchHitBadge('标题', scheme).$2, scheme.successInk);
      expect(searchHitBadge('标签', scheme).$2, scheme.warningInk);
      expect(
        theme.dialogTheme.backgroundColor,
        theme.bottomSheetTheme.modalBackgroundColor,
      );
      expect(
        theme.drawerTheme.backgroundColor,
        light ? JianjiTokens.paper : scheme.surface,
      );
      expect(theme.appBarTheme.titleTextStyle?.fontSize, 18);
      expect(JianjiType.reading.letterSpacing, .4);
    });
    testWidgets('湖山 ${scheme.brightness.name}：窄屏放大后的登录入口可达', (tester) async {
      tester.view.physicalSize = const Size(320, 520);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      var submitted = false;
      await tester.pumpWidget(
        MaterialApp(
          theme: theme,
          home: MediaQuery(
            data: MediaQueryData.fromView(tester.view)
                .copyWith(textScaler: TextScaler.linear(1.5)),
            child: AuthScaffold(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  const AuthHeader(),
                  const TextField(
                    decoration: InputDecoration(labelText: '用户名'),
                  ),
                  const TextField(decoration: InputDecoration(labelText: '密码')),
                  AuthSubmitButton(
                    label: '登录',
                    busy: false,
                    onPressed: () => submitted = true,
                  ),
                ],
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.byType(FilledButton));
      await tester.tap(find.byType(FilledButton));
      expect(submitted, isTrue);
      expect(tester.takeException(), isNull);
    });
  }
}
