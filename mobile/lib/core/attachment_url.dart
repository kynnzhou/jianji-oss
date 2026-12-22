/// 「自己服务器上的附件地址」的判定（2026-12-22 飞牛商店审核整改）。
///
/// 服务端的附件下载从「地址即凭证」改成了「要登录、且归本人所有」。安卓端凡是自己发请求去取
/// 附件的地方（图片加载、附件下载）都要先过这个判定：是的才带登录令牌——令牌只发给当前
/// 配置的服务器，绝不跟着笔记里的外链发出去。纯函数、不依赖界面层（规则 11），单测直接钉。
library;

/// 正文里附件地址的固定前缀（相对服务器的根路径）。
const attachmentsPathPrefix = '/attachments/';

/// 是自己服务器上的附件地址（<服务器根地址>/attachments/…）就返回它，否则 null。
///
/// [url] 是渲染时见到的地址（[resolveAttachmentUrls] 已把 /attachments/… 拼成完整地址）；
/// [serverBaseUrl] 是当前配置的服务器根地址，未配置（空）时一律不算。
Uri? ownAttachmentUrl(String url, String? serverBaseUrl) {
  final base = _base(serverBaseUrl);
  if (base.isEmpty) return null;
  final target = url.trim();
  if (!target.startsWith('$base$attachmentsPathPrefix')) return null;
  return Uri.tryParse(target);
}

/// 服务器根地址（去首尾空白与末尾斜杠）；未配置时为空串。
String _base(String? serverBaseUrl) => (serverBaseUrl ?? '').trim().replaceAll(RegExp(r'/+$'), '');

/// 把正文里相对的附件地址（`![](/attachments/…)`、`[](/attachments/…)`）拼成当前服务器上的
/// 完整地址；本来就是完整地址的（含外链）原样保留。服务器地址未配置时原样返回。
///
/// 2026-09-30 安卓端第一版写作 `replaceAll(…, ']($base\$1)')`——Dart 的 replaceAll 不认 `$1` 回引，
/// 拼出来的地址是字面的「服务器地址$1」，图片一次都没请求出去过（预览里只显示替代文字）。
/// 2026-12-22 飞牛商店审核整改实测时发现；安卓自己插入的图片写的也是相对地址，所以一直受影响。
String resolveAttachmentUrls(String content, String? serverBaseUrl) {
  final base = _base(serverBaseUrl);
  if (base.isEmpty) return content;
  // 第二组是链接标题（`/attachments/x.png "标题"`），原样跟在地址后面
  return content.replaceAllMapped(
      RegExp(r'\]\((/attachments/[^)\s]+)((?:\s+[^)]*)?)\)'), (m) => ']($base${m[1]}${m[2] ?? ''})');
}
