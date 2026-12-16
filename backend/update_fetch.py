# -*- coding: utf-8 -*-
"""更新包的取回机制（Round57）：支持分段下载的源，把文件切成几段同时下。

为什么要这样做（2026-12-13 国内家宽实测）：GitHub 直连不通，能用的第三方加速站单连接只有
20–290 KB/s，63.6 MB 的安卓包要磨 7 分钟上下；同一个加速站开 4 条连接合计约 1.1 MB/s，
开到 6 条起会被限流（HTTP 429）。

做法：
- 清单给了文件大小时，先向源要 1 个字节（限时 PROBE_TIMEOUT）：回 206 + Content-Range = 支持分段，
  同时得到文件大小；回 200 = 不支持，照旧单线程。迟迟不回、5xx 都在这一步快速暴露，不用等满
  SOCKET_TIMEOUT；
- 源报的文件大小与清单不符（加速站缓存了旧版本之类）→ 立刻弃用该源，不必下完才发现；
- 支持分段且文件够大 → SEGMENTS 段并行，各写各的位置；任何一段失败，其余各段立即收工、整个源弃用；
- 被限流（HTTP 429）→ 退回单连接把同一个源再试一遍：最差不比分段之前差；
- 探测时认分段、真要某一段时却回整包（HTTP 200）→ 同样退回单连接：这种源分段之前一直能用，不能弃掉；
- 镜像只是不可信的管道：完整性仍由落盘后的 SHA-256 对清单把关（update_download 层），这里不做信任判断。

本模块不碰任何全局状态：进度经 on_progress 回调上报，网络经 opener 发起（测试注入假的）。
"""
import hashlib
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

UA = "jianji-update-download"
CHUNK = 256 * 1024
SOCKET_TIMEOUT = 30  # 连接与每次读的等待上限（与分段之前一致）
PROBE_TIMEOUT = 15  # 探测请求的等待上限：连探测都不回的源，不值得等满 SOCKET_TIMEOUT
SEGMENTS = 4  # 同时打开的连接数。实测 6 条起加速站会回 429，别调高
SEGMENT_MIN_BYTES = 8 * 1024 * 1024  # 文件小于这个数不分段（飞牛包 2.6 MB：并发的开销不值当）
STALL_WINDOW_SEC = 30  # 源停滞判定窗口
STALL_MIN_BYTES = 512 * 1024  # 窗口内前进不足此数=涓流源（60MB 要磨小时级），断开换源

_CONTENT_RANGE = re.compile(r"^bytes (\d+)-(\d+)/(\d+)$")


class RateLimited(Exception):
    """分段请求被源限流（HTTP 429）：调用方应退回单连接。"""


class NoRange(Exception):
    """探测时认分段，真要某一段时却回 200 整包：这个源按「不支持分段」处理，调用方退回单连接。"""


class _RangeIgnored(Exception):
    """某一段的请求被当成普通请求（回了 200），见 NoRange。"""


class _Aborted(Exception):
    """同源的另一段已经失败，本段提前收工——不是新的错误，不对外报告。"""


def download(url, dest, max_bytes, expected_size=0, on_progress=None, opener=None):
    """下载 url 到 dest（覆盖），返回 hex SHA-256；超时 / 超限 / 大小不符 / 源停滞抛异常。

    expected_size：清单里的文件大小。没有它就无从谈分段（旧清单），按单连接原样处理。
    on_progress(received)：已收到的字节数，每秒最多回调一次。
    opener：发起请求的函数，签名同 urllib.request.urlopen（默认就是它）。"""
    opener = opener or urllib.request.urlopen
    dest = Path(dest)
    try:
        return _dispatch(url, dest, max_bytes, expected_size, on_progress, opener)
    except urllib.error.HTTPError as exc:
        exc.close()  # 不关的话这条连接要等垃圾回收才放开
        raise


def _dispatch(url, dest, max_bytes, expected_size, on_progress, opener):
    if expected_size <= 0:
        return _stream(url, dest, max_bytes, opener, on_progress)
    try:
        total = _probe(url, opener)
    except urllib.error.HTTPError as exc:
        exc.close()  # 不关的话这条连接要等垃圾回收才放开（退回单连接时它不会再被抛出去）
        if exc.code != 429:
            raise
        return _stream(url, dest, max_bytes, opener, on_progress)
    if total is not None and total != expected_size:
        raise ValueError(f"下载源的文件大小与清单不符（源 {total} 字节，清单 {expected_size} 字节）")
    if total is None or total < SEGMENT_MIN_BYTES:
        return _stream(url, dest, max_bytes, opener, on_progress)
    try:
        return _segments(url, dest, total, opener, on_progress)
    except (RateLimited, NoRange):
        return _stream(url, dest, max_bytes, opener, on_progress)


