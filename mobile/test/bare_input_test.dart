import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/theme.dart';

/// 写作面输入框「三态无边框」守卫（规则 12 收口不变量）：
/// 全局主题的 focusedBorder 是表单件专属；JianjiInputs.bare 必须把
/// border/enabledBorder/focusedBorder 全部钉死在 InputBorder.none、
/// 填充透明，否则搜索/标签行/速记/剪藏/编辑器任一处聚焦就会再冒蓝框。
void main() {
  test('bare() 三态边框全 none 且填充透明', () {
    final d = JianjiInputs.bare(hintText: 'x');
    expect(d.border, InputBorder.none);
    expect(d.enabledBorder, InputBorder.none);
    expect(d.focusedBorder, InputBorder.none);
    expect(d.filled, isTrue);
    expect(d.fillColor, Colors.transparent);
  });

  test('bare() 默认 collapsed、可按需展开排版', () {
    expect(JianjiInputs.bare().isCollapsed, isTrue);
    final padded = JianjiInputs.bare(isCollapsed: false, contentPadding: const EdgeInsets.all(12));
    expect(padded.isCollapsed, isFalse);
    expect(padded.contentPadding, const EdgeInsets.all(12));
  });

  testWidgets('bare() 在全局主题下聚焦仍不产生描边', (tester) async {
    var focused = false;
    final focus = FocusNode();
    await tester.pumpWidget(MaterialApp(
      theme: jianjiLightTheme(),
      home: Scaffold(
        body: TextField(
          focusNode: focus,
          onChanged: (_) => focused = true,
          decoration: JianjiInputs.bare(hintText: '搜索'),
        ),
      ),
    ));
    await tester.tap(find.byType(TextField));
    await tester.pumpAndSettle();
    expect(focus.hasFocus, isTrue);
    final decorator = tester.widget<InputDecorator>(find.byType(InputDecorator));
    // 主题 focusedBorder 是 primary 1.5px；bare 必须盖住它
    expect(decorator.decoration.border, InputBorder.none);
    expect(decorator.decoration.focusedBorder, InputBorder.none);
    expect(decorator.decoration.enabledBorder, InputBorder.none);
    expect(focused, isFalse); // onChanged 不该被 tap 触发
  });
}
