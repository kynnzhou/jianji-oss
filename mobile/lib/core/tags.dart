import 'dart:convert';
import 'dart:math';

import '../data/app_database.dart';

/// 标签工具单一数据源，对齐 frontend/store.js（INLINE_TAG_RE / noteTags / tagMatches / tagHue）。

final RegExp inlineTagRe =
    RegExp(r'(?:^|[\s（(<\[{，。；！？,;!?])#([^\s#。，；！？,;!?（）()\[\]{}"“”]+)');

/// tags 列（JSON 字符串）→ 字符串列表，损坏容错（对齐后端 _tags_of：解析失败给空表，
/// 绝不抛异常拖垮整批同步，审计 M2）。全项目解码统一走这里。
List<String> decodeTags(String raw) {
  try {
    final parsed = jsonDecode(raw);
    if (parsed is List) return parsed.map((e) => e.toString()).toList();
  } on FormatException {
    // 落库的 tags 列被写坏（如旧版缺陷）时按无标签处理
  }
  return const [];
}

/// 笔记全量标签 = tags 字段 + 正文行内 #标签。
List<String> noteTagsOf(Note n) {
  final out = <String>[...decodeTags(n.tags)];
  for (final m in inlineTagRe.allMatches(n.content)) {
    final t = m.group(1);
    if (t != null && t.isNotEmpty && !out.contains(t)) out.add(t);
  }
  return out;
}

/// 标签命中：相等或为其父级（点 #工作 命中 #工作/项目）。
bool tagMatches(String noteTag, String active) =>
    noteTag == active || noteTag.startsWith('$active/');

/// 由标签名生成稳定色相（0-360），用于徽章/圆点配色。
int tagHue(String tag) {
  var h = 0;
  for (final c in tag.codeUnits) {
    h = (h * 31 + c) % 360;
  }
  return h;
}

/// HSL 色相 → ARGB int（Flutter Color 需要）。s/l 为 0-1。
int hslToArgb(double hueDeg, double s, double l, {double a = 1}) {
  final c = (1 - (2 * l - 1).abs()) * s;
  final hp = hueDeg / 60;
  final x = c * (1 - (hp % 2 - 1).abs());
  double r1 = 0, g1 = 0, b1 = 0;
  if (hp < 1) {
    r1 = c; g1 = x;
  } else if (hp < 2) {
    r1 = x; g1 = c;
  } else if (hp < 3) {
    g1 = c; b1 = x;
  } else if (hp < 4) {
    g1 = x; b1 = c;
  } else if (hp < 5) {
    r1 = x; b1 = c;
  } else {
    r1 = c; b1 = x;
  }
  final m = l - c / 2;
  int to255(double v) => ((v + m) * 255).round().clamp(0, 255);
  return (a * 255).round() << 24 | to255(r1) << 16 | to255(g1) << 8 | to255(b1);
}

int tagColor(String tag, {double s = 0.65, double l = 0.45}) =>
    hslToArgb(tagHue(tag).toDouble(), s, l);

/// 从正文首行推导标题（对齐 store.js deriveTitle），编辑器留空时用。
String deriveTitle(String content) {
  final lines = content.split('\n').map((l) => l.trim()).where((l) => l.isNotEmpty);
  final first = lines.firstWhere(
      (l) => !RegExp(r'^(```|>|---|\*\*\*|___)$').hasMatch(l),
      orElse: () => '');
  final t = first
      .replaceFirst(RegExp(r'^#{1,6}\s+'), '')
      .replaceFirst(RegExp(r'^[-*+]\s+'), '')
      .replaceFirst(RegExp(r'^>\s?'), '');
  final plain = t.replaceAll(RegExp(r'[*_`~\[\]#|()]'), '').trim();
  return plain.isEmpty ? '无标题笔记' : (plain.length > 40 ? plain.substring(0, 40) : plain);
}

int nowMs() => DateTime.now().millisecondsSinceEpoch;

String randomHexId([int bytes = 8]) {
  final r = Random.secure();
  return List.generate(bytes, (_) => r.nextInt(256).toRadixString(16).padLeft(2, '0')).join();
}
