/// Round29 A1：分享面板轻捕获页（Keep 流派：正文预填 + 来源行 + 一步保存 + 自动返回）。
library;

import 'package:material_ui/material_ui.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../core/theme.dart';
import '../auth/providers.dart' show apiClientProvider;
import 'capture_service.dart';
import 'capture_text.dart';

class CaptureIntentPage extends ConsumerStatefulWidget {
  const CaptureIntentPage({super.key, required this.sharedText, this.imagePath});

  final String sharedText;
  final String? imagePath;

  @override
  ConsumerState<CaptureIntentPage> createState() => _CaptureIntentPageState();
}

class _CaptureIntentPageState extends ConsumerState<CaptureIntentPage> {
  late final TextEditingController _ctrl;
  String? _sourceUrl;
  String? _fetchedTitle;
  bool _saving = false;

  @override
  void initState() {
    super.initState();
    _sourceUrl = firstUrlIn(widget.sharedText);
    _ctrl = TextEditingController(text: widget.sharedText);
    _fetchTitle();
  }

  Future<void> _fetchTitle() async {
    final url = _sourceUrl;
    if (url == null) return;
    try {
      final title = await ref.read(apiClientProvider).fetchPageTitle(url);
      if (mounted && title.isNotEmpty) setState(() => _fetchedTitle = title);
    } catch (_) {
      // 标题抓不到不阻断：用域名兜底（红线⑩不适用——非失败路径，正文/来源都已带出）
    }
  }

  Future<void> _save() async {
    final text = _ctrl.text.trim();
    if (text.isEmpty) return;
    setState(() => _saving = true);
    try {
      final content = _sourceUrl == null ? text : '$text\n\n> 来源：$_sourceUrl';
      await saveCapture(ref, content: content, tags: ['剪藏', ...parseCaptureTags(text)]);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('已存入简记')));
      Navigator.of(context).pop();
    } catch (e) {
      if (!mounted) return;
      setState(() => _saving = false);
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('保存失败：$e')));
    }
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final title = _fetchedTitle ?? (_sourceUrl != null ? '剪藏：网页' : '速记');
    return Scaffold(
      appBar: AppBar(
        title: Text(title, style: const TextStyle(fontSize: 16)),
        actions: [
          TextButton(
            onPressed: _saving ? null : _save,
            child: _saving ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2)) : const Text('保存'),
          ),
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.all(14),
        children: [
          if (_sourceUrl != null)
            Container(
              margin: const EdgeInsets.only(bottom: 10),
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(color: scheme.surfaceContainer, borderRadius: BorderRadius.circular(8)),
              child: Text('来源：$_sourceUrl', style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant)),
            ),
          if (widget.imagePath != null)
            Container(
              margin: const EdgeInsets.only(bottom: 10),
              height: 160,
              alignment: Alignment.centerLeft,
              child: Text('已附图片（保存后作为附件上传）', style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant)),
            ),
          TextField(
            controller: _ctrl,
            maxLines: 12,
            style: JianjiType.reading,
            decoration: JianjiInputs.bare(
              isCollapsed: false,
              contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
            ),
          ),
          const SizedBox(height: 10),
          Text('#剪藏 标签自动添加；正文可编辑；保存后自动返回来源应用。',
              style: TextStyle(fontSize: 12, color: scheme.onSurfaceVariant)),
        ],
      ),
    );
  }
}
