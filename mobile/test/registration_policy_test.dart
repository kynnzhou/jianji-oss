// Round68 注册方式（仅邀请 / 需管理员审核 / 自由注册）在安卓上的口径守卫（AGENTS 12）。
// 「注册页长什么样」「提交前查什么」「被拒后怎么补手」都只在 core/registration_policy.dart 判一次——
// 这里钉住每条判断，并核对错误码、文案与设计稿、后端一致。
// 运行：flutter test test/registration_policy_test.dart
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'package:jianji_mobile/core/registration_policy.dart';

const _invite = RegistrationPolicy(mode: 'invite', hasUsers: true, captcha: false);
const _inviteFresh = RegistrationPolicy(mode: 'invite', hasUsers: false, captcha: false);
const _approve = RegistrationPolicy(mode: 'approve', hasUsers: true, captcha: true);
const _open = RegistrationPolicy(mode: 'open', hasUsers: true, captcha: true);

/// 设计稿只存在于私有开发仓（开源仓不带 design/）：不在就跳过，不凭空变红。
String? _draft() {
  final f = File('../design/round68-mobile-register.html');
  return f.existsSync() ? f.readAsStringSync() : null;
}

void main() {
  group('注册页长什么样', () {
    test('没取到注册方式 = 上一版的样子（邀请码框、没有验证码）', () {
      final spec = registerFormSpec(null);
      expect(spec.note, RegisterNote.none);
      expect(spec.captcha, isFalse);
      expect(spec.noteField, isFalse);
      expect(spec.inviteField, isTrue);
      expect(spec.submitLabel, '创建并进入');
    });

    test('仅邀请：顶部说明 + 邀请码框，没有验证码', () {
      final spec = registerFormSpec(_invite);
      expect(spec.note, RegisterNote.inviteOnly);
      expect(spec.captcha, isFalse);
      expect(spec.inviteField, isTrue);
      expect(spec.submitLabel, '创建并进入');
    });

    test('新装、还没有账号的服务器不显示「只接受邀请」——第一位就是要建的管理员', () {
      expect(registerFormSpec(_inviteFresh).note, RegisterNote.none);
    });

    test('需审核：说明 + 验证码 + 申请说明 +「提交申请」', () {
      final spec = registerFormSpec(_approve);
      expect(spec.note, RegisterNote.needsApproval);
      expect(spec.captcha, isTrue);
      expect(spec.noteField, isTrue);
      expect(spec.inviteField, isFalse);
      expect(spec.submitLabel, '提交申请');
    });

    test('自由注册：验证码、没有申请说明、没有邀请码框', () {
      final spec = registerFormSpec(_open);
      expect(spec.note, RegisterNote.none);
      expect(spec.captcha, isTrue);
      expect(spec.noteField, isFalse);
      expect(spec.inviteField, isFalse);
      expect(spec.submitLabel, '创建并进入');
    });

    test('注册方式里的验证码开关由服务端说：需审核那档也可能不要验证码', () {
      expect(registerFormSpec(const RegistrationPolicy(mode: 'approve', hasUsers: true, captcha: false)).captcha, isFalse);
    });

    test('接口数据解析：缺字段按保守值', () {
      final p = RegistrationPolicy.fromJson({'ok': true, 'mode': 'open', 'hasUsers': true, 'captcha': 1});
      expect(p.mode, 'open');
      expect(p.hasUsers, isTrue);
      expect(p.captcha, isFalse, reason: '类型不对就不显示验证码，提交时听服务端的');
      expect(RegistrationPolicy.fromJson(const {}).mode, 'invite');
    });
  });

  group('提交前的本地检查', () {
    test('不要验证码的档不拦', () {
      for (final spec in [registerFormSpec(_invite), registerFormSpec(null)]) {
        expect(registerProblem(spec, captchaReady: false, captchaAnswer: ''), isNull);
      }
    });

    test('图还没加载出来 / 验证码没填', () {
      final need = registerFormSpec(_approve);
      expect(registerProblem(need, captchaReady: false, captchaAnswer: 'k7km'), '验证码还没加载出来：请点一下图片重试');
      expect(registerProblem(need, captchaReady: true, captchaAnswer: '  '), '请输入验证码');
      expect(registerProblem(need, captchaReady: true, captchaAnswer: ' k7km '), isNull);
    });
  });

  group('被拒后的补手', () {
    test('invite_only：进页面时没拿到「只接受邀请」，现在按它重画', () {
      final next = policyAfterRegisterFailure(null, 'invite_only');
      expect(next?.mode, 'invite');
      expect(next?.hasUsers, isTrue);
      expect(registerFormSpec(next).note, RegisterNote.inviteOnly);
      expect(registerFormSpec(next).captcha, isFalse);
    });

    test('captcha_required / captcha_invalid：页面上还没有验证码时当场亮出来', () {
      final fromNull = policyAfterRegisterFailure(null, 'captcha_required');
      expect(fromNull?.captcha, isTrue);
      expect(fromNull?.mode, 'open', reason: '没取到注册方式就按自由注册的样子亮出验证码；真要审核，提交后服务端会说');
      expect(registerFormSpec(fromNull).note, RegisterNote.none);

      final fromInvite = policyAfterRegisterFailure(_invite, 'captcha_invalid');
      expect(fromInvite?.captcha, isTrue);
      expect(fromInvite?.mode, 'open', reason: '服务端现在要验证码 = 已经不是「仅邀请」那一档，不能留着「只接受邀请」的说明');
      expect(registerFormSpec(fromInvite).inviteField, isFalse);
      expect(registerFormSpec(fromInvite).note, RegisterNote.none);

      final fromApprove = policyAfterRegisterFailure(
          const RegistrationPolicy(mode: 'approve', hasUsers: true, captcha: false), 'captcha_required');
      expect(fromApprove?.mode, 'approve', reason: '原来登记的是「需审核」：申请说明留着');
      expect(registerFormSpec(fromApprove).noteField, isTrue);
    });

    test('页面上已经有验证码：维持原样，只换图', () {
      expect(policyAfterRegisterFailure(_approve, 'captcha_invalid'), isNull);
      expect(policyAfterRegisterFailure(_open, 'captcha_required'), isNull);
    });

    test('其余错误码维持原样', () {
      for (final code in ['registration_pending', 'registration_rejected', 'rate_limited', 'name_taken', '']) {
        expect(policyAfterRegisterFailure(_approve, code), isNull, reason: code);
        expect(policyAfterRegisterFailure(null, code), isNull, reason: code);
      }
    });

    test('哪些错误码之后旧图作废', () {
      expect(captchaStaleAfter('captcha_invalid'), isTrue);
      expect(captchaStaleAfter('captcha_required'), isTrue);
      expect(captchaStaleAfter('rate_limited'), isFalse, reason: '服务端在核销之前就拦了，图还有效');
      expect(captchaStaleAfter('registration_pending'), isFalse);
      expect(captchaStaleAfter(''), isFalse);
    });
  });

  group('登录被拒的归类', () {
    test('审核中 / 未通过走说明条，其余走红字', () {
      expect(isReviewStatus('registration_pending'), isTrue);
      expect(isReviewStatus('registration_rejected'), isTrue);
      expect(isReviewStatus(''), isFalse);
      expect(isReviewStatus('rate_limited'), isFalse);
    });

    test('未通过 = 红色，审核中 = 琥珀色；提交后变成「申请已提交」只认 pending', () {
      expect(isRejection('registration_rejected'), isTrue);
      expect(isRejection('registration_pending'), isFalse);
      expect(isRegisterPending('registration_pending'), isTrue);
      expect(isRegisterPending('registration_rejected'), isFalse, reason: '被拒不等于提交成功');
    });
  });

  test('验证码响应缺 id 或图片算不完整', () {
    expect(CaptchaChallenge.fromJson(const {'id': 'a', 'png': 'AAAA'}).id, 'a');
    expect(() => CaptchaChallenge.fromJson(const {'id': 'a'}), throwsFormatException);
    expect(() => CaptchaChallenge.fromJson(const {'png': 'AAAA'}), throwsFormatException);
    expect(() => CaptchaChallenge.fromJson(const {}), throwsFormatException);
  });

  test('文案与设计稿一字不差（网页端有同样的守卫，两端不掉队）', () {
    final html = _draft();
    if (html == null) {
      markTestSkipped('这份检出里没有 design/ 目录');
      return;
    }
    for (final text in [
      registerNoteText(RegisterNote.inviteOnly),
      '提交后需要', // 设计稿里「管理员审核」带加粗标记，分两段核对
      '，通过后才能登录。',
      '已有用户的服务器需管理员邀请链接开通；留空则联系管理员',
      '给管理员看的一句话，可不填',
      '看不清？换一张',
      '不区分大小写',
      '提交申请',
      '创建并进入',
      '已有账号？返回登录',
      '申请已提交',
      '管理员审核通过后，用刚才设置的账号和密码就能登录。',
      '审核期间尝试登录，会看到「正在等待管理员审核」。',
      '返回登录',
    ]) {
      expect(html, contains(text), reason: '设计稿里找不到：$text');
    }
  });

  test('错误码与响应头名跟后端对得上（安卓读小写头名，后端写的是大小写混合）', () {
    final backend = ['../backend/main.py', '../backend/registration.py', '../backend/captcha.py']
        .where((p) => File(p).existsSync())
        .map((p) => File(p).readAsStringSync())
        .toList();
    if (backend.length != 3) {
      markTestSkipped('这份检出里没有 backend/ 目录');
      return;
    }
    final all = backend.join('\n');
    expect(all, contains('X-Jianji-Error-Code'));
    for (final code in ['invite_only', 'captcha_required', 'captcha_invalid', 'registration_pending', 'registration_rejected']) {
      expect(all, contains('"$code"'), reason: '后端没有发过这个错误码：$code');
    }
    final api = File('lib/core/api_client.dart').readAsStringSync();
    expect(api, contains("headers.value('x-jianji-error-code')"));
  });
}
