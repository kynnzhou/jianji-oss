import 'package:material_ui/material_ui.dart';
import 'package:image_picker/image_picker.dart';

import '../../core/api_client.dart';
import 'editor_draft.dart';

/// 编辑器上下文操作流（Round36 C 第一批自 editor_screen 拆出）：
/// 图片选取上传、删除确认。需要 BuildContext/messenger 的部分收口在此，
/// 纯状态部分留在 EditorDraft；失败可见（红线 10）。

/// 「插入图片」底板：相册/拍照 → 压缩上传 → 追加 Markdown 直链。
Future<void> pickAndUploadImage(
  BuildContext context, {
  required JianjiApi api,
  required EditorDraft draft,
  required void Function(bool uploading) setUploading,
}) async {
  final fromGallery = await showModalBottomSheet<bool>(
    context: context,
    showDragHandle: true,
    builder: (ctx) => SafeArea(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          ListTile(
            leading: const Icon(Icons.photo_library_outlined),
            title: const Text('从相册选择'),
            onTap: () => Navigator.pop(ctx, true),
          ),
          ListTile(
            leading: const Icon(Icons.photo_camera_outlined),
            title: const Text('拍照'),
            onTap: () => Navigator.pop(ctx, false),
          ),
        ],
      ),
    ),
  );
  if (fromGallery == null || !context.mounted) return;

  final src = fromGallery ? ImageSource.gallery : ImageSource.camera;
  final picker = ImagePicker();
  final file = await picker.pickImage(source: src, imageQuality: 88, maxWidth: 2048);
  if (file == null) return;
  setUploading(true);
  try {
    final bytes = await file.readAsBytes();
    if (bytes.length > 10 * 1024 * 1024) {
      if (context.mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('图片超过 10MB 上限，请压缩后再试')));
      }
      return;
    }
    final url = await api.uploadAttachment(file.name, bytes);
    draft.appendAttachmentMarkdown('![${file.name}]($url)');
  } on ApiFailure catch (e) {
    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('上传失败：${e.message}')));
    }
  } finally {
    setUploading(false);
  }
}

/// 删除确认流：确认后落墓碑并退出编辑页；防抖先断（防「删后 400ms 复活」审计语义）。
Future<void> confirmDeleteNote(
  BuildContext context, {
  required Future<void> Function() markDeleted,
  required bool existsLocally,
  required void Function() cancelPending,
  required VoidCallback onDone,
}) async {
  final ok = await showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: const Text('删除笔记'),
      content: const Text('笔记将进入回收站，30 天内可恢复。确定？'),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('取消')),
        FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('删除')),
      ],
    ),
  );
  // 审计 L5：仅当本地确有该行才允许删除——未落库的混叠 id 会把 update 打成
  // 0 行 no-op 却弹「已移入回收站」假成功
  if (ok != true || !existsLocally) return;
  if (!context.mounted) return; // 对话框 await 后先验活
  // 提示条必须在 pop 前取根级 messenger：pop 后本 element 失效，宿主若落在
  // 退场中的编辑器 Scaffold 上，路由销毁会把提示卡在屏幕上不自动消失（真机反馈）
  final messenger = ScaffoldMessenger.of(context);
  cancelPending();
  await markDeleted();
  if (!context.mounted) return;
  onDone();
  messenger.showSnackBar(const SnackBar(
    content: Text('已移入回收站'),
    duration: Duration(seconds: 4),
  ));
}
