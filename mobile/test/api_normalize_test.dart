import 'package:flutter_test/flutter_test.dart';
import 'package:jianji_mobile/core/api_client.dart';

void main() {
  group('normalizeBaseUrl（Round31：全角标点/数字收口）', () {
    test('全角冒号（既有行为不回归）', () {
      expect(JianjiApi.normalizeBaseUrl('http：//192.168.0.30：18000'),
          'http://192.168.0.30:18000');
    });

    test('全角句号+全角冒号（1.0.27 实机「网络异常：unknown」根因）', () {
      expect(JianjiApi.normalizeBaseUrl('192。168。0。30：18000'),
          'http://192.168.0.30:18000');
    });

    test('全角数字', () {
      expect(JianjiApi.normalizeBaseUrl('１９２。１６８。０。３０'),
          'http://192.168.0.30');
    });

    test('全角斜杠/全角空格/内部空格', () {
      expect(JianjiApi.normalizeBaseUrl('http／／192.168.0.30:18000'),
          'http://192.168.0.30:18000');
      expect(JianjiApi.normalizeBaseUrl(' http://192.168.0.30:18000 '),
          'http://192.168.0.30:18000');
      expect(JianjiApi.normalizeBaseUrl('http://192. 168.0.30:18000'),
          'http://192.168.0.30:18000');
    });

    test('缺 scheme 补 http://（既有行为不回归）', () {
      expect(JianjiApi.normalizeBaseUrl('192.168.0.30:8000'),
          'http://192.168.0.30:8000');
    });

    test('规范半角输入原样通过', () {
      expect(JianjiApi.normalizeBaseUrl('https://example.com:443'),
          'https://example.com:443');
    });
  });
}
