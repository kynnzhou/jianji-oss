# -*- coding: utf-8 -*-
"""图片验证码（Round68）——简记自己出图、自己核销，不接第三方验证码服务。

为什么自己做：浏览器的安全策略禁止加载外部脚本（CSP script-src 'self'），内网、离线、国内访问
第三方验证码都不稳，还得把访问者的信息送给别人。挡的目标是「拿脚本批量刷注册」的机器人，
不是肯为一个自托管笔记站下功夫的定向攻击——所以一位 4 个字符、每位随机旋转、带干扰线的
点阵图够用：通用 OCR 读不稳，人一眼能认。

- 字符集不含易混的 0/O、1/I/L；答案不分大小写。
- 5 分钟有效；**核销即作废**——答对答错都算用掉，答错必须换一张（每次猜中的概率只有
  1/32⁴，多猜几次也刷不出吞吐，取图本身另有频率限制）。
- 图是纯标准库画的（不引 Pillow）：像素按点阵字库铺出来再逐位旋转，最后用 imgutil 编成 PNG。
- 验证码登记在进程内存里（单进程服务，与分享口令失败计数同一做法）；重启即清空，
  用户只是需要重新取一张。任何人拿不到答案的明文——接口只回图片字节。
"""
from __future__ import annotations

import base64
import math
import random
import secrets
import threading
import time

import imgutil

CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 32 个：去掉 I / O / 0 / 1
LENGTH = 4
TTL_MS = 5 * 60 * 1000
MAX_STORED = 2000  # 登记表上限（正常用量远到不了；到了就先清最老的，内存不被刷爆）

SCALE = 2                 # 画布倍率：图按 2 倍尺寸出（360×120），网页按 180×60 显示，高分屏上不糊
WIDTH, HEIGHT = 180 * SCALE, 60 * SCALE

# 5×7 点阵字库（每行 5 位、共 7 行，"1" 是笔画）
_FONT = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "10101", "01010"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "10001", "01010", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11111", "00010", "00100", "00010", "00001", "10001", "01110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
}
assert set(_FONT) == set(CHARS) and all(len(g) == 7 and all(len(r) == 5 for r in g) for g in _FONT.values()), \
    "点阵字库与字符集不一致"

_BG = (247, 248, 250)
_INK = ((23, 84, 140), (156, 38, 38), (24, 104, 56), (122, 70, 24), (88, 50, 130), (0, 96, 116), (150, 58, 116))
_LINE_UNDER = (178, 183, 192)
_LINE_OVER = (205, 209, 216)
_DOTS = ((120, 124, 134), (205, 208, 214))


def render(answer: str, rng: random.Random) -> bytes:
    """把答案画成 PNG。rng 由调用方传入（同一种子出同一张图，测试可复现）。

    画法：浅底 → 两条压在字下面的干扰线 → 噪点 → 逐字铺点阵并整体旋转 → 一条更淡的线盖在字上面。
    字的每个笔画格按半像素步长铺满再旋转（正映射 + 2 倍过采样），旋转后格子之间不留缝。"""
    w, h = WIDTH, HEIGHT
    buf = bytearray(bytes(_BG) * (w * h))

    def put(x: int, y: int, color) -> None:
        if 0 <= x < w and 0 <= y < h:
            i = (y * w + x) * 3
            buf[i], buf[i + 1], buf[i + 2] = color

    def wave(color, thick: int) -> None:
        base = rng.uniform(0.15, 0.85) * h
        amp = rng.uniform(0.08, 0.2) * h
        period = rng.uniform(0.25, 0.55) * w
        phase = rng.uniform(0, 6.283)
        for x in range(-2, w + 2):
            y = base + amp * math.sin(x / period + phase)
            yi = int(y)
            for k in range(thick):
                put(x, yi + k, color)

    wave(_LINE_UNDER, SCALE)
    wave(_LINE_UNDER, SCALE)
    for _ in range(36 * SCALE):
        put(rng.randrange(w), rng.randrange(h), rng.choice(_DOTS))

    slot = w / LENGTH
    for i, ch in enumerate(answer):
        glyph = _FONT[ch]
        c = rng.choice((5, 5, 6)) * SCALE          # 一格的边长：字宽 5c、高 7c
        angle = rng.uniform(-0.35, 0.35)           # ±20°
        cos_a, sin_a = math.cos(angle), math.sin(angle)
        cx = int(slot * (i + 0.5) + rng.uniform(-2, 2) * SCALE)
        cy = int(h / 2 + rng.uniform(-3, 3) * SCALE)
        color = rng.choice(_INK)
        gw, gh = 5 * c, 7 * c
        for row in range(7):
            bits = glyph[row]
            for col in range(5):
                if bits[col] != "1":
                    continue
                for uy in range(0, 2 * c):
                    ly = row * c + uy / 2 - gh / 2
                    for ux in range(0, 2 * c):
                        lx = col * c + ux / 2 - gw / 2
                        put(int(cx + lx * cos_a - ly * sin_a + 0.5),
                            int(cy + lx * sin_a + ly * cos_a + 0.5), color)

    wave(_LINE_OVER, SCALE)
    return imgutil.rgb_png(w, h, bytes(buf))


# ---------------- 登记与核销（进程内存；下面几个函数是唯一入口） ----------------

_LOCK = threading.Lock()
_STORE: dict = {}  # id -> (answer, 过期时刻 ms)


def _now() -> int:
    return int(time.time() * 1000)


def _sweep(now: int) -> None:
    for k in [k for k, v in _STORE.items() if v[1] <= now]:
        _STORE.pop(k, None)


def new_answer(rng: random.Random | None = None) -> str:
    pick = rng.choice if rng is not None else secrets.choice
    return "".join(pick(CHARS) for _ in range(LENGTH))


def issue(now: int | None = None, rng: random.Random | None = None, answer: str | None = None) -> dict:
    """发一张验证码 → {id, png(base64), expiresMs}。answer 只供测试指定，服务端从不传。"""
    now = _now() if now is None else now
    text = (answer or new_answer(rng)).upper()
    if len(text) != LENGTH or any(ch not in _FONT for ch in text):
        raise ValueError("验证码答案必须是字库内的 4 个字符")
    png = render(text, rng if rng is not None else random.SystemRandom())
    with _LOCK:
        _sweep(now)
        while len(_STORE) >= MAX_STORED:
            _STORE.pop(min(_STORE, key=lambda k: _STORE[k][1]), None)
        cid = secrets.token_urlsafe(18)
        _STORE[cid] = (text, now + TTL_MS)
    return {"id": cid, "png": base64.b64encode(png).decode("ascii"), "expiresMs": TTL_MS}


def verify(ch_id: str, answer: str, now: int | None = None) -> str:
    """核销：无论对错，这张图都不再能用。返回 "" = 通过；否则返回错误码
    captcha_required（没带 / 已过期 / 已用过）或 captcha_invalid（答错）。"""
    now = _now() if now is None else now
    with _LOCK:
        _sweep(now)  # 顺手清扫：只核销不出图的时候登记表也不会只增不减
        got = _STORE.pop(str(ch_id or ""), None) if ch_id else None
    if not got or got[1] <= now:
        return "captcha_required"
    return "" if got[0] == str(answer or "").strip().upper() else "captcha_invalid"


def stored() -> int:
    with _LOCK:
        return len(_STORE)


def clear() -> None:
    """测试之间清空登记表。"""
    with _LOCK:
        _STORE.clear()
