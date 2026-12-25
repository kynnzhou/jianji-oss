import 'package:material_ui/material_ui.dart';

import '../../core/note_outline.dart';
import '../../core/theme.dart';

/// 正文第 line 行（0 起）在原文中的 UTF-16 偏移；越界则钳制到文末。
int offsetForLine(String body, int line) {
  if (line <= 0 || body.isEmpty) return 0;
  var cur = 0;
  for (var i = 0; i < line; i++) {
    final next = body.indexOf('\n', cur);
    if (next < 0) return body.length;
    cur = next + 1;
  }
  return cur;
}

/// UTF-16 偏移对应的行号（0 起）。
int lineForOffset(String body, int offset) {
  final clamped = offset.clamp(0, body.length);
  var line = 0;
  for (var i = 0; i < clamped; i++) {
    if (body.codeUnitAt(i) == 10) line++;
  }
  return line;
}

/// Round60 章节大纲底板（design/round60-android-navigation.html）：返回目标行号，取消返回 null。
Future<int?> showNoteOutlineSheet(
  BuildContext context, {
  required String body,
  required int currentLine,
}) {
  final headings = noteOutline(body);
  final currentOffset = offsetForLine(body, currentLine);
  final active = headingAt(headings, currentOffset);
  return showModalBottomSheet<int>(
    context: context,
    isScrollControlled: true,
    showDragHandle: true,
    builder: (ctx) {
      final scheme = Theme.of(ctx).colorScheme;
      return SafeArea(
        child: ConstrainedBox(
          constraints: BoxConstraints(
            maxHeight: MediaQuery.of(ctx).size.height * 0.72,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(20, 4, 20, 10),
                child: Row(
                  children: [
                    Text(
                      '章节大纲',
                      style: Theme.of(ctx).textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w700),
                    ),
                    const Spacer(),
                    if (headings.isNotEmpty)
                      Text('${headings.length} 节', style: TextStyle(color: scheme.onSurfaceVariant, fontSize: 12)),
                  ],
                ),
              ),
              if (headings.isEmpty)
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 32),
                  child: Text(
                    '正文还没有 # 标题\n在正文里用 ## 书写标题即可生成大纲',
                    textAlign: TextAlign.center,
                    style: TextStyle(color: scheme.onSurfaceVariant, height: 1.6),
                  ),
                )
              else
                Flexible(
                  child: ListView.builder(
                    shrinkWrap: true,
                    itemCount: headings.length,
                    itemBuilder: (_, i) {
                      final h = headings[i];
                      final isCurrent = active != null && active.line == h.line;
                      return InkWell(
                        onTap: () => Navigator.of(ctx).pop(h.line),
                        child: Container(
                          color: isCurrent ? scheme.primary.withValues(alpha: 0.1) : null,
                          padding: EdgeInsets.fromLTRB(20.0 + 14.0 * (h.level - 1), 12, 20, 12),
                          child: Row(
                            children: [
                              Expanded(
                                child: Text(
                                  h.text,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: TextStyle(
                                    color: isCurrent ? scheme.primary : scheme.onSurface,
                                    fontWeight: isCurrent ? FontWeight.w600 : FontWeight.w400,
                                    fontSize: 14,
                                  ),
                                ),
                              ),
                              const SizedBox(width: 12),
                              Text(
                                '${isCurrent ? '当前 · ' : ''}第 ${h.line + 1} 行',
                                style: TextStyle(
                                  color: isCurrent ? scheme.primary : scheme.onSurfaceVariant,
                                  fontSize: JianjiType.caption,
                                ),
                              ),
                            ],
                          ),
                        ),
                      );
                    },
                  ),
                ),
              const SizedBox(height: 8),
            ],
          ),
        ),
      );
    },
  );
}
