import 'package:material_ui/material_ui.dart';

/// 湖山：与 frontend/lake.css 共用色值，品牌蓝只用于标志。
abstract final class JianjiTokens {
  static const brandBlue = Color(0xFF0071E3);
  static const accent = Color(0xFF0F607C);
  static const accentHover = Color(0xFF08435F);
  static const danger = Color(0xFFB53231);
  static const dangerText = danger;
  static const warn = Color(0xFF8C5413);
  static const ok = Color(0xFF20735C);
  static const lightBgPage = Color(0xFFF1F5F5);
  static const lightBgSurface = Color(0xFFFFFEFA);
  static const lightBgSub = Color(0xFFEDF3F4);
  static const lightText1 = Color(0xFF142E40);
  static const lightText2 = Color(0xFF344E5C);
  static const lightText3 = Color(0xFF536976);
  static const darkAccent = Color(0xFF91D4E8);
  static const darkBgPage = Color(0xFF0E202B);
  static const darkBgSurface = Color(0xFF142935);
  static const darkBgSub = Color(0xFF1B3443);
  static const darkText1 = Color(0xFFF2ECE0);
  static const darkText2 = Color(0xFFCEDEEB);
  static const darkText3 = Color(0xFFACC1CC);
  static const darkDanger = Color(0xFFFF9C94);
  static const darkOk = Color(0xFF79D6B2);
  static const darkWarn = Color(0xFFEFBA76);
}

abstract final class JianjiType {
  static const caption = 12.0;
  static const label = TextStyle(
    fontSize: 14,
    height: 20 / 14,
    fontWeight: FontWeight.w600,
    letterSpacing: .14,
  );
  static const title = TextStyle(
    fontSize: 20,
    height: 1.5,
    fontWeight: FontWeight.w600,
    letterSpacing: .2,
  );
  static const display = TextStyle(
    fontFamily: 'serif',
    fontSize: 26,
    height: 1.38,
    fontWeight: FontWeight.w700,
    letterSpacing: .65,
  );
  static const reading = TextStyle(
    fontSize: 16,
    height: 1.875,
    letterSpacing: .24,
  );
}

