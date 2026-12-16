// Round51（第二批）安卓侧接线守卫：同步请求带客户端标记 + 不带「不参与 AI」字段。
//
// 1. 历史版本要显示每一版「来自哪里」：网页与安卓发给服务端的保存内容长得一模一样，服务端分不出来，
//    两端各带一个标记（client: 'android' / 'web'）。不带标记的旧客户端记为「来源未记录」。
// 2. 「不参与 AI」是单篇开关，服务端口径是「同步载荷不带 aiExcluded 字段 = 不修改」。安卓本批只保证
//    同步不会把这个开关冲掉（界面下一批），所以 toUpsertJson 里不能出现 aiExcluded——出现并带 false
//    就会把用户在网页端设好的开关清掉。
import 'dart:io';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('安卓同步请求带 client 标记', () {
    final src = File('lib/core/api_client.dart').readAsStringSync();
    expect(src, contains("'client': 'android',"), reason: '服务端靠这个标记记「来自 安卓端」');
  });

  test('安卓回写笔记时不带 aiExcluded（不带 = 服务端不修改「不参与 AI」开关）', () {
    final src = File('lib/core/models.dart').readAsStringSync();
    final body = src.substring(
      src.indexOf('Map<String, dynamic> toUpsertJson()'),
      src.indexOf('class NotebookDto'),
    );
    expect(body, isNot(contains('aiExcluded')), reason: '带了 false 会把网页端设好的开关冲掉');
  });
}