def _probe(url, opener):
    """向源要第 0 个字节，看它怎么回：支持分段 → 返回文件大小；不支持或答得含糊 → None。
    网络错误与 HTTP 错误原样抛出（调用方换下一个源）。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": "bytes=0-0"})
    with opener(req, timeout=PROBE_TIMEOUT) as resp:
        if resp.status == 200:  # Range 被当成普通请求：不支持分段
            return None
        m = _CONTENT_RANGE.match(str(resp.headers.get("Content-Range") or ""))
        if resp.status != 206 or not m or m.group(1) != "0" or m.group(2) != "0":
            return None
        return int(m.group(3))


def _stream(url, dest, max_bytes, opener, on_progress):
    """单连接流式下载（分段之前的老办法，原样保留）。"""
    h = hashlib.sha256()
    received = 0
    progress = _Progress(on_progress)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with opener(req, timeout=SOCKET_TIMEOUT) as resp, open(dest, "wb") as f:
        while True:
            chunk = resp.read(CHUNK)
            if not chunk:
                break
            received += len(chunk)
            if received > max_bytes:
                raise ValueError(f"响应超出预期大小上限（{max_bytes} 字节）")
            h.update(chunk)
            f.write(chunk)
            progress.add(len(chunk))
    if received <= 0:
        raise ValueError("空响应")
    if on_progress:
        on_progress(received)
    return h.hexdigest()


def _plan(total, parts):
    """把 total 个字节切成至多 parts 段，返回 [(序号, 起, 止)]（闭区间），零头分给靠前的段。
    文件比段数还小时一段一个字节，不切出空段。"""
    parts = min(parts, total)
    base, extra = divmod(total, parts)
    out, start = [], 0
    for i in range(parts):
        size = base + (1 if i < extra else 0)
        out.append((i, start, start + size - 1))
        start += size
    return out


class _Progress:
    """按整个源计算停滞窗口和上报频率，单连接和分段共用；回调在锁外执行。"""

    def __init__(self, on_progress):
        self._cb = on_progress
        self._lock = threading.Lock()
        self._n = self._anchor_bytes = 0
        self._anchor_time = time.monotonic()
        self._last = float("-inf")

    def add(self, n):
        with self._lock:
            now = time.monotonic()
            self._n += n
            advanced = self._n - self._anchor_bytes
            if advanced >= STALL_MIN_BYTES:
                self._anchor_time, self._anchor_bytes = now, self._n
            elif now - self._anchor_time >= STALL_WINDOW_SEC:
                raise ValueError(f"源停滞（{STALL_WINDOW_SEC}s 仅前进 {advanced} 字节），切换下一源")
            due = self._cb is not None and now - self._last >= 1.0
            if due:
                self._last = now
            value = self._n
        if due:
            self._cb(value)


def _segments(url, dest, total, opener, on_progress):
    """分段并行下载：各段写进 dest 的各自位置，全部到齐后对整文件重算 SHA-256。"""
    plan = _plan(total, SEGMENTS)
    open(dest, "wb").close()  # 清空：上一个源可能留下半截文件
    progress = _Progress(on_progress)
    abort = threading.Event()
    rate_limited = threading.Event()
    range_ignored = threading.Event()
    errors = []  # [(序号, 异常)]，加锁写
    lock = threading.Lock()

    def run(item):
        _segment(url, item, dest, opener, progress, abort, rate_limited, range_ignored, errors, lock)

    workers = [threading.Thread(target=run, args=(item,), daemon=True) for item in plan[1:]]
    for w in workers:
        w.start()
    run(plan[0])  # 第 0 段就在当前线程里下，不多开一条线程
    for w in workers:
        w.join()
    if rate_limited.is_set():
        raise RateLimited("分段请求被源限流（HTTP 429）")
    if errors:
        idx, exc = errors[0]
        raise RuntimeError(f"第 {idx + 1} 段下载失败：{exc}") from exc
    if range_ignored.is_set():
        raise NoRange("源不支持分段（真要某一段时回了整包）")
    size = dest.stat().st_size
    if size != total:
        raise RuntimeError(f"分段写盘后大小不对（应 {total} 字节，实际 {size} 字节）")
    if on_progress:
        on_progress(total)
    return _file_sha(dest)


def _segment(url, item, dest, opener, progress, abort, rate_limited, range_ignored, errors, lock):
    """下一段；失败时叫停其余各段。限流与「不认分段」只立标记（由调用方决定退回单连接）。"""
    idx, start, end = item
    try:
        _pull(url, start, end, dest, opener, progress, abort)
    except _Aborted:
        pass
    except _RangeIgnored:
        abort.set()
        range_ignored.set()
    except urllib.error.HTTPError as exc:
        abort.set()
        exc.close()  # 不关的话这条连接要等垃圾回收才放开
        if exc.code == 429:
            rate_limited.set()
        else:
            with lock:
                errors.append((idx, exc))
    except Exception as exc:
        abort.set()
        with lock:
            errors.append((idx, exc))


def _pull(url, start, end, dest, opener, progress, abort):
    """按 [start, end] 请求一段并写到 dest 的对应位置。"""
    if abort.is_set():
        raise _Aborted()  # 别的段已经失败：这一段连请求都不必发
    want = end - start + 1
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": f"bytes={start}-{end}"})
    with opener(req, timeout=SOCKET_TIMEOUT) as resp, open(dest, "r+b") as f:
        if resp.status == 200:  # 探测时认 Range、真要某一段时却不认：按「不支持分段」处理
            raise _RangeIgnored()
        m = _CONTENT_RANGE.match(str(resp.headers.get("Content-Range") or ""))
        if resp.status != 206 or not m or (int(m.group(1)), int(m.group(2))) != (start, end):
            raise ValueError(
                f"分段响应不对（HTTP {resp.status}，Content-Range={resp.headers.get('Content-Range')!r}）")
        f.seek(start)
        got = 0
        # 平分带宽时别等单段攒够整个 CHUNK 才记账：8 KiB/s 读 256 KiB 已超过 30 秒窗口。
        read_size = max(1, CHUNK // SEGMENTS)
        while got < want:
            # 每次至多读到本段的末尾：源就算多给了尾巴，也不会被写进文件
            chunk = resp.read(min(read_size, want - got))
            if not chunk:
                break
            got += len(chunk)
            f.write(chunk)
            progress.add(len(chunk))
            if abort.is_set():
                raise _Aborted()
        if got != want:
            raise ValueError(f"分段提前结束（应收到 {want} 字节，实收 {got} 字节）")


def _file_sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()
