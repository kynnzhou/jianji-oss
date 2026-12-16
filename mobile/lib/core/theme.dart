import 'package:material_ui/material_ui.dart';

/// 令牌镜像 frontend/theme.css（亮色）与 frontend/dark.css（暗色）。
/// oklch 值已按标准公式换算为 sRGB 十六进制（2026-09-29），改令牌先改 CSS 再同步这里。
abstract final class JianjiTokens {
  static const accent = Color(0xFF0071E3);
  static const accentHover = Color(0xFF0077ED);
  static const danger = Color(0xFFFF3B30);
  /// 错误文案用红（浅底 4.5:1 达标；#FF3B30 只有 3.3:1，Round27 v3 探测器实测修正）
  static const dangerText = Color(0xFFD70015);
  static const warn = Color(0xFFB45309);
  static const ok = Color(0xFF34C759);

  static const lightBgPage = Color(0xFFF8F6F3);
  static const lightBgSurface = Color(0xFFFFFFFF);
  static const lightBgSub = Color(0xFFF2F0ED);
  static const lightText1 = Color(0xFF201F1D);
  static const lightText2 = Color(0xFF6A655F);
  static const lightText3 = Color(0xFF6F6B65);

  static const darkAccent = Color(0xFF0A84FF);
  static const darkBgPage = Color(0xFF121110);
  static const darkBgSurface = Color(0xFF1A1917);
  static const darkBgSub = Color(0xFF292725);
  static const darkText1 = Color(0xFFF6F5F3);
  static const darkText2 = Color(0xFF9B9891);
  static const darkText3 = Color(0xFF95928B);
  static const darkDanger = Color(0xFFFF453A);
  static const darkOk = Color(0xFF30D158);
}

/// 写作面/阅读面输入框基座：三态边框显式 none + 透明填充，断掉全局主题
/// 聚焦描边（表单件专属）对非表单输入的污染；焦点表达=光标本身。
/// 调用处：编辑器标题/正文、搜索框、标签行、速记浮层、剪藏正文（614bd53 起收口）。
abstract final class JianjiInputs {
  static InputDecoration bare({
    String? hintText,
    TextStyle? hintStyle,
    bool isCollapsed = true,
    EdgeInsetsGeometry? contentPadding,
  }) =>
      InputDecoration(
        hintText: hintText,
        hintStyle: hintStyle,
        isCollapsed: isCollapsed,
        contentPadding: contentPadding,
        filled: true,
        fillColor: Colors.transparent,
        border: InputBorder.none,
        enabledBorder: InputBorder.none,
        focusedBorder: InputBorder.none,
      );
}

ThemeData jianjiLightTheme() => _jianjiTheme(Brightness.light);
ThemeData jianjiDarkTheme() => _jianjiTheme(Brightness.dark);

ThemeData _jianjiTheme(Brightness brightness) {
  final light = brightness == Brightness.light;
  final scheme = ColorScheme(
    brightness: brightness,
    primary: light ? JianjiTokens.accent : JianjiTokens.darkAccent,
    onPrimary: Colors.white,
    secondary: light ? JianjiTokens.accent : JianjiTokens.darkAccent,
    onSecondary: Colors.white,
    error: light ? JianjiTokens.danger : JianjiTokens.darkDanger,
    onError: Colors.white,
    surface: light ? JianjiTokens.lightBgSurface : JianjiTokens.darkBgSurface,
    onSurface: light ? JianjiTokens.lightText1 : JianjiTokens.darkText1,
    surfaceContainerLowest: light ? JianjiTokens.lightBgSurface : JianjiTokens.darkBgSurface,
    surfaceContainerLow: light ? JianjiTokens.lightBgPage : JianjiTokens.darkBgPage,
    surfaceContainer: light ? JianjiTokens.lightBgSub : JianjiTokens.darkBgSub,
    onSurfaceVariant: light ? JianjiTokens.lightText2 : JianjiTokens.darkText2,
    outline: light ? JianjiTokens.lightText3 : JianjiTokens.darkText3,
    outlineVariant: Colors.transparent,
  );
  final base = ThemeData(useMaterial3: true, colorScheme: scheme, scaffoldBackgroundColor: scheme.surfaceContainerLow);
  return base.copyWith(
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: scheme.surfaceContainer,
      border: OutlineInputBorder(borderRadius: BorderRadius.circular(10), borderSide: BorderSide.none),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(10),
        borderSide: BorderSide(color: light ? const Color(0x14000000) : const Color(0x29FFFFFF)),
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(10),
        borderSide: BorderSide(color: scheme.primary, width: 1.5),
      ),
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        minimumSize: const Size.fromHeight(48),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
        textStyle: const TextStyle(fontWeight: FontWeight.w600, fontSize: 15),
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: TextButton.styleFrom(foregroundColor: scheme.primary),
    ),
    snackBarTheme: const SnackBarThemeData(behavior: SnackBarBehavior.floating),
  );
}
