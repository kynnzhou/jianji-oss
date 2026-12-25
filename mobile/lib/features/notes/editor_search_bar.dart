import 'package:flutter/scheduler.dart';
import 'package:material_ui/material_ui.dart';

import '../../core/note_search_navigation.dart';
import 'editor_outline_sheet.dart';
import 'editor_text_controller.dart';

export 'editor_text_controller.dart';

/// Round60 章节大纲与正文搜索定位控制器（编辑态与预览态共用）。
class EditorNavController extends ChangeNotifier {
  EditorNavController(this.content) {
    content.addListener(_onContentChanged);
  }

  // 定位只改变高亮，不切换控制器；插入、撤销与输入法始终使用同一选区。
  final SearchHighlightController content;
  final ScrollController scroll = ScrollController();

  NoteSearchNavigation? _nav;
  int? _selectedLine;
  String _lastBody = '';
  String _lastTitle = '';
  List<String> _lastTags = const [];

  NoteSearchNavigation? get nav => _nav;
  int? get selectedLine => _selectedLine;
  bool get hasNav => _nav != null;

  void initFromSearch(String? query, String? scope, {required String body, required String title, required List<String> tags}) {
    _lastBody = body;
    _lastTitle = title;
    _lastTags = List<String>.from(tags);
    if (query == null || query.trim().isEmpty) return;
    _nav = NoteSearchNavigation(query: query.trim(), scope: scope ?? 'all', body: body, title: title, tags: tags);
    // 初次定位可以先收到命中原文。已有相同正文时不要重置选区和输入法组合区。
    if (content.text != body) content.text = body;
    content.setSearch(query, scope);
    _scrollToCurrent(body);
    notifyListeners();
  }

  void _onContentChanged() {
    final body = content.text;
    if (body == _lastBody) return;
    _lastBody = body;
    if (_nav == null) return;
    _nav = _nav!.refresh(body: body, title: _lastTitle, tags: _lastTags);
    notifyListeners();
  }

  void step(int delta) {
    if (_nav == null) return;
    _selectedLine = null;
    _nav = _nav!.step(delta);
    _scrollToCurrent(content.text);
    notifyListeners();
  }

  void returnToHit() {
    if (_nav == null || !_nav!.canReturn) return;
    _selectedLine = null;
    _nav = _nav!.returnToHit();
    _scrollToCurrent(content.text);
    notifyListeners();
  }

  void jumpToLine(int line) {
    _selectedLine = line;
    if (_nav != null && _nav!.current != null) {
      _nav = _nav!.leaveHit();
    }
    final body = content.text;
    final off = offsetForLine(body, line);
    _animateToChar(body, off);
    notifyListeners();
  }

  void clear() {
    _nav = null;
    _selectedLine = null;
    content.setSearch(null, null);
    notifyListeners();
  }

  void _scrollToCurrent(String body) {
    final hit = _nav?.current;
    final off = (hit != null && hit.field == HitField.body) ? hit.start : 0;
    _animateToChar(body, off);
  }

  void _animateToChar(String body, int charOffset) {
    SchedulerBinding.instance.addPostFrameCallback((_) {
      if (!scroll.hasClients) return;
      final target = scrollOffsetForChar(body, charOffset, scroll.position.maxScrollExtent);
      scroll.animateTo(target, duration: const Duration(milliseconds: 160), curve: Curves.easeOut);
    });
  }

  @override
  void dispose() {
    content.removeListener(_onContentChanged);
    scroll.dispose();
    super.dispose();
  }
}

/// 按字符偏移估算目标滚动位置（兼容编辑与预览两种视图）。
double scrollOffsetForChar(String body, int charOffset, double maxScrollExtent) {
  if (maxScrollExtent <= 0 || body.isEmpty) return 0;
  final ratio = (charOffset / body.length).clamp(0.0, 1.0);
  return (ratio * maxScrollExtent).clamp(0.0, maxScrollExtent);
}

/// Round60 正文搜索定位条（design/round60-android-navigation.html）。
class EditorSearchNavBar extends StatelessWidget {
  const EditorSearchNavBar({
    super.key,
    required this.nav,
    required this.onPrev,
    required this.onNext,
    required this.onReturn,
    required this.onClear,
  });

  static Widget forController(EditorNavController controller) => ListenableBuilder(
    listenable: controller,
    builder: (_, _) => controller.hasNav
        ? EditorSearchNavBar(
            nav: controller.nav!,
            onPrev: () => controller.step(-1),
            onNext: () => controller.step(1),
            onReturn: controller.returnToHit,
            onClear: controller.clear,
          )
        : const SizedBox.shrink(),
  );

  final NoteSearchNavigation nav;
  final VoidCallback onPrev;
  final VoidCallback onNext;
  final VoidCallback onReturn;
  final VoidCallback onClear;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final countText = nav.hits.isEmpty ? '未找到匹配' : '${nav.index + 1} / ${nav.hits.length}';
    final canStep = nav.hits.length >= 2;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      decoration: BoxDecoration(
        color: scheme.surfaceContainerLow,
        border: Border(bottom: BorderSide(color: scheme.outline.withValues(alpha: 0.16))),
      ),
      child: Row(
        children: [
          if (nav.canReturn)
            TextButton(
              onPressed: onReturn,
              style: TextButton.styleFrom(padding: const EdgeInsets.symmetric(horizontal: 8), minimumSize: const Size(0, 34)),
              child: const Text('回到命中', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600)),
            )
          else
            Expanded(
              child: Text(
                nav.query,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: scheme.onSurface),
              ),
            ),
          if (nav.canReturn)
            Expanded(
              child: Text(
                nav.query,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 13, color: scheme.onSurfaceVariant),
              ),
            ),
          Text(countText, style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant)),
          IconButton(
            tooltip: '上一处',
            visualDensity: VisualDensity.compact,
            icon: const Icon(Icons.keyboard_arrow_up, size: 20),
            onPressed: canStep ? onPrev : null,
          ),
          IconButton(
            tooltip: '下一处',
            visualDensity: VisualDensity.compact,
            icon: const Icon(Icons.keyboard_arrow_down, size: 20),
            onPressed: canStep ? onNext : null,
          ),
          IconButton(
            tooltip: '结束定位',
            visualDensity: VisualDensity.compact,
            icon: const Icon(Icons.close, size: 18),
            onPressed: onClear,
          ),
        ],
      ),
    );
  }
}
