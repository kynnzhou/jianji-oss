import fs from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import { pathToFileURL } from 'node:url';
import { chromium } from 'playwright';

const root = path.resolve(import.meta.dirname, '..');
const assetDir = path.join(root, 'assets', 'windows');
const sizes = [16, 24, 32, 48, 64, 128, 256];
const edgeCandidates = [
  path.join(process.env['ProgramFiles(x86)'] || '', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
  path.join(process.env.ProgramFiles || '', 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
];
const edge = edgeCandidates.find(candidate => candidate && fs.existsSync(candidate));
if (!edge) throw new Error('未找到 Microsoft Edge，无法从 SVG 生成 Windows ICO。');

function makeIco(images) {
  const headerSize = 6 + images.length * 16;
  const header = Buffer.alloc(headerSize);
  header.writeUInt16LE(0, 0);
  header.writeUInt16LE(1, 2);
  header.writeUInt16LE(images.length, 4);
  let offset = headerSize;
  images.forEach(({ size, png }, index) => {
    const base = 6 + index * 16;
    header.writeUInt8(size === 256 ? 0 : size, base);
    header.writeUInt8(size === 256 ? 0 : size, base + 1);
    header.writeUInt8(0, base + 2);
    header.writeUInt8(0, base + 3);
    header.writeUInt16LE(1, base + 4);
    header.writeUInt16LE(32, base + 6);
    header.writeUInt32LE(png.length, base + 8);
    header.writeUInt32LE(offset, base + 12);
    offset += png.length;
  });
  return Buffer.concat([header, ...images.map(item => item.png)]);
}

async function renderIcon(browser, source, target) {
  const images = [];
  for (const size of sizes) {
    const page = await browser.newPage({ viewport: { width: size, height: size }, deviceScaleFactor: 1 });
    await page.goto(pathToFileURL(source).href);
    await page.evaluate(() => {
      const svg = document.documentElement.localName === 'svg'
        ? document.documentElement
        : document.querySelector('svg');
      svg.setAttribute('width', '100%');
      svg.setAttribute('height', '100%');
      svg.style.cssText = 'display:block;margin:0;background:transparent;overflow:hidden';
    });
    const png = await page.screenshot({ type: 'png', omitBackground: true });
    await page.close();
    if (png.readUInt32BE(0) !== 0x89504e47) throw new Error(`${source} 的 ${size}px PNG 无效`);
    images.push({ size, png });
  }
  fs.writeFileSync(target, makeIco(images));
}

const browser = await chromium.launch({ executablePath: edge, headless: true });
try {
  await renderIcon(browser, path.join(assetDir, 'jianji-installer.svg'), path.join(assetDir, 'jianji-installer.ico'));
  await renderIcon(browser, path.join(assetDir, 'jianji-shortcut.svg'), path.join(assetDir, 'jianji-shortcut.ico'));
} finally {
  await browser.close();
}

for (const name of ['jianji-installer.ico', 'jianji-shortcut.ico']) {
  const file = path.join(assetDir, name);
  const data = fs.readFileSync(file);
  if (data.readUInt16LE(2) !== 1 || data.readUInt16LE(4) !== sizes.length) throw new Error(`${name} 的 ICO 目录无效`);
  console.log(`[ok] ${name} · ${sizes.join('/')}px · ${data.length} bytes`);
}
