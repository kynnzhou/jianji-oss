import 'package:material_ui/material_ui.dart';

import 'theme.dart';

/// Round41：简记品牌标 C1「一笔 K✓」的 Flutter 单一实现。
/// 几何与 tools/gen-pwa-icons.cjs / adaptive ic_launcher_foreground 同源（64 设计栅格，
/// 笔画宽 7 圆端）：竖笔(17.5,15)-(17.5,49)；对勾(28.5,32)-(36,41)-(46.5,17)。
/// 调用点：登录页顶部（login_screen）、抽屉/平板左栏头部（drawer）。
/// 改符号先改 gen-pwa-icons.cjs，再同步此处与 adaptive 向量。
class BrandMark extends StatelessWidget {
  const BrandMark({super.key, this.size = 64});

  final double size;

  @override
  Widget build(BuildContext context) => CustomPaint(size: Size.square(size), painter: _MarkPainter());
}

class _MarkPainter extends CustomPainter {
  @override
  void paint(Canvas canvas, Size size) {
    final s = size.width / 64; // 设计栅格 64×64 → 等比缩放

    canvas.drawRRect(
      RRect.fromRectAndRadius(Offset.zero & size, Radius.circular(14.4 * s)),
      Paint()..color = JianjiTokens.brandBlue,
    );

    final stroke = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 7 * s
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round
      ..color = Colors.white;
    canvas.drawLine(const Offset(17.5, 15) * s, const Offset(17.5, 49) * s, stroke);
    canvas.drawPath(
      Path()
        ..moveTo(28.5 * s, 32 * s)
        ..lineTo(36 * s, 41 * s)
        ..lineTo(46.5 * s, 17 * s),
      stroke,
    );
  }

  @override
  bool shouldRepaint(covariant _MarkPainter oldDelegate) => false;
}
