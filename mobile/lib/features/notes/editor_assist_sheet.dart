/// 「AI 摘要与标签」弹层主体（2026-11-25 自 editor_sheets.dart 拆出，守单文件 300 行规则）。
/// POST /api/ai/assist → 摘要一行 + 建议 chips（前两个预选，与 Web 同语义）；
/// 采纳=把选中标签并入笔记；插入=摘要以引用行插入正文。
/// 入口函数 showAiAssistSheet 仍在 editor_sheets.dart（调用方零改动）。
library;

import 'package:material_ui/material_ui.dart';

import '../../core/api_client.dart';

class AssistSheetBody extends StatefulWidget {
  const AssistSheetBody({super.key, required this.api, required this.noteId, required this.onAdoptTags, required this.onInsertSummary});

  final JianjiApi api;
  final String noteId;
  final void Function(List<String>) onAdoptTags;
  final void Function(String) onInsertSummary;

  @override
  State<AssistSheetBody> createState() => _AssistSheetBodyState();
}

class _AssistSheetBodyState extends State<AssistSheetBody> {
  String? _summary;
  List<String>? _tags;
  final _picked = <String>{};
  String? _error;

  @override
  void initState() {
    super.initState();
    _run();
  }

  Future<void> _run() async {
    try {
      final r = await widget.api.aiAssist(widget.noteId);
      if (!mounted) return;
      setState(() {
        _summary = r.summary;
        _tags = r.tags;
        _picked.addAll(r.tags.take(2));
      });
    } on ApiFailure catch (e) {
      if (!mounted) return;
      setState(() => _error = e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final messenger = ScaffoldMessenger.of(context);
    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(0, 4, 0, 18),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 8),
              child: Text('AI 摘要与标签', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: scheme.onSurface)),
            ),
            if (_summary == null && _error == null)
              const Padding(
                padding: EdgeInsets.all(24),
                child: Column(
                  children: [
                    SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2)),
                    SizedBox(height: 12),
                    Text('正在按标题与正文生成…', style: TextStyle(fontSize: 12.5)),
                  ],
                ),
              )
            else if (_error != null)
              Padding(
                padding: const EdgeInsets.all(20),
                child: Column(
                  children: [
                    Text('生成失败：$_error', style: TextStyle(fontSize: 13, color: scheme.error)),
                    const SizedBox(height: 12),
                    OutlinedButton(onPressed: _run, child: const Text('重试')),
                  ],
                ),
              )
            else ...[
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 4),
                child: Text(_summary ?? '（无摘要）', style: TextStyle(fontSize: 13.5, height: 1.8, color: scheme.onSurface)),
              ),
              if (_tags != null && _tags!.isNotEmpty)
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 8),
                  child: Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      for (final t in _tags!)
                        FilterChip(
                          label: Text('#$t', style: const TextStyle(fontSize: 12.5)),
                          selected: _picked.contains(t),
                          onSelected: (on) => setState(() => on ? _picked.add(t) : _picked.remove(t)),
                        ),
                    ],
                  ),
                ),
              const SizedBox(height: 6),
              Padding(
                padding: const EdgeInsets.symmetric(horizontal: 20),
                child: Row(
                  children: [
                    Expanded(
                      child: OutlinedButton(
                        onPressed: () {
                          if (_picked.isEmpty) {
                            messenger.showSnackBar(const SnackBar(content: Text('没有选中的标签')));
                            return;
                          }
                          widget.onAdoptTags(_picked.toList());
                          Navigator.of(context).pop();
                        },
                        child: Text('采纳${_picked.isEmpty ? '' : '（${_picked.length} 个标签）'}'),
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: FilledButton(
                        onPressed: () {
                          widget.onInsertSummary(_summary ?? '');
                          Navigator.of(context).pop();
                        },
                        child: const Text('摘要插入正文'),
                      ),
                    ),
                  ],
                ),
              ),
              TextButton(
                onPressed: () => Navigator.of(context).pop(),
                child: Text('放弃', style: TextStyle(color: scheme.onSurfaceVariant)),
              ),
            ],
          ],
        ),
      ),
    );
  }
}