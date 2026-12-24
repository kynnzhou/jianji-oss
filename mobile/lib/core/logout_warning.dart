/// 会登出的操作（退出登录 / 切换到另一台服务器）之前的告知文案。
///
/// 镜像库登出即清：没推上去的离线改动与冲突副本会不可逆丢失（R6 审计 P1）。
/// 所有会登出的入口都从这里取这句话，不各写各的。
///
/// [action] 是用户在做的事（「退出」「切换」），拼进句子里。
/// 没有未同步内容时返回空串——要不要另外说点什么由调用方自己决定。
String unsyncedWarning(int pending, int conflicts, {required String action}) {
  if (pending <= 0 && conflicts <= 0) return '';
  return '有 $pending 项未同步改动、$conflicts 份冲突副本：$action前会先尝试上传，仍失败的将丢失。';
}
