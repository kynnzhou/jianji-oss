/// 「应用内打开附件」的界面反馈（2026-12-22 飞牛商店审核整改配套；
/// 设计稿 design/fnos-review-android-attachment-open.html，按推荐方案落地）。
///
/// 下载中：底部浮动提示条「正在打开附件…」（简记现有的标准提示，不打断操作）；
/// 成功：系统里对应的应用打开文件，提示随即收起；失败：按原因给具体话，4 秒自动消失。
/// 规则 23：提示发在触发点击的那个页面上（同一个 ScaffoldMessenger），不另开全局层。
/// 规则 11 / 12：这里只有界面；下载与打开的逻辑在 attachment_open.dart，通过注入进来，方便单测。
library;

import 'dart:io';

import 'package:material_ui/material_ui.dart';

import 'api_client.dart';
import 'attachment_open.dart';
import 'markdown_media.dart';

/// 失败提示停留多久（比普通提示稍长，够看清原因）。
const attachmentFailureDuration = Duration(seconds: 4);

/// 下载中显示的话。上传时的原文件名要等下载回来才知道，所以这里不带文件名。
const attachmentBusyText = '正在打开附件…';

typedef AttachmentDownloader = Future<File> Function(Uri attachmentUrl);
typedef AttachmentFileOpener = Future<void> Function(File file);

/// 给正文 / AI 回复里的附件链接用的打开动作：带登录令牌下载，再交给系统打开，过程有提示。
AttachmentOpener attachmentOpenerFor(BuildContext context, JianjiApi api) => (attachment) =>
    openAttachmentWithFeedback(
      context,
      attachmentUrl: attachment,
      download: (url) => downloadAttachment(api, url),
      open: openDownloadedAttachment,
    );

int _inFlight = 0;

/// 仅供测试：重置「正在处理」计数（某条测试中途失败时不连累后面的）。
@visibleForTesting
void debugResetAttachmentOpenInFlight() => _inFlight = 0;

/// 打开一次附件并给出反馈。返回失败原因（成功返回 null）。
/// 同一时刻只处理一个：上一次还没完就再点，忽略这次（提示条还在，不会像「点了没反应」）。
Future<String?> openAttachmentWithFeedback(
  BuildContext context, {
  required Uri attachmentUrl,
  required AttachmentDownloader download,
  required AttachmentFileOpener open,
}) async {
  if (_inFlight > 0) return null;
  _inFlight++;
  ScaffoldFeatureController<SnackBar, SnackBarClosedReason>? busy;
  var busyGone = false;
  // 提示条对象要留在手里：下载完成后只收起自己这一条，别误收页面上别的提示。
  final messenger = ScaffoldMessenger.maybeOf(context);
  if (messenger != null) {
    busy = messenger.showSnackBar(SnackBar(
      content: const Row(mainAxisSize: MainAxisSize.min, children: [
        SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2.4)),
        SizedBox(width: 12),
        Flexible(child: Text(attachmentBusyText)),
      ]),
      duration: const Duration(days: 1),
    ));
    // 这条提示若已被页面收走（切页、别的流程清了提示），事后就不能再对它调用 close
    busy.closed.then((_) => busyGone = true);
  }
  String? failure;
  try {
    final file = await download(attachmentUrl);
    await open(file);
  } on AttachmentOpenFailure catch (e) {
    failure = e.message;
  } catch (e) {
    failure = '附件打开失败：$e';
  } finally {
    _inFlight--;
  }
  if (!context.mounted) return failure; // 页面已经不在了：不往别处弹提示
  final current = busy;
  if (current != null && !busyGone) current.close();
  if (failure != null) {
    ScaffoldMessenger.maybeOf(context)
        ?.showSnackBar(SnackBar(content: Text(failure), duration: attachmentFailureDuration));
  }
  return failure;
}
