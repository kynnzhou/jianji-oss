# -*- coding: utf-8 -*-
"""图片编码的小工具——纯标准库，不引 Pillow。

rgb_png 原先长在 importers.py 里（PDF 扫描页转图用）；Round68 图片验证码也要把像素编成 PNG，
两处共用就挪到这里单一数据源（规则 11），importers 与 captcha 都从这儿引。
"""
from __future__ import annotations

import struct
import zlib


def rgb_png(width: int, height: int, rgb: bytes) -> bytes:
    """把 RGB24 原始像素（每行 width*3 字节、共 height 行、无行填充）编成 PNG。

    8 位真彩色、不隔行；每行前加一个滤波类型字节 0（None）。"""
    if width <= 0 or height <= 0:
        raise ValueError("empty image")
    if len(rgb) < width * height * 3:
        raise ValueError("pixel buffer shorter than width*height*3")

    stride = width * 3
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # PNG filter type 0 (None)
        start = y * stride
        raw.extend(rgb[start:start + stride])

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b"")
