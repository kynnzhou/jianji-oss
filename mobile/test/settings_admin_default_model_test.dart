// Round51 回归①（安卓侧接线守卫）：管理员「AI 设置」页的模型输入框必须用「全员共用的默认模型」
// （aiConfigGet 的 defaultModel）回填。cfg['model'] 是本人生效模型——管理员自己配了个人服务时就是
// 个人模型名；拿它回填再随保存提交，会把个人模型名写进共享配置（2026-11-29 走查发现，Web 端同批修复）。
//
// 这里守的是「回填来源」这条接线：页面本身依赖登录态仓库（Provider 注入成本高），而回填值来自哪一行
// 源码是确定且唯一的，直接钉住源码即可。Web 端的同一条不变量由 tests/frontend/ai-default-model.test.cjs
// 在真实页面里跑「回填 → 保存提交」全流程。
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

void main() {
  test('安卓管理员 AI 设置页：模型输入框回填自 defaultModel，不是本人生效模型 model', () {
    final src = File('lib/features/settings/settings_screen.dart').readAsStringSync();
    expect(
      src,
      contains("_model.text = (cfg['defaultModel'] ?? '').toString();"),
      reason: '模型输入框必须用 defaultModel（全员共用的默认模型）回填',
    );
    expect(
      src,
      isNot(contains("_model.text = (cfg['model']")),
      reason: "cfg['model'] 是本人生效模型，用它回填会把管理员的个人模型名写进共享配置",
    );
  });
}
