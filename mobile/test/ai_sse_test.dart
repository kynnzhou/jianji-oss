import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/api_client.dart';

void main() {
  group('AiSseDecoder（对齐服务端 _ai_sse_events 协议与 Web chat.js 解析）', () {
    test('完整帧一次到齐：sources → delta×2 → done', () {
      final dec = AiSseDecoder();
      final chunk = utf8.encode(
        'data: {"type":"sources","notes":[{"id":"a1","title":"周会纪要","notebookId":"nb1"}]}\n\n'
        'data: {"type":"delta","text":"你好"}\n\n'
        'data: {"type":"delta","text":"，世界"}\n\n'
        'data: {"type":"done"}\n\n',
      );
      final events = dec.push(chunk);
      expect(events, hasLength(4));
      expect(events[0], isA<AiSourcesEvent>());
      final src = (events[0] as AiSourcesEvent).notes.single;
      expect(src.id, 'a1');
      expect(src.title, '周会纪要');
      expect((events[1] as AiDeltaEvent).text, '你好');
      expect((events[2] as AiDeltaEvent).text, '，世界');
      expect(events[3], isA<AiDoneEvent>());
      expect(dec.flush(), isEmpty);
    });

    test('跨块截断：帧与 UTF-8 中文字符都被正确拼接', () {
      final dec = AiSseDecoder();
      final full = utf8.encode('data: {"type":"delta","text":"中文跨块"}\n\n');
      // 在 UTF-8 多字节中间切开，模拟网络分片
      final e1 = dec.push(Uint8List.fromList(full.sublist(0, 12)));
      expect(e1, isEmpty);
      final e2 = dec.push(Uint8List.fromList(full.sublist(12)));
      expect(e2, hasLength(1));
      expect((e2.single as AiDeltaEvent).text, '中文跨块');
    });

    test('错误事件下发文案；坏帧与注释行静默跳过', () {
      final dec = AiSseDecoder();
      final events = dec.push(utf8.encode(
        ': keep-alive 注释\n\n'
        'data: not-json\n\n'
        'data: {"type":"error","message":"生成失败：上游服务异常，请稍后重试"}\n\n',
      ));
      expect(events, hasLength(1));
      expect((events.single as AiErrorEvent).message, '生成失败：上游服务异常，请稍后重试');
    });

    test('无命中回复（仅 delta+done）与 flush 残尾兜底', () {
      final dec = AiSseDecoder();
      final events = dec.push(utf8.encode('data: {"type":"delta","text":"没有找到与问题相关的笔记。"}\n\n'));
      expect(events, hasLength(1));
      // 服务端漏发 \n\n 的残尾：flush 解出（残缺 JSON 则跳过）
      final tail = dec.push(utf8.encode('data: {"type":"done"}'));
      expect(tail, isEmpty);
      final flushed = dec.flush();
      expect(flushed, hasLength(1));
      expect(flushed.single, isA<AiDoneEvent>());
    });
  });
}
