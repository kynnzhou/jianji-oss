import 'package:material_ui/material_ui.dart';

import '../../core/api_client.dart';
import '../../core/tags.dart';
import '../../data/app_database.dart';

/// 提案视图模型：动作 + 本地镜像查得的标题/笔记本名（供人读的摘要文案）。
class AgentProposalView {
  AgentProposalView({
    required this.actions,
    required this.titles,
    required this.expectedStates,
    required this.notebookNames,
  });

  final List<AgentAction> actions;
  final AgentStates expectedStates;

  /// 在展示提案时固定快照。兼容旧服务端缺少 expectedStates 的情况，执行时不重读覆盖。
  static Future<AgentProposalView> load(AppDatabase db, AgentFinalEvent event) async {
    final ids = agentTargets(event.actions);
    final nbIds = event.actions.map((a) => a.notebookId).where((id) => id.isNotEmpty).toSet();
    final local = <String, Map<String, dynamic>>{};
    if (event.expectedStates == null && ids.isNotEmpty) {
      final rows = await (db.select(db.notes)..where((t) => t.id.isIn(ids))..where((t) => t.deleted.equals(0))).get();
      for (final row in rows) {
        local[row.id] = {
          'title': row.title, 'content': row.content, 'tags': decodeTags(row.tags),
          'notebookId': row.notebookId, 'deletedAt': null, 'updatedAt': row.updatedAt,
        };
      }
    }
    final states = event.expectedStates ?? local;
    final titles = <String, String>{};
    for (final id in ids) {
      final title = states[id]?['title'] as String?;
      if (title != null) titles[id] = title.isEmpty ? '无标题笔记' : title;
    }
    final names = <String, String>{};
    if (nbIds.isNotEmpty) {
      final books = await (db.select(db.notebooks)..where((t) => t.id.isIn(nbIds))).get();
      for (final book in books) {
        names[book.id] = book.name;
      }
    }
    return AgentProposalView(actions: event.actions, titles: titles, notebookNames: names, expectedStates: states);
  }

  final Map<String, String> titles;
  final Map<String, String> notebookNames;

  String titleOf(String id) => titles[id] ?? '指定笔记';

  String summary(AgentAction a) {
    final n = a.noteIds.length;
    final shown =
        a.noteIds.take(3).map((id) => '「${titleOf(id)}」').join('、') + (n > 3 ? ' 等 $n 篇' : '');
    switch (a.op) {
      case 'tag':
        final add = a.add.map((t) => '#$t').join('、');
        final rm = a.remove.map((t) => '#$t').join('、');
        return '给 ${shown.isNotEmpty ? shown : '$n 篇笔记'}'
            '${add.isNotEmpty ? ' 加标签 $add' : ''}${add.isNotEmpty && rm.isNotEmpty ? '，' : ''}'
            '${rm.isNotEmpty ? ' 删除标签 $rm' : ''}';
      case 'move':
        final nb = notebookNames[a.notebookId] ?? '指定笔记本';
        return '把 ${shown.isNotEmpty ? shown : '$n 篇笔记'} 移动到笔记本「$nb」';
      case 'create':
        return '新建笔记「${a.title.isNotEmpty ? a.title : '无标题'}」'
            '${a.tags.isNotEmpty ? '（标签 ${a.tags.map((t) => '#$t').join('、')}）' : ''}'
            '${a.sourceNoteIds.isNotEmpty ? '（文末附来源 ${a.sourceNoteIds.length} 篇）' : ''}';
      case 'append':
        return '在「${titleOf(a.noteId)}」末尾追加一段文字';
      case 'content':
        return '重写「${titleOf(a.noteId)}」的正文（自动存历史版本）';
      case 'trash':
        return '删除 ${shown.isNotEmpty ? shown : '$n 篇笔记'}（进回收站，30 天内可恢复）';
    }
    return '未知操作';
  }

  IconData opIcon(String op) => switch (op) {
        'tag' => Icons.sell_outlined,
        'move' => Icons.folder_outlined,
        'create' => Icons.add_circle_outline,
        'append' || 'content' => Icons.description_outlined,
        'trash' => Icons.delete_outline,
        _ => Icons.smart_toy_outlined,
      };
}

/// 提案列表：待批准态带勾选；已执行态降为只读清单。
class AgentProposalList extends StatelessWidget {
  const AgentProposalList({
    super.key,
    required this.view,
    required this.checked,
    required this.applied,
    this.onToggle,
  });

  final AgentProposalView view;
  final Set<int> checked;
  final bool applied;
  final void Function(int index, bool value)? onToggle;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var i = 0; i < view.actions.length; i++)
          if (!applied)
            CheckboxListTile(
              value: checked.contains(i),
              dense: true,
              controlAffinity: ListTileControlAffinity.leading,
              contentPadding: EdgeInsets.zero,
              visualDensity: VisualDensity.compact,
              secondary:
                  Icon(view.opIcon(view.actions[i].op), size: 18, color: scheme.onSurfaceVariant),
              title: Text(view.summary(view.actions[i]), style: const TextStyle(fontSize: 13)),
              onChanged: onToggle == null
                  ? null
                  : (v) => onToggle!(i, v ?? false),
            )
          else
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 3),
              child: Row(children: [
                Icon(view.opIcon(view.actions[i].op), size: 15, color: scheme.onSurfaceVariant),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(view.summary(view.actions[i]),
                      style: TextStyle(fontSize: 12.5, color: scheme.onSurfaceVariant)),
                ),
              ]),
            ),
      ],
    );
  }
}
