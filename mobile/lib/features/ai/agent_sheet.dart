import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/api_client.dart';
import '../auth/providers.dart';
import 'agent_proposal_list.dart';
import '../../core/theme.dart';

/// Round44：AI 动手模式（移动端）——输入整理指令 → 服务端工具循环检索 →
/// 提案卡勾选 → 批准执行（可整批撤销）。治理与 Web 同源：只读自主、写需批准。
Future<void> showAgentSheet(BuildContext context) {
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    showDragHandle: true,
    builder: (_) => const AgentSheet(),
  );
}

class AgentSheet extends ConsumerStatefulWidget {
  const AgentSheet({super.key});

  @override
  ConsumerState<AgentSheet> createState() => _AgentSheetState();
}

enum _Phase { input, running, proposal, applied, reverted }

class _AgentSheetState extends ConsumerState<AgentSheet> {
  final _input = TextEditingController();
  _Phase _phase = _Phase.input;
  String _progress = '';
  String _reply = '';
  Set<int> _checked = {};
  String _batchId = '';
  String _revertMessage = '';
  bool _busy = false;
  AgentProposalView? _view;

  @override
  void dispose() {
    _input.dispose();
    super.dispose();
  }

  void _snack(String msg) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(msg), behavior: SnackBarBehavior.floating));
  }

  Future<void> _send() async {
    final q = _input.text.trim();
    if (q.isEmpty || _busy) return;
    setState(() {
      _phase = _Phase.running;
      _busy = true;
      _progress = '正在分析笔记库…';
    });
    try {
      final events = await ref.read(apiClientProvider).aiAgent(question: q);
      await for (final e in events) {
        if (!mounted) return;
        switch (e) {
          case AgentProgressEvent(step: final s, note: final note, hits: final hits):
            setState(() => _progress = '（$s/5）$note${hits > 0 ? ' · 命中 $hits 条' : ''}');
          case AgentFinalEvent():
            final view = await AgentProposalView.load(ref.read(appDatabaseProvider), e);
            if (!mounted) return;
            setState(() {
              _view = view;
              _reply = e.reply;
              _checked = {for (var i = 0; i < view.actions.length; i++) i};
              _phase = _Phase.proposal;
            });
          case AgentErrorEvent(message: final msg):
            _fail(msg);
            return;
        }
      }
      if (mounted && _phase == _Phase.running) _fail('AI 服务未返回结果');
    } on ApiFailure catch (e) {
      _fail(e.message);
    } catch (e) {
      _fail('请求失败：$e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _fail(String msg) {
    if (!mounted) return;
    setState(() => _phase = _Phase.input);
    _snack(msg);
  }

  /// 服务端改的是服务器库：执行/撤销后立即拉一次对账，镜像与列表跟手刷新。
  Future<void> _resync() async {
    try {
      await ref.read(syncEngineProvider).pullAndReconcile();
    } catch (_) {/* 静默：下次前台轮询会再拉 */}
  }

  Future<void> _apply() async {
    if (_busy || _view == null) return;
    final chosen = [
      for (var i = 0; i < _view!.actions.length; i++)
        if (_checked.contains(i)) _view!.actions[i],
    ];
    if (chosen.isEmpty) return;
    setState(() => _busy = true);
    try {
      final d = await ref.read(apiClientProvider).agentApply(chosen, expectedStates: _view!.expectedStates);
      if (!mounted) return;
      setState(() {
        _batchId = d.batchId;
        _phase = _Phase.applied;
      });
      _snack('已执行 ${d.applied} 项操作');
      unawaited(_resync());
    } on ApiFailure catch (e) {
      _snack(e.message);
    } catch (e) {
      _snack('执行失败：$e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _revert() async {
    if (_busy || _batchId.isEmpty) return;
    setState(() => _busy = true);
    try {
      final skipped = await ref.read(apiClientProvider).agentRevert(_batchId);
      if (!mounted) return;
      setState(() {
        _phase = _Phase.reverted;
        _revertMessage = skipped > 0 ? '有 $skipped 项未撤销，已保留后续改动' : '已撤销本批操作';
      });
      unawaited(_resync());
    } on ApiFailure catch (e) {
      _snack(e.message);
    } catch (e) {
      _snack('撤销失败：$e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Padding(
      padding: EdgeInsets.only(
        left: 16,
        right: 16,
        top: 4,
        bottom: MediaQuery.of(context).viewInsets.bottom + 16,
      ),
      child: ConstrainedBox(
        constraints: BoxConstraints(maxHeight: MediaQuery.of(context).size.height * 0.78),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(children: [
              Icon(Icons.bolt, size: 18, color: scheme.primary),
              const SizedBox(width: 6),
              Text('AI 动手整理', style: Theme.of(context).textTheme.titleMedium),
              const Spacer(),
              if (_phase == _Phase.proposal || _phase == _Phase.applied)
                TextButton(
                  onPressed: _busy ? null : () => setState(() => _phase = _Phase.input),
                  child: const Text('再想一件'),
                ),
            ]),
            const SizedBox(height: 8),
            if (_phase == _Phase.input) ...[
              TextField(
                controller: _input,
                maxLines: 2,
                minLines: 1,
                autofocus: true,
                decoration: const InputDecoration(
                  hintText: '例如：把工作相关的笔记都加上「重点」标签',
                  border: OutlineInputBorder(),
                  isDense: true,
                ),
                onSubmitted: (_) => _send(),
              ),
              const SizedBox(height: 10),
              FilledButton.icon(
                onPressed: _busy ? null : _send,
                icon: const Icon(Icons.auto_awesome),
                label: const Text('开始整理'),
              ),
              const SizedBox(height: 4),
              Text('AI 只出提案，你勾选确认后才执行；执行后可整批撤销。',
                  style: TextStyle(fontSize: JianjiType.caption, color: scheme.onSurfaceVariant)),
            ],
            if (_phase == _Phase.running)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 22),
                child: Row(children: [
                  const SizedBox(
                      width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2.2)),
                  const SizedBox(width: 12),
                  Expanded(
                      child: Text(_progress,
                          style: TextStyle(fontSize: 13, color: scheme.onSurfaceVariant))),
                ]),
              ),
            if (_phase == _Phase.proposal || _phase == _Phase.applied) ...[
              Flexible(
                child: SingleChildScrollView(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      if (_reply.isNotEmpty)
                        Padding(
                          padding: const EdgeInsets.only(bottom: 8),
                          child: Text(_reply, style: const TextStyle(fontSize: 14, height: 1.5)),
                        ),
                      AgentProposalList(
                        view: _view!,
                        checked: _checked,
                        applied: _phase == _Phase.applied,
                        onToggle: _busy ? null : (i, v) => setState(() {
                          if (v) {
                            _checked.add(i);
                          } else {
                            _checked.remove(i);
                          }
                        }),
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 10),
              if (_phase == _Phase.proposal)
                Row(children: [
                  Expanded(
                    child: FilledButton.icon(
                      onPressed: _busy || _checked.isEmpty ? null : _apply,
                      icon: const Icon(Icons.check),
                      label: Text('执行所选（${_checked.length} 项）'),
                    ),
                  ),
                  const SizedBox(width: 8),
                  OutlinedButton(
                    onPressed: _busy ? null : () => Navigator.of(context).pop(),
                    child: const Text('忽略'),
                  ),
                ])
              else ...[
                OutlinedButton.icon(
                  onPressed: _busy ? null : _revert,
                  icon: const Icon(Icons.undo),
                  label: const Text('撤销整批'),
                ),
                const SizedBox(height: 4),
                Text('已执行 · 撤销时会保留后续改动',
                    style: TextStyle(fontSize: JianjiType.caption, color: scheme.onSurfaceVariant)),
              ],
            ],
            if (_phase == _Phase.reverted)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 18),
                child: Row(children: [
                  Icon(Icons.check_circle_outline, size: 18, color: scheme.primary),
                  const SizedBox(width: 8),
                  Expanded(child: Text(_revertMessage, style: const TextStyle(fontSize: 14))),
                ]),
              ),
          ],
        ),
      ),
    );
  }
}
