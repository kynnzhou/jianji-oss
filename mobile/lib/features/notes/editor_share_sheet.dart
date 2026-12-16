/// 「公开分享」弹层主体（2026-11-25 自 editor_sheets.dart 拆出，守单文件 300 行规则）。
/// 读分享状态、开关分享、复制链接、分享到其他应用、停止分享。
/// 入口函数 showShareSheet 仍在 editor_sheets.dart（调用方零改动）。
library;

import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:share_plus/share_plus.dart';

import '../../core/api_client.dart';

class ShareSheetBody extends StatefulWidget {
  const ShareSheetBody({super.key, required this.api, required this.noteId, required this.title, required this.messenger});

  final JianjiApi api;
  final String noteId;
  final String title;
  final ScaffoldMessengerState messenger;

  @override
  State<ShareSheetBody> createState() => _ShareSheetBodyState();
}

class _ShareSheetBodyState extends State<ShareSheetBody> {
  bool _loading = true;
  bool _shared = false;
  String? _token;
  String? _error;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final st = await widget.api.shareStatus(widget.noteId);
      if (!mounted) return;
      setState(() {
        _shared = st['shared'] == true;
        _token = (st['token'] ?? '') as String? ?? '';
        _loading = false;
      });
    } on ApiFailure catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.message;
        _loading = false;
      });
    }
  }

  String get _link => '${widget.api.baseUrl}/share.html?t=$_token';

  Future<void> _toggle(bool on) async {
    setState(() => _busy = true);
    try {
      if (on) {
        final token = await widget.api.shareCreate(widget.noteId);
        if (!mounted) return;
        setState(() {
          _shared = true;
          _token = token;
        });
        widget.messenger.showSnackBar(const SnackBar(content: Text('已开启公开分享，链接已可访问')));
      } else {
        await widget.api.shareRevoke(widget.noteId);
        if (!mounted) return;
        setState(() => _shared = false);
        widget.messenger.showSnackBar(const SnackBar(content: Text('已停止分享，原链接立即失效')));
      }
    } on ApiFailure catch (e) {
      widget.messenger.showSnackBar(SnackBar(content: Text('分享操作失败：${e.message}'), duration: const Duration(seconds: 3)));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(0, 4, 0, 18),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 8),
              child: Text('公开分享', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: scheme.onSurface)),
            ),
            if (_loading)
              const Padding(padding: EdgeInsets.all(24), child: Center(child: CircularProgressIndicator(strokeWidth: 2)))
            else if (_error != null)
              Padding(
                padding: const EdgeInsets.all(20),
                child: Text('加载分享状态失败：$_error', style: TextStyle(fontSize: 13, color: scheme.error)),
              )
            else ...[
              Container(
                margin: const EdgeInsets.symmetric(horizontal: 20, vertical: 4),
                padding: const EdgeInsets.all(14),
                decoration: BoxDecoration(
                  color: scheme.surfaceContainer,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Row(
                  children: [
                    Expanded(
                      child: Text(
                        _shared ? '任何人拿到链接都可只读访问这篇笔记' : '开启后生成只读链接，不暴露历史版本与附件原件',
                        style: TextStyle(fontSize: 12.5, height: 1.6, color: scheme.onSurfaceVariant),
                      ),
                    ),
                    const SizedBox(width: 12),
                    Switch(value: _shared, onChanged: _busy ? null : (v) => _toggle(v)),
                  ],
                ),
              ),
              if (_shared) ...[
                const SizedBox(height: 8),
                Container(
                  margin: const EdgeInsets.symmetric(horizontal: 20),
                  padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
                  decoration: BoxDecoration(
                    color: scheme.surfaceContainer,
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Row(
                    children: [
                      Icon(Icons.link, size: 15, color: scheme.onSurfaceVariant),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(_link,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(fontSize: 12.5)),
                      ),
                      const SizedBox(width: 8),
                      InkWell(
                        onTap: () async {
                          await Clipboard.setData(ClipboardData(text: _link));
                          widget.messenger.showSnackBar(const SnackBar(content: Text('链接已复制')));
                        },
                        child: Padding(
                          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 4),
                          child: Text('复制', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: scheme.primary)),
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 10),
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 20),
                  child: FilledButton.icon(
                    onPressed: () => SharePlus.instance.share(
                        ShareParams(text: '《${widget.title.isEmpty ? '无标题笔记' : widget.title}》 $_link', subject: widget.title)),
                    icon: const Icon(Icons.share_outlined, size: 16),
                    label: const Text('分享给其他应用'),
                  ),
                ),
                const SizedBox(height: 8),
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 20),
                  child: OutlinedButton.icon(
                    style: OutlinedButton.styleFrom(
                      foregroundColor: scheme.error,
                      side: BorderSide(color: scheme.error.withValues(alpha: 0.4)),
                    ),
                    onPressed: _busy ? null : () => _toggle(false),
                    icon: const Icon(Icons.link_off, size: 16),
                    label: const Text('停止分享'),
                  ),
                ),
              ],
            ],
          ],
        ),
      ),
    );
  }
}