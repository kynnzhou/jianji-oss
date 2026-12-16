/// Round29 A1：捕获文本纯函数（对齐 Web 端 quickCapture 的 #标签解析与标题推导语义）。
library;

/// 提取正文里的 #标签（去重，保留出现序）。# 前须行首/空白，标签不含空白与 #。
List<String> parseCaptureTags(String text) {
  final tags = <String>[];
  final re = RegExp(r'(^|\s)#([^\s#，。,、；;]+)');
  for (final m in re.allMatches(text)) {
    final t = m.group(2)!;
    if (!tags.contains(t)) tags.add(t);
  }
  return tags;
}

/// 标题推导：首行非空取首行（剥 # 与 #标签），否则取「无标题笔记」。
/// 对齐 Web deriveTitle：标题截 40 字。
String deriveCaptureTitle(String text) {
  for (final raw in text.split('\n')) {
    var line = raw.trim();
    if (line.isEmpty) continue;
    line = line.replaceFirst(RegExp(r'^#+\s*'), '');
    line = line.replaceAll(RegExp(r'#([^\s#，。,、；;]+)'), '').trim();
    if (line.isEmpty) continue;
    return line.length > 40 ? line.substring(0, 40) : line;
  }
  return '无标题笔记';
}

/// 分享文本里的首个 http(s) URL（作来源行/标题抓取用）。
String? firstUrlIn(String text) {
  final m = RegExp(r'https?://[^\s，。；、「」]+').firstMatch(text);
  return m?.group(0);
}

/// 生物锁重锁判定（纯函数；mode: 0=立即 1=1分钟 2=5分钟 3=仅冷启）。
bool shouldLockOnResume({required bool enabled, required int mode, required int hiddenElapsedMs}) {
  if (!enabled) return false;
  switch (mode) {
    case 0:
      return true;
    case 1:
      return hiddenElapsedMs >= 60 * 1000;
    case 2:
      return hiddenElapsedMs >= 5 * 60 * 1000;
    case 3:
      return false; // 仅冷启：冷启由「进入 LockGate 即锁」承担
    default:
      return false;
  }
}
