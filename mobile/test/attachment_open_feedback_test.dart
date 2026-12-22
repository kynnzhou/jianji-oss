// 2026-12-22 飞牛商店审核整改配套：「应用内打开附件」的界面反馈守卫。
// 下载中一条提示、成功后收起、失败按原因提示且 4 秒自动消失；页面上别的提示不被误收；
// 页面没有提示层时照样把文件打开；上一次没完成前再点忽略。
import 'dart:async';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/attachment_open.dart';
import 'package:jianji_mobile/core/attachment_open_feedback.dart';
import 'package:material_ui/material_ui.dart';

const _url = 'http://192.168.0.30:8000/attachments/202612/0123456789abcdef0123456789abcdef.pdf';

File _file() => File('/tmp/whatever.pdf');

/// 触发点：一个按钮，点了就调用被测函数（模拟正文里的附件链接）。
Widget _host(Future<void> Function(BuildContext context) onTap) => MaterialApp(
      home: Scaffold(
        body: Builder(builder: (context) => TextButton(onPressed: () => onTap(context), child: const Text('打开附件'))),
      ),
    );

Finder _snack(String text) => find.descendant(of: find.byType(SnackBar), matching: find.text(text));

void main() {
  tearDown(debugResetAttachmentOpenInFlight);

  testWidgets('下载中显示「正在打开附件…」，成功后收起', (tester) async {
    final gate = Completer<File>();
    final opened = <File>[];
    String? result;
    await tester.pumpWidget(_host((context) async {
      result = await openAttachmentWithFeedback(context,
          attachmentUrl: Uri.parse(_url),
          download: (_) => gate.future,
          open: (f) async => opened.add(f));
    }));
    await tester.tap(find.text('打开附件'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(_snack(attachmentBusyText), findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsOneWidget);
    expect(result, isNull, reason: '下载没完成前函数不返回');

    gate.complete(_file());
    await tester.pumpAndSettle();
    expect(opened.single.path, _file().path, reason: '下载完就交给系统打开');
    expect(result, isNull, reason: '成功没有失败原因');
    expect(find.byType(SnackBar), findsNothing, reason: '成功后提示收起');
  });

  testWidgets('失败按原因提示，4 秒后自动消失', (tester) async {
    String? result;
    await tester.pumpWidget(_host((context) async {
      result = await openAttachmentWithFeedback(context,
          attachmentUrl: Uri.parse(_url),
          download: (_) async => throw AttachmentOpenFailure('附件不存在或无权查看'),
          open: (_) async => fail('下载失败就不该打开'));
    }));
    await tester.tap(find.text('打开附件'));
    await tester.pumpAndSettle();
    expect(result, '附件不存在或无权查看');
    expect(_snack(attachmentBusyText), findsNothing, reason: '下载中的提示被失败提示取代');
    final bar = tester.widget<SnackBar>(find.byType(SnackBar));
    // 直接钉设计值（设计稿：失败提示 4 秒自动消失），别拿常量跟常量比
    expect(bar.duration, const Duration(seconds: 4));
    expect((bar.content as Text).data, '附件不存在或无权查看');

    await tester.pump(const Duration(seconds: 3));
    expect(find.byType(SnackBar), findsOneWidget, reason: '3 秒时还在');
    await tester.pump(const Duration(seconds: 2));
    await tester.pumpAndSettle();
    expect(find.byType(SnackBar), findsNothing, reason: '过了 4 秒自动消失');
  });

  testWidgets('系统里没有能打开的应用，也是一条带原因的提示', (tester) async {
    await tester.pumpWidget(_host((context) => openAttachmentWithFeedback(context,
          attachmentUrl: Uri.parse(_url),
          download: (_) async => _file(),
          open: (_) async => throw AttachmentOpenFailure('没有能打开这类文件的应用'))));
    await tester.tap(find.text('打开附件'));
    await tester.pumpAndSettle();
    expect(_snack('没有能打开这类文件的应用'), findsOneWidget);
  });

  testWidgets('意料之外的异常也转成一句话，不把原始错误甩给用户', (tester) async {
    String? result;
    await tester.pumpWidget(_host((context) async {
      result = await openAttachmentWithFeedback(context,
          attachmentUrl: Uri.parse(_url),
          download: (_) async => throw StateError('boom'),
          open: (_) async {});
    }));
    await tester.tap(find.text('打开附件'));
    await tester.pumpAndSettle();
    expect(result, startsWith('附件打开失败：'));
    expect(find.textContaining('附件打开失败：'), findsOneWidget);
  });

  testWidgets('页面上没有提示层时照样打开文件，不抛错', (tester) async {
    // 不套 MaterialApp：拿不到任何提示层，验证「没有提示也照常打开」这条分支。
    final opened = <File>[];
    String? result;
    await tester.pumpWidget(GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: () async {
        final context = tester.element(find.byType(GestureDetector));
        result = await openAttachmentWithFeedback(context,
            attachmentUrl: Uri.parse(_url), download: (_) async => _file(), open: (f) async => opened.add(f));
      },
      child: const SizedBox(width: 200, height: 100),
    ));
    await tester.tap(find.byType(GestureDetector));
    await tester.pumpAndSettle();
    expect(opened, hasLength(1));
    expect(result, isNull);
  });

  testWidgets('提示条已被页面清掉时，收起不报错、失败提示照常给出', (tester) async {
    final gate = Completer<File>();
    late BuildContext pageContext;
    await tester.pumpWidget(_host((context) async {
      pageContext = context;
      await openAttachmentWithFeedback(context,
          attachmentUrl: Uri.parse(_url),
          download: (_) => gate.future,
          open: (_) async => throw AttachmentOpenFailure('没有能打开这类文件的应用'));
    }));
    await tester.tap(find.text('打开附件'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    ScaffoldMessenger.of(pageContext).clearSnackBars(); // 别的流程清了提示
    await tester.pumpAndSettle();
    gate.complete(_file());
    await tester.pumpAndSettle();
    expect(_snack('没有能打开这类文件的应用'), findsOneWidget);
  });

  testWidgets('上一次还没完成时再点，忽略这一次（提示条还在）', (tester) async {
    final gate = Completer<File>();
    var downloads = 0;
    await tester.pumpWidget(_host((context) => openAttachmentWithFeedback(context,
          attachmentUrl: Uri.parse(_url), download: (_) { downloads++; return gate.future; }, open: (_) async {})));
    await tester.tap(find.text('打开附件'));
    await tester.pump();
    await tester.tap(find.text('打开附件'));
    await tester.pump();
    expect(downloads, 1);
    expect(_snack(attachmentBusyText), findsOneWidget);
    gate.complete(_file());
    await tester.pumpAndSettle();
    // 完成后计数归零：下一次点击照常处理
    await tester.tap(find.text('打开附件'));
    await tester.pump();
    expect(downloads, 2);
    await tester.pumpAndSettle();
    expect(find.byType(SnackBar), findsNothing);
  });
}
