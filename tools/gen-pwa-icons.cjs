/* 品牌 mark 单源栅格化（C1「一笔 K✓」，Round40 拍板；零依赖，Node 内置 zlib）
 *
 * 符号几何（64 设计栅格，笔画宽 7，圆端）：
 *   - 竖笔（笔杆）  (17.5,15)-(17.5,49)
 *   - 对勾短臂      (28.5,32)-(36,41)
 *   - 对勾长臂      (36,41)-(46.5,17)
 *   两笔斜画合成 ✓——K 的臂即「记下了」；光学中心已对齐 (32,32)。
 * 产物（同一 master 降采样，保证全密度像素一致）：
 *   frontend/icon-192.png / icon-512.png        PWA（圆角蓝底 + 白 K✓，角外透明）
 *   clipper/icons/icon16/48/128.png             剪藏扩展
 *   mobile .../mipmap-{dpi}/ic_launcher.png     安卓遗留密度（adaptive 见 res 另件）
 *   mobile .../drawable-nodpi/widget_ke.png     速记 widget 符号（透明底蓝 K✓）
 * apple-touch-icon 由 tools/gen-apple-icon.py 从 icon-512 派生，跑本脚本后重跑它。
 */
const zlib = require('zlib');
const fs = require('fs');
const path = require('path');

const BLUE = [0x00, 0x71, 0xe3];
const WHITE = [255, 255, 255];
const M = 24;          // 主栅格倍数（64 → 1536）
const SS = 3;          // 超采样
const MASTER = 64 * M;
const ROOT = path.resolve(__dirname, '..');

// ---- 形状判定（设计坐标系 0-64）----
function inRoundRect(x, y, x0, y0, x1, y1, r) {
  if (x < x0 || x > x1 || y < y0 || y > y1) return false;
  const cx = Math.min(Math.max(x, x0 + r), x1 - r);
  const cy = Math.min(Math.max(y, y0 + r), y1 - r);
  const dx = x - cx, dy = y - cy;
  return dx * dx + dy * dy <= r * r;
}
function inCapsule(x, y, x1, y1, x2, y2, w) {
  const vx = x2 - x1, vy = y2 - y1;
  const wx = x - x1, wy = y - y1;
  const c1 = vx * wx + vy * wy;
  if (c1 <= 0) return wx * wx + wy * wy <= (w / 2) * (w / 2);
  const c2 = vx * vx + vy * vy;
  if (c2 <= c1) { const dx = x - x2, dy = y - y2; return dx * dx + dy * dy <= (w / 2) * (w / 2); }
  const t = c1 / c2;
  const px = x1 + t * vx, py = y1 + t * vy;
  const dx = x - px, dy = y - py;
  return dx * dx + dy * dy <= (w / 2) * (w / 2);
}
const STROKE_W = 7;
const inMark = (x, y) =>
  inCapsule(x, y, 17.5, 15, 17.5, 49, STROKE_W) ||
  inCapsule(x, y, 28.5, 32, 36, 41, STROKE_W) ||
  inCapsule(x, y, 36, 41, 46.5, 17, STROKE_W);

// ---- 主栅格渲染 ----
function renderMaster(coverage) {
  const buf = Buffer.alloc(MASTER * MASTER * 4);
  for (let py = 0; py < MASTER; py++) {
    for (let px = 0; px < MASTER; px++) {
      const [r, g, b, a] = coverage(px / M + 0.5 / M, py / M + 0.5 / M);
      const o = (py * MASTER + px) * 4;
      buf[o] = a > 0 ? Math.round(r * 255 / (a || 1)) : 0;
      buf[o + 1] = a > 0 ? Math.round(g * 255 / (a || 1)) : 0;
      buf[o + 2] = a > 0 ? Math.round(b * 255 / (a || 1)) : 0;
      buf[o + 3] = Math.round(a);
    }
  }
  return buf;
}
// 圆角蓝底 + 白 K✓（角外透明）
const tileCoverage = (x, y) => {
  let r = 0, g = 0, b = 0, a = 0;
  const step = 1 / SS / M;
  for (let i = 0; i < SS; i++) for (let j = 0; j < SS; j++) {
    const sx = x + (i + 0.5) * step - 0.5 / M;
    const sy = y + (j + 0.5) * step - 0.5 / M;
    if (inRoundRect(sx, sy, 0, 0, 64, 64, 14.4)) {
      const c = inMark(sx, sy) ? WHITE : BLUE;
      r += c[0]; g += c[1]; b += c[2]; a += 255;
    }
  }
  const n = SS * SS;
  return [r / n, g / n, b / n, a / n];
};
// 透明底 + 蓝 K✓（widget 用）
const symbolCoverage = (x, y) => {
  let r = 0, g = 0, b = 0, a = 0;
  const step = 1 / SS / M;
  for (let i = 0; i < SS; i++) for (let j = 0; j < SS; j++) {
    const sx = x + (i + 0.5) * step - 0.5 / M;
    const sy = y + (j + 0.5) * step - 0.5 / M;
    if (inMark(sx, sy)) { r += 0; g += 0x71; b += 0xe3; a += 255; }
  }
  const n = SS * SS;
  return [r / n, g / n, b / n, a / n];
};

