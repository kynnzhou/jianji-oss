import 'package:material_ui/material_ui.dart';

import 'lake_tokens.dart';
export 'lake_tokens.dart';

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
  final action = light ? JianjiTokens.brandBlue : const Color(0xFF256783);
  final ink = light ? JianjiTokens.lightText1 : JianjiTokens.darkText1;
  final accent = light ? JianjiTokens.accent : JianjiTokens.darkAccent;
  final selection = light ? JianjiTokens.selected : const Color(0xFF234150);
  final surface = light
      ? JianjiTokens.lightBgSurface
      : JianjiTokens.darkBgSurface;
  final paper = light ? JianjiTokens.paper : surface;
  final elevated = light ? surface : JianjiTokens.elevatedDark;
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
        outlineVariant: light ? JianjiTokens.line : const Color(0xFF2C4655),
      );
  final base = ThemeData(
    useMaterial3: true,
    colorScheme: scheme,
    scaffoldBackgroundColor: scheme.surfaceContainerLow,
  );
  final control = RoundedRectangleBorder(
    borderRadius: BorderRadius.circular(10),
  );
  final card = RoundedRectangleBorder(borderRadius: BorderRadius.circular(14));
  final input = OutlineInputBorder(
    borderRadius: BorderRadius.circular(10),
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
          letterSpacing: .16,
          color: ink,
        ),
        bodyMedium: TextStyle(
          fontSize: 14,
          height: 22 / 14,
          letterSpacing: .16,
          color: ink,
        ),
        bodySmall: TextStyle(
          fontSize: JianjiType.caption,
          height: 1.5,
          letterSpacing: .16,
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
      titleTextStyle: JianjiType.heading.copyWith(color: ink),
      elevation: 0,
      scrolledUnderElevation: 0,
      centerTitle: false,
    ),
    drawerTheme: DrawerThemeData(backgroundColor: paper, elevation: 0),
    dividerTheme: DividerThemeData(color: scheme.outlineVariant, thickness: 1),
    popupMenuTheme: PopupMenuThemeData(
      color: elevated,
      shape: card,
      elevation: 3,
      textStyle: type.bodyMedium,
    ),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: paper,
      indicatorColor: selection,
      elevation: 0,
      labelTextStyle: WidgetStatePropertyAll(type.bodySmall),
    ),
    navigationRailTheme: NavigationRailThemeData(
      backgroundColor: paper,
      indicatorColor: selection,
    ),
    cardTheme: CardThemeData(
      color: surface,
      elevation: 0,
      shape: card.copyWith(side: BorderSide(color: scheme.outlineVariant)),
    ),
    listTileTheme: ListTileThemeData(
      shape: control,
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
      backgroundColor: elevated,
      titleTextStyle: type.titleLarge,
      contentTextStyle: type.bodyMedium,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
      elevation: 8,
    ),
    bottomSheetTheme: BottomSheetThemeData(
      backgroundColor: elevated,
      modalBackgroundColor: elevated,
      dragHandleColor: scheme.outlineVariant,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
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
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(19)),
      elevation: 2,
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
