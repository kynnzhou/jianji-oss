import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/models.dart';
import '../../core/relative_time.dart';
import '../../core/search_terms.dart';
import '../../core/theme.dart';
import '../auth/providers.dart';
import '../notes/editor_screen.dart';

const _scopes = ['all', 'title', 'body', 'tag'];
const _scopeLabel = {'all': '全部', 'title': '标题', 'body': '正文', 'tag': '标签'};

class SearchScreen extends ConsumerStatefulWidget {
  const SearchScreen({super.key});

  @override
  ConsumerState<SearchScreen> createState() => _SearchScreenState();
}

class _SearchScreenState extends ConsumerState<SearchScreen> {
  final _ctrl = TextEditingController();
  Timer? _debounce;
  // R6 审计 P2：请求定序——只渲染最新一次的结果，慢网下后到的旧响应不得覆盖新结果
  int _seq = 0;
  String _scope = 'all';
  List<SearchHit> _hits = const [];
  bool _loading = false;
  String? _error;

  @override
  void dispose() {
    _debounce?.cancel();
    _ctrl.dispose();
    super.dispose();
  }

  /// R6 审计 P2：输入防抖——旧实现每击键必发一个 /api/search，既对服务端 SQLite
  /// 造成无谓压力，慢网下还会出现「a 的响应晚于 ab 到达」的结果错乱。
  void _scheduleRun() {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 300), _run);
  }

  Future<void> _run() async {
    _debounce?.cancel();
    final q = _ctrl.text.trim();
    final seq = ++_seq;
    if (q.isEmpty) {
      setState(() => _hits = const []);
      return;
    }
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final hits = await ref.read(syncEngineProvider).search(q, scope: _scope);
      if (!mounted || seq != _seq) return; // 过期响应：丢弃
      setState(() => _hits = hits);
    } catch (e) {
      if (mounted && seq == _seq) setState(() => _error = '$e');
    } finally {
      if (mounted && seq == _seq) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Scaffold(
      appBar: AppBar(
        titleSpacing: 0,
        title: TextField(
          controller: _ctrl,
          autofocus: true,
          onSubmitted: (_) => _run(),
          onChanged: (_) => _scheduleRun(),
          decoration: JianjiInputs.bare(hintText: '搜索标题、正文、标签…'),
        ),
        actions: [
          IconButton(tooltip: '搜索', icon: const Icon(Icons.search), onPressed: _run),
        ],
      ),
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
            child: Wrap(
              spacing: 6,
              runSpacing: 2,
              children: [
                for (final s in _scopes)
                  ChoiceChip(
                    labelPadding: const EdgeInsets.symmetric(horizontal: 4),
                    padding: const EdgeInsets.symmetric(horizontal: 5),
                    label: Text(_scopeLabel[s]!),
                    selected: _scope == s,
                    onSelected: (_) {
                      setState(() => _scope = s);
                      _run();
                    },
                  ),
              ],
            ),
          ),
          if (_error != null)
            Padding(padding: const EdgeInsets.all(12), child: Text(_error!, style: TextStyle(color: scheme.error))),
          Expanded(
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : _hits.isEmpty
                    ? Center(
                        child: Text(_ctrl.text.trim().isEmpty ? '输入关键词开始搜索' : '没有匹配的笔记',
                            style: TextStyle(color: scheme.onSurfaceVariant)),
                      )
                    : ListView.builder(
                        padding: const EdgeInsets.only(top: 4, bottom: 16),
                        itemCount: _hits.length,
                        itemBuilder: (ctx, i) {
                          final hit = _hits[i];
                          return _HitCard(
                            hit: hit,
                            query: _ctrl.text.trim(),
                            onOpen: () => Navigator.of(context).push(MaterialPageRoute(
                              builder: (_) => EditorScreen(
                                noteId: hit.id,
                                initialSearchQuery: _ctrl.text.trim(),
                                initialSearchScope: _scope,
                              ),
                            )),
                          );
                        },
                      ),
          ),
        ],
      ),
    );
  }
}

/// 搜索结果卡（v2）：命中类型徽标 + 关键词高亮（accent 10% 底）+ 笔记本·时间元信息。
/// 搜索命中类型徽标映射（纯函数单一数据源，供界面与单测共用）。
(String, Color, Color) searchHitBadge(String hitType, ColorScheme scheme) => switch (hitType) {
      '标题' => ('标题命中', scheme.successInk, scheme.successInk.withValues(alpha: .09)),
      '标签' => ('标签命中', scheme.warningInk, scheme.warningInk.withValues(alpha: .09)),
      '语义' => ('语义命中', scheme.primary, scheme.primary.withValues(alpha: 0.14)),
      _ => ('正文命中', scheme.primary, scheme.primary.withValues(alpha: 0.10)),
    };

class _HitCard extends ConsumerWidget {
  const _HitCard({required this.hit, required this.query, required this.onOpen});

  final SearchHit hit;
  final String query;
  final VoidCallback onOpen;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final scheme = Theme.of(context).colorScheme;
    final badge = searchHitBadge(hit.hitType, scheme);
    final notebooks = ref.watch(notebooksStreamProvider).value ?? const [];
    final nb = notebooks.where((n) => n.id == hit.notebookId).firstOrNull;
    // Round52：查询串按空白拆成词，每个词各亮各的（与服务端逐词匹配同口径）
    final hitStyle = TextStyle(
        backgroundColor: scheme.primary.withValues(alpha: 0.10),
        color: scheme.primary,
        fontWeight: FontWeight.w600);
    final spans = <TextSpan>[
      for (final part in splitBySearchTerms(hit.snippet, searchTermsPattern(query)))
        TextSpan(text: part.text, style: part.isHit ? hitStyle : null),
    ];
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: onOpen,
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
          decoration: BoxDecoration(
            color: scheme.surfaceContainerLowest,
            borderRadius: BorderRadius.circular(12),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(hit.title.isEmpty ? '无标题笔记' : hit.title,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600)),
                  ),
                  const SizedBox(width: 6),
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 1),
                    decoration: BoxDecoration(color: badge.$3, borderRadius: BorderRadius.circular(5)),
                    child: Text(badge.$1,
                        style: TextStyle(fontSize: JianjiType.caption, fontWeight: FontWeight.w700, color: badge.$2)),
                  ),
                ],
              ),
              const SizedBox(height: 4),
              Text.rich(
                TextSpan(children: spans, style: TextStyle(fontSize: 12, height: 1.6, color: scheme.onSurfaceVariant)),
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
              ),
              const SizedBox(height: 5),
              Text('${nb?.name ?? '笔记'} · ${relativeTime(hit.updatedAt)}',
                  style: TextStyle(fontSize: JianjiType.caption, color: scheme.outline)),
            ],
          ),
        ),
      ),
    );
  }
}