const tileMaster = renderMaster(tileCoverage);
const symbolMaster = renderMaster(symbolCoverage);

// ---- 盒式降采样 ----
function boxDownsample(master, size) {
  const f = MASTER / size;
  const out = Buffer.alloc(size * size * 4);
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
    let r = 0, g = 0, b = 0, a = 0;
    const y0 = Math.floor(y * f), y1 = Math.min(Math.floor((y + 1) * f), MASTER);
    const x0 = Math.floor(x * f), x1 = Math.min(Math.floor((x + 1) * f), MASTER);
    let n = 0;
    for (let sy = y0; sy < y1; sy++) for (let sx = x0; sx < x1; sx++) {
      const o = (sy * MASTER + sx) * 4;
      r += master[o]; g += master[o + 1]; b += master[o + 2]; a += master[o + 3]; n++;
    }
    const o = (y * size + x) * 4;
    if (n > 0 && a > 0) {
      out[o] = Math.round(r / n * (n * 255) / (a || 1) > 255 ? 255 : r / n * (n * 255) / (a || 1));
      out[o + 1] = Math.round(g / n * (n * 255) / (a || 1) > 255 ? 255 : g / n * (n * 255) / (a || 1));
      out[o + 2] = Math.round(b / n * (n * 255) / (a || 1) > 255 ? 255 : b / n * (n * 255) / (a || 1));
      out[o + 3] = Math.round(a / n);
    }
  }
  return out;
}

// ---- PNG 编码 ----
const CRC_TABLE = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function chunk(type, data) {
  const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
  const td = Buffer.concat([Buffer.from(type, 'ascii'), data]);
  const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(td));
  return Buffer.concat([len, td, crc]);
}
function encodePNG(rgba, size) {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(size, 0); ihdr.writeUInt32BE(size, 4);
  ihdr[8] = 8; ihdr[9] = 6; ihdr[10] = 0; ihdr[11] = 0; ihdr[12] = 0;
  const raw = Buffer.alloc(size * (size * 4 + 1));
  for (let y = 0; y < size; y++) {
    raw[y * (size * 4 + 1)] = 0;
    rgba.copy(raw, y * (size * 4 + 1) + 1, y * size * 4, (y + 1) * size * 4);
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', ihdr),
    chunk('IDAT', zlib.deflateSync(raw, { level: 9 })),
    chunk('IEND', Buffer.alloc(0)),
  ]);
}

function emit(master, size, rel) {
  const png = encodePNG(boxDownsample(master, size), size);
  const out = path.join(ROOT, rel);
  fs.writeFileSync(out, png);
  console.log(`${rel}: ${png.length} bytes`);
}

const RES = path.join('mobile', 'android', 'app', 'src', 'main', 'res');
// PWA（manifest.json 引用名不变）
emit(tileMaster, 192, path.join('frontend', 'icon-192.png'));
emit(tileMaster, 512, path.join('frontend', 'icon-512.png'));
// 剪藏扩展（clipper/manifest.json 引用名不变）
emit(tileMaster, 16, path.join('clipper', 'icons', 'icon16.png'));
emit(tileMaster, 48, path.join('clipper', 'icons', 'icon48.png'));
emit(tileMaster, 128, path.join('clipper', 'icons', 'icon128.png'));
// 安卓遗留 launcher 密度（API<26 回退；26+ 走 mipmap-anydpi-v26 adaptive）
const densities = [['mdpi', 48], ['hdpi', 72], ['xhdpi', 96], ['xxhdpi', 144], ['xxxhdpi', 192]];
for (const [dpi, size] of densities) emit(tileMaster, size, path.join(RES, `mipmap-${dpi}`, 'ic_launcher.png'));
// 速记 widget 符号（透明底蓝 K✓）
emit(symbolMaster, 192, path.join(RES, 'drawable-nodpi', 'widget_ke.png'));
// 飞牛 FPK 图标（manifest desktop_uidir=ui；根 ICON* 供平台索引，ui/images 供桌面入口；
// 1.0.35 换标时漏盘此目录、仍是旧纸形——1.0.36 起随包更新）
emit(tileMaster, 64, path.join('packaging', 'fnos', 'ICON.PNG'));
emit(tileMaster, 256, path.join('packaging', 'fnos', 'ICON_256.PNG'));
emit(tileMaster, 256, path.join('packaging', 'fnos', 'app', 'ui', 'images', 'icon_256.png'));
emit(tileMaster, 64, path.join('packaging', 'fnos', 'app', 'ui', 'images', 'icon_64.png'));
console.log('OK 全部产物已写出');
