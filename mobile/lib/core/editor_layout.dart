/// 已由 Scaffold 扣除键盘、工具条与定位栏后的纸面预算（dp）。
enum EditorLayout { full, compact, writing }

/// 为标题、两行元信息、可滚动标签和正文各留空间。收键盘时优先恢复
/// 完整纸面，分屏下不够高则让外层滚动，而不是永久藏掉标签。
double fullPaperHeight(double scale) => 272 + 120 * (scale - 1).clamp(0, 1);

EditorLayout editorLayout({
  required double height,
  required double scale,
  required bool keyboard,
  required bool editingHeader,
  bool editingTag = false,
}) {
  if (!keyboard || height >= fullPaperHeight(scale)) return EditorLayout.full;
  // A：标题和保存态同排。连两行正文都难放下时切 C；正在改标题时不能卸载输入框。
  if (editingTag || (!editingHeader && height < 60 + 50 * scale)) return EditorLayout.writing;
  return EditorLayout.compact;
}
