import 'package:material_ui/material_ui.dart';

import '../../core/api_client.dart';
import '../../core/registration_policy.dart';
import '../../core/theme.dart';
import 'auth_shell.dart';
import 'captcha_field.dart';

/// 注册页在「确认密码」下面的部分（Round68）：按注册方式变——仅邀请 = 邀请码框；
/// 需审核 / 自由注册 = 图片验证码（需审核多一个申请说明）。
/// 表单长什么样只问 RegisterFormSpec（core/registration_policy.dart）；验证码那一行在 captcha_field.dart。

/// 注册页顶部那句说明：这台服务器怎么才能注册，进来就说清。
class RegisterModeBanner extends StatelessWidget {
  const RegisterModeBanner({super.key, required this.note});

  final RegisterNote note;

  @override
  Widget build(BuildContext context) => AuthBanner(
        text: registerNoteText(note),
        bold: '管理员审核',
        icon: note == RegisterNote.inviteOnly ? Icons.error_outline : Icons.schedule_outlined,
        tone: note == RegisterNote.inviteOnly ? AuthBannerTone.warn : AuthBannerTone.info,
      );
}

/// 登录时账号在审核中（琥珀）/ 申请未通过（红）：出现在原来红字的位置，文字是后端给的整句。
class LoginStatusBanner extends StatelessWidget {
  const LoginStatusBanner({super.key, required this.failure});

  final ApiFailure failure;

  @override
  Widget build(BuildContext context) {
    final rejected = isRejection(failure.code);
    return AuthBanner(
      text: failure.message,
      bold: '管理员审核',
      icon: rejected ? Icons.error_outline : Icons.schedule_outlined,
      tone: rejected ? AuthBannerTone.bad : AuthBannerTone.warn,
      top: 14,
    );
  }
}

/// 「申请说明」：给管理员看的一句话，可不填（只有「需管理员审核」那档才有）。
class RegisterNoteField extends StatelessWidget {
  const RegisterNoteField({super.key, required this.controller});

  final TextEditingController controller;

  @override
  Widget build(BuildContext context) => TextFormField(
        controller: controller,
        minLines: 2,
        maxLines: 3,
        maxLength: 200,
        textCapitalization: TextCapitalization.sentences,
        decoration: const InputDecoration(
          hintText: '申请说明',
          helperText: '给管理员看的一句话，可不填',
          helperMaxLines: 2,
          counter: SizedBox.shrink(),
        ),
      );
}

/// 注册页在「确认密码」下面的部分，按 [spec] 变。
class RegisterExtras extends StatelessWidget {
  const RegisterExtras({
    super.key,
    required this.spec,
    required this.captcha,
    required this.note,
    required this.invite,
    required this.onDone,
  });

  final RegisterFormSpec spec;
  final CaptchaController captcha;
  final TextEditingController note;
  final TextEditingController invite;

  /// 最后一个单行输入框上按「完成」= 提交表单。
  final VoidCallback onDone;

  @override
  Widget build(BuildContext context) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (spec.inviteField)
            TextFormField(
              controller: invite,
              textInputAction: TextInputAction.done,
              onFieldSubmitted: (_) => onDone(),
              decoration: const InputDecoration(
                hintText: '邀请码（可选）',
                helperText: '已有用户的服务器需管理员邀请链接开通；留空则联系管理员',
                helperMaxLines: 2,
              ),
            ),
          if (spec.captcha) ...[
            const SizedBox(height: 10),
            CaptchaField(captcha: captcha, onDone: onDone),
          ],
          if (spec.noteField) ...[
            const SizedBox(height: 10),
            RegisterNoteField(controller: note),
          ],
        ],
      );
}

/// 「需管理员审核」提交成功后的那一屏：没建号，等审核。
class PendingSubmittedPanel extends StatelessWidget {
  const PendingSubmittedPanel({super.key, required this.onBack});

  final VoidCallback onBack;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final ok = Theme.of(context).brightness == Brightness.dark ? JianjiTokens.darkOk : JianjiTokens.ok;
    return Padding(
      padding: const EdgeInsets.fromLTRB(4, 18, 4, 0),
      child: Column(children: [
        Container(
          width: 56,
          height: 56,
          decoration: BoxDecoration(shape: BoxShape.circle, color: ok.withValues(alpha: 0.16)),
          child: Icon(Icons.check, size: 28, color: ok),
        ),
        const SizedBox(height: 14),
        Text('申请已提交', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w600, color: scheme.onSurface)),
        const SizedBox(height: 6),
        Text(
          '管理员审核通过后，用刚才设置的账号和密码就能登录。\n审核期间尝试登录，会看到「正在等待管理员审核」。',
          textAlign: TextAlign.left,
          style: TextStyle(fontSize: 14, height: 1.7, color: scheme.onSurfaceVariant),
        ),
        const SizedBox(height: 18),
        TextButton(onPressed: onBack, child: const Text('返回登录')),
      ]),
    );
  }
}
