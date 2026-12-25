# -*- coding: utf-8 -*-
"""Round31 iOS PWA（方案 A）：从 icon-512 生成 apple-touch-icon 180×180。

iOS 加屏图标由系统自行裁圆角，不能带透明角（会渲染成黑块）——垫上图标主色
#105775 全幅铺底，圆角矩形融进底色成为满幅蓝底。跑一次即可，产物入库：
    python tools/gen-apple-icon.py
"""
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "frontend" / "icon-512.png"
DEST = ROOT / "frontend" / "apple-touch-icon.png"
SIZE = 180
BG = (16, 87, 117, 255)  # 与图标 SVG 的 #105775 一致

icon = Image.open(SRC).convert("RGBA").resize((SIZE, SIZE), Image.LANCZOS)
canvas = Image.new("RGBA", (SIZE, SIZE), BG)
canvas.alpha_composite(icon)
canvas.convert("RGB").save(DEST, "PNG")
print(f"OK {DEST.relative_to(ROOT)} ({SIZE}x{SIZE})")
