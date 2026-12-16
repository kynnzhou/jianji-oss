/// Round30 A2：编辑器撤销/重做快照栈（纯 Dart 逻辑，不依赖 Flutter，可无环境单测）。
///
/// 两条更新路径：
/// - 用户打字：`onUserChange`——合并窗口（默认 600ms）内的连续输入并作一步，
///   超窗即开新步（对齐主流输入法分步粒度，一步≈一次输入停顿）。
/// - 程序化格式/插入：操作前 `checkpoint`（操作前状态入撤销栈），操作后 `applyResult`
///   同步当前态（不再入栈——撤销一步应回到操作前，而不是多绕一步）。
///
/// 栈深上限 `limit`（默认 50），超出丢最旧。选择位置随内容一起快照，撤销后光标可预期。
library;

class EditorUndoStack {
  EditorUndoStack({String initial = '', this.limit = 50}) : _current = initial;

  final int limit;

  String _current = '';
  int _curStart = 0;
  int _curEnd = 0;
  int _lastChangeAt = 0;
  final List<(String, int, int)> _undo = [];
  final List<(String, int, int)> _redo = [];

  bool get canUndo => _undo.isNotEmpty;
  bool get canRedo => _redo.isNotEmpty;
  (String, int, int) get current => (_current, _curStart, _curEnd);

  /// 载入笔记/整体重置（清空两栈，initial 成为唯一当前态）。
  void reset(String initial) {
    _current = initial;
    _curStart = _curEnd = 0;
    _lastChangeAt = 0;
    _undo.clear();
    _redo.clear();
  }

  void _pushUndo() {
    _undo.add((_current, _curStart, _curEnd));
    if (_undo.length > limit) _undo.removeAt(0);
    _redo.clear(); // 新分支分叉处：重做历史作废
  }

  /// 用户输入。同内容（纯光标移动）不产生新步。
  void onUserChange(String text, int start, int end, {required int nowMs, int mergeWindowMs = 600}) {
    if (text == _current) {
      _curStart = start;
      _curEnd = end;
      return;
    }
    final boundary = nowMs - _lastChangeAt > mergeWindowMs;
    if (boundary || _lastChangeAt == 0) _pushUndo();
    _current = text;
    _curStart = start;
    _curEnd = end;
    _lastChangeAt = nowMs;
  }

  /// 程序化操作（格式/插入/图片）之前调用：把调用方给的当前态压入撤销栈。
  /// 若调用方状态与跟踪值有偏差（漏同步），先自愈对齐再入栈，保证撤销落点正确。
  void checkpoint(String text, int start, int end) {
    _current = text;
    _curStart = start;
    _curEnd = end;
    _pushUndo();
    _lastChangeAt = 0;
  }

  /// 程序化操作之后调用：结果成为当前态，不入栈。
  void applyResult(String text, int start, int end) {
    _current = text;
    _curStart = start;
    _curEnd = end;
    _lastChangeAt = 0; // 之后的第一次打字必然开新步
  }

  /// 撤销：返回恢复态（栈空返回 null）。当前态进重做栈。
  (String, int, int)? undo() {
    if (_undo.isEmpty) return null;
    _redo.add((_current, _curStart, _curEnd));
    final (t, s, e) = _undo.removeLast();
    _current = t;
    _curStart = s;
    _curEnd = e;
    _lastChangeAt = 0;
    return (t, s, e);
  }

  /// 重做：返回恢复态（栈空返回 null）。当前态回撤销栈。
  (String, int, int)? redo() {
    if (_redo.isEmpty) return null;
    _undo.add((_current, _curStart, _curEnd));
    final (t, s, e) = _redo.removeLast();
    _current = t;
    _curStart = s;
    _curEnd = e;
    _lastChangeAt = 0;
    return (t, s, e);
  }
}
