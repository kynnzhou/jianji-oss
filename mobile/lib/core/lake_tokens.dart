import 'package:material_ui/material_ui.dart';

/// 湖山：与 frontend/lake.css 共用色值，品牌蓝只用于标志。
abstract final class JianjiTokens {
  static const paper = Color(0xFFFBFCF9);
  static const elevatedDark = Color(0xFF19323F);
  static const selected = Color(0xFFDEEDEE);
  static const line = Color(0xFFE0E9E7);
  static const brandBlue = Color(0xFF105775);
  static const accent = Color(0xFF105E74);
  static const accentHover = Color(0xFF08435F);
  static const danger = Color(0xFFB53231);
  static const dangerText = danger;
  static const warn = Color(0xFF8C5413);
  static const ok = Color(0xFF20735C);
  static const lightBgPage = Color(0xFFF1F5F4);
  static const lightBgSurface = Color(0xFFFFFEFA);
  static const lightBgSub = Color(0xFFEDF3F4);
  static const lightText1 = Color(0xFF142E40);
  static const lightText2 = Color(0xFF405967);
  static const lightText3 = Color(0xFF596F7A);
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
  static const heading = TextStyle(
    fontFamily: 'serif',
    fontSize: 18,
    fontWeight: FontWeight.w700,
    height: 1.45,
    letterSpacing: .54,
  );
  static const caption = 12.0;
  static const label = TextStyle(
    fontSize: 14,
    height: 20 / 14,
    fontWeight: FontWeight.w600,
    letterSpacing: .28,
  );
  static const title = TextStyle(
    fontFamily: 'serif',
    fontSize: 20,
    height: 1.5,
    fontWeight: FontWeight.w600,
    letterSpacing: .6,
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
    letterSpacing: .4,
  );
}

extension JianjiPalette on ColorScheme {
  Color get warningInk => brightness == Brightness.light
      ? JianjiTokens.warn
      : JianjiTokens.darkWarn;
  Color get successInk =>
      brightness == Brightness.light ? JianjiTokens.ok : JianjiTokens.darkOk;
}
