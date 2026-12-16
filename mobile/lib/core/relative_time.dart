/// 相对时间文案（Web relativeTime 的移动端镜像；元信息行/会话列表共用）。
String relativeTime(int ms) {
  if (ms <= 0) return '';
  final diff = DateTime.now().millisecondsSinceEpoch - ms;
  if (diff < 60_000) return '刚刚';
  if (diff < 3_600_000) return '${diff ~/ 60_000} 分钟前';
  if (diff < 86_400_000) return '${diff ~/ 3_600_000} 小时前';
  if (diff < 7 * 86_400_000) return '${diff ~/ 86_400_000} 天前';
  final d = DateTime.fromMillisecondsSinceEpoch(ms);
  String two(int v) => v.toString().padLeft(2, '0');
  return '${d.year}-${two(d.month)}-${two(d.day)}';
}
