// Round68：注册方式（仅邀请 / 需管理员审核 / 自由注册）在安卓端的单一口径。
//
// 服务端 GET /api/auth/policy 给 {mode, hasUsers, captcha}；谁能注册最终由服务端 POST /api/auth/register 判定，
// 这里只决定「注册页长什么样」「提交被拒后怎么补手」。只放数据与纯判断，不碰网络与界面——可以无环境测试。
// 与网页 frontend/auth-registration.js 同口径：改规则两边一起改（守卫 test/registration_policy_test.dart）。
library;

/// 注册页顶部的那句说明：这台服务器怎么才能注册，进来就说清，不用填完提交才知道。
enum RegisterNote { none, inviteOnly, needsApproval }

/// 一次注册尝试的结果。
enum RegisterOutcome {
  /// 建号成功并已登录（自由注册 / 邀请链接 / 空库第一位）。
  success,

  /// 「需管理员审核」那档：申请已提交，没建号。
  pending,

  /// 被拒：原因与错误码在 ApiFailure 里。
  failed,
}

class RegistrationPolicy {
  const RegistrationPolicy({required this.mode, required this.hasUsers, required this.captcha});

  /// invite（仅邀请，默认）/ approve（需管理员审核）/ open（自由注册）。
  final String mode;
  final bool hasUsers;

  /// 这台服务器现在要不要验证码——服务端判（空库、仅邀请两档不要），这里不重复规则。
  final bool captcha;

  factory RegistrationPolicy.fromJson(Map<String, dynamic> j) => RegistrationPolicy(
        mode: (j['mode'] ?? 'invite').toString(),
        hasUsers: j['hasUsers'] == true,
        captcha: j['captcha'] == true,
      );
}

/// 一张图片验证码（服务端 GET /api/auth/captcha）：[id] 提交时带回、服务端核销；5 分钟有效、用一次作废。
class CaptchaChallenge {
  const CaptchaChallenge({required this.id, required this.pngBase64});

  final String id;

  /// base64 编码的 PNG（不含 data: 前缀）。
  final String pngBase64;

  /// 缺 id 或图片 = 响应不完整，抛 FormatException（调用方按「取不到验证码」处理）。
  factory CaptchaChallenge.fromJson(Map<String, dynamic> j) {
    final id = (j['id'] ?? '').toString();
    final png = (j['png'] ?? '').toString();
    if (id.isEmpty || png.isEmpty) throw const FormatException('验证码响应不完整');
    return CaptchaChallenge(id: id, pngBase64: png);
  }
}

/// 注册表单长什么样。只在这里判一次：登录页怎么画、提交前查什么、请求体带什么，都问它。
class RegisterFormSpec {
  const RegisterFormSpec({
    required this.note,
    required this.captcha,
    required this.noteField,
    required this.inviteField,
    required this.submitLabel,
  });

  final RegisterNote note;
  final bool captcha;

  /// 「需管理员审核」那档才有申请说明（可选）。
  final bool noteField;

  /// 「邀请码（可选）」输入框：只在「仅邀请」时显示——另外两档换成了验证码，填邀请码没有用。
  final bool inviteField;
  final String submitLabel;

  /// 上一版的样子：没有说明、没有验证码、有邀请码框。
  static const legacy = RegisterFormSpec(
    note: RegisterNote.none,
    captcha: false,
    noteField: false,
    inviteField: true,
    submitLabel: '创建并进入',
  );
}

/// 没取到注册方式（老版本后端没有这个接口 / 网络抖动 / 还没填服务器地址）= null：维持上一版的样子，提交时听服务端的。
RegisterFormSpec registerFormSpec(RegistrationPolicy? policy) {
  if (policy == null) return RegisterFormSpec.legacy;
  switch (policy.mode) {
    case 'approve':
      return RegisterFormSpec(
        note: RegisterNote.needsApproval,
        captcha: policy.captcha,
        noteField: true,
        inviteField: false,
        submitLabel: '提交申请',
      );
    case 'open':
      return RegisterFormSpec(
        note: RegisterNote.none,
        captcha: policy.captcha,
        noteField: false,
        inviteField: false,
        submitLabel: '创建并进入',
      );
    default: // invite：空库不显示「只接受邀请」——第一位注册的人就是要建的管理员
      return RegisterFormSpec(
        note: policy.hasUsers ? RegisterNote.inviteOnly : RegisterNote.none,
        captcha: false,
        noteField: false,
        inviteField: true,
        submitLabel: '创建并进入',
      );
  }
}

String registerNoteText(RegisterNote note) => switch (note) {
      RegisterNote.inviteOnly => '这台服务器只接受邀请注册：请找管理员要邀请链接，打开链接后再设置用户名和密码。',
      RegisterNote.needsApproval => '提交后需要管理员审核，通过后才能登录。',
      RegisterNote.none => '',
    };

/// 提交前的本地校验：验证码没加载出来 / 没填。返回给人看的一句；null = 可以提交。
String? registerProblem(RegisterFormSpec spec, {required bool captchaReady, required String captchaAnswer}) {
  if (!spec.captcha) return null;
  if (!captchaReady) return '验证码还没加载出来：请点一下图片重试';
  if (captchaAnswer.trim().isEmpty) return '请输入验证码';
  return null;
}

/// 注册被拒后的补手：需要换一种注册方式重画的，返回新的；否则 null = 维持。
/// - invite_only：进页面时没拿到「只接受邀请」，现在按它重画（顶部说明出现）。
/// - captcha_required / captcha_invalid：页面上还没有验证码（没取到注册方式，或取到的是「仅邀请」的旧口径）→ 当场亮出来。
///   服务端现在要验证码，说明已经不是「仅邀请」那一档：原来登记的是「需审核」就按需审核重画（申请说明留着），
///   其余按自由注册的样子——真要审核，提交之后服务端会说。
RegistrationPolicy? policyAfterRegisterFailure(RegistrationPolicy? current, String code) {
  switch (code) {
    case 'invite_only':
      return const RegistrationPolicy(mode: 'invite', hasUsers: true, captcha: false);
    case 'captcha_required' || 'captcha_invalid':
      if (registerFormSpec(current).captcha) return null;
      return RegistrationPolicy(mode: current?.mode == 'approve' ? 'approve' : 'open', hasUsers: true, captcha: true);
    default:
      return null;
  }
}

/// 那张验证码是否已作废（答没答对都用不了了，得换一张；其余已填的内容不丢）。
/// 「操作太频繁」时图还有效：服务端在核销之前就拦了。
bool captchaStaleAfter(String code) => code == 'captcha_required' || code == 'captcha_invalid';

/// 登录被拒的原因是不是「账号在审核中 / 申请未通过」——是的话用一句说明代替红字。
bool isReviewStatus(String code) => code == 'registration_pending' || code == 'registration_rejected';

/// 这一次注册提交是不是变成了「申请已提交」（需审核那档，没建号）。
bool isRegisterPending(String code) => code == 'registration_pending';

/// 说明条该用红的还是琥珀的：申请未通过 = 红，还在审核中 = 琥珀。
bool isRejection(String code) => code == 'registration_rejected';