extension JianjiPalette on ColorScheme {
  Color get warningInk => brightness == Brightness.light
      ? JianjiTokens.warn
      : JianjiTokens.darkWarn;
  Color get successInk =>
      brightness == Brightness.light ? JianjiTokens.ok : JianjiTokens.darkOk;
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
  }) => InputDecoration(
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
  final action = light ? const Color(0xFF105775) : const Color(0xFF256783);
  final ink = light ? JianjiTokens.lightText1 : JianjiTokens.darkText1;
  final accent = light ? JianjiTokens.accent : JianjiTokens.darkAccent;
  final selection = light ? const Color(0xFFE1EEF1) : const Color(0xFF234150);
  final surface = light
      ? JianjiTokens.lightBgSurface
      : JianjiTokens.darkBgSurface;
  final scheme = ColorScheme.fromSeed(seedColor: accent, brightness: brightness)
      .copyWith(
        primary: accent,
        onPrimary: light ? Colors.white : JianjiTokens.darkBgPage,
        primaryContainer: selection,
        onPrimaryContainer: ink,
        secondary: accent,
        onSecondary: light ? Colors.white : JianjiTokens.darkBgPage,
        secondaryContainer: selection,
        onSecondaryContainer: ink,
        error: light ? JianjiTokens.danger : JianjiTokens.darkDanger,
        onError: light ? Colors.white : JianjiTokens.darkBgPage,
        surface: surface,
        surfaceTint: Colors.transparent,
        onSurface: ink,
        surfaceContainerLowest: surface,
        surfaceContainerLow: light
            ? JianjiTokens.lightBgPage
            : JianjiTokens.darkBgPage,
        surfaceContainer: light
            ? JianjiTokens.lightBgSub
            : JianjiTokens.darkBgSub,
        surfaceContainerHigh: selection,
        surfaceContainerHighest: selection,
        onSurfaceVariant: light
            ? JianjiTokens.lightText2
            : JianjiTokens.darkText2,
        outline: light ? JianjiTokens.lightText3 : JianjiTokens.darkText3,
        outlineVariant: light
            ? const Color(0xFFDCE5E7)
            : const Color(0xFF2C4655),
      );
  final base = ThemeData(
    useMaterial3: true,
    colorScheme: scheme,
    scaffoldBackgroundColor: scheme.surfaceContainerLow,
  );
  final control = RoundedRectangleBorder(
    borderRadius: BorderRadius.circular(8),
  );
  final card = RoundedRectangleBorder(borderRadius: BorderRadius.circular(12));
  final input = OutlineInputBorder(
    borderRadius: BorderRadius.circular(8),
    borderSide: BorderSide(
      color: light ? const Color(0xFFBDCDD3) : const Color(0xFF496776),
    ),
  );
  final type = base.textTheme
      .apply(bodyColor: ink, displayColor: ink)
      .copyWith(
        titleLarge: JianjiType.title.copyWith(color: ink),
        titleMedium: TextStyle(
          fontSize: 16,
          height: 1.5,
          fontWeight: FontWeight.w600,
          color: ink,
          letterSpacing: .16,
        ),
        bodyLarge: TextStyle(
          fontSize: 16,
          height: 1.5,
          letterSpacing: 0,
          color: ink,
        ),
        bodyMedium: TextStyle(
          fontSize: 14,
          height: 22 / 14,
          letterSpacing: 0,
          color: ink,
        ),
        bodySmall: TextStyle(
          fontSize: JianjiType.caption,
          height: 1.5,
          letterSpacing: 0,
          color: scheme.onSurfaceVariant,
        ),
        labelLarge: JianjiType.label.copyWith(color: ink),
      );
  return base.copyWith(
    textTheme: type,
    iconTheme: IconThemeData(color: scheme.onSurfaceVariant, size: 22),
    appBarTheme: AppBarThemeData(
      backgroundColor: scheme.surfaceContainerLow,
      foregroundColor: ink,
      titleTextStyle: type.titleLarge,
      elevation: 0,
      scrolledUnderElevation: 0,
      centerTitle: false,
    ),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: surface,
      indicatorColor: selection,
      elevation: 0,
      labelTextStyle: WidgetStatePropertyAll(type.bodySmall),
    ),
    navigationRailTheme: NavigationRailThemeData(
      backgroundColor: surface,
      indicatorColor: selection,
    ),
    cardTheme: CardThemeData(
      color: surface,
      elevation: 0,
      shape: card.copyWith(side: BorderSide(color: scheme.outlineVariant)),
    ),
    listTileTheme: ListTileThemeData(
      titleTextStyle: type.titleMedium,
      subtitleTextStyle: type.bodyMedium?.copyWith(
        color: scheme.onSurfaceVariant,
      ),
      selectedTileColor: selection,
      selectedColor: accent,
      iconColor: scheme.onSurfaceVariant,
    ),
    chipTheme: ChipThemeData(
      backgroundColor: surface,
      selectedColor: selection,
      labelStyle: type.bodySmall,
      side: BorderSide(color: scheme.outlineVariant),
      shape: control,
    ),
    dialogTheme: DialogThemeData(
      backgroundColor: surface,
      titleTextStyle: type.titleLarge,
      contentTextStyle: type.bodyMedium,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(18)),
      elevation: 8,
    ),
    bottomSheetTheme: BottomSheetThemeData(
      backgroundColor: surface,
      modalBackgroundColor: surface,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: surface,
      border: input,
      enabledBorder: input,
      focusedBorder: input.copyWith(
        borderSide: BorderSide(color: accent, width: 1.5),
      ),
      errorBorder: input.copyWith(borderSide: BorderSide(color: scheme.error)),
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
    ),
    floatingActionButtonTheme: FloatingActionButtonThemeData(
      backgroundColor: action,
      foregroundColor: Colors.white,
      shape: card,
      elevation: 3,
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        minimumSize: const Size(64, 48),
        backgroundColor: action,
        foregroundColor: Colors.white,
        shape: control,
        textStyle: JianjiType.label,
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: TextButton.styleFrom(
        minimumSize: const Size(48, 48),
        foregroundColor: accent,
        shape: control,
        textStyle: JianjiType.label,
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        minimumSize: const Size(64, 48),
        shape: control,
        textStyle: JianjiType.label,
      ),
    ),
    snackBarTheme: SnackBarThemeData(
      behavior: SnackBarBehavior.floating,
      shape: card,
    ),
  );
}
