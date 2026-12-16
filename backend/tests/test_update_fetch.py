"""Round57：更新包取回机制（update_fetch.py）——先探测、能分段就并行、被限流或源不认分段退回单连接。

网络全部走假下载源（tests/fake_download_source.py），不出网；文件落在临时目录。
分段门槛临时调低（SEGMENT_MIN_BYTES → 1 MB），几 MB 的假文件就会走分段路径。
"""
import hashlib
import io
import random
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

import update_fetch  # noqa: E402
from tests.fake_download_source import FakeResponse, FakeSource  # noqa: E402

URL = "https://mirror.example/pkg.bin"
MB = 1024 * 1024


def _body(n, seed=7):
    """确定性的假安装包：每台机器上每次都一样。"""
    return random.Random(seed).randbytes(n)


def _too_many(req, _rng=None):
    raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)


def _bad_gateway(req, _rng=None):
    raise urllib.error.HTTPError(req.full_url, 502, "Bad Gateway", {}, None)


def _span(rng):
    return tuple(int(x) for x in rng.removeprefix("bytes=").split("-"))


class _Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jianji-updfetch-"))
        self.dest = self.tmp / "pkg.bin"
        patcher = mock.patch.object(update_fetch, "SEGMENT_MIN_BYTES", 1 * MB)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def download(self, source, body, **kw):
        """用假下载源跑一遍，返回 (sha, 进度回调收到的值列表)。"""
        seen = []
        kw.setdefault("max_bytes", len(body) + 1024)
        kw.setdefault("expected_size", len(body))
        sha = update_fetch.download(URL, self.dest, on_progress=seen.append, opener=source, **kw)
        return sha, seen


class TestPlan(unittest.TestCase):
    def test_splits_cover_file_exactly(self):
        for total in (66715086, 2772549, 10, 7, 4, 3, 2, 1):
            plan = update_fetch._plan(total, 4)
            self.assertEqual(len(plan), min(4, total), "段数不超过字节数：不切出空段")
            self.assertEqual([i for i, _s, _e in plan], list(range(len(plan))))   # 序号连续
            self.assertEqual(plan[0][1], 0)                                 # 从 0 开始
            self.assertEqual(plan[-1][2], total - 1)                        # 到最后一个字节为止
            self.assertEqual(sum(e - s + 1 for _i, s, e in plan), total)    # 不多不少
            for (_i, _s, e), (_j, s2, _e2) in zip(plan, plan[1:]):
                self.assertEqual(e + 1, s2)                                 # 不重叠、不留洞、没有空段
            sizes = [e - s + 1 for _i, s, e in plan]
            self.assertLessEqual(max(sizes) - min(sizes), 1)                # 长短最多差 1 个字节
        self.assertEqual(update_fetch._plan(10, 4), [(0, 0, 2), (1, 3, 5), (2, 6, 7), (3, 8, 9)])
        self.assertEqual(update_fetch._plan(2, 4), [(0, 0, 0), (1, 1, 1)])


class TestSegmented(_Case):
    def test_assembles_file_and_opens_four_connections_at_once(self):
        body = _body(5 * MB)
        source = FakeSource.concurrent(body)
        sha, seen = self.download(source, body)
        self.assertEqual(sha, hashlib.sha256(body).hexdigest())
        self.assertEqual(self.dest.read_bytes(), body, "各段必须落在各自的正确位置上")
        self.assertEqual(source.max_active, 4, "分段下载应同时打开 4 条连接")
        self.assertEqual(source.requests[0][1:], ("bytes=0-0", update_fetch.PROBE_TIMEOUT), "第一次是探测，用短的等待上限")
        self.assertEqual(sorted(_span(r) for r in source.ranges),
                         sorted((s, e) for _i, s, e in update_fetch._plan(len(body), update_fetch.SEGMENTS)))
        self.assertEqual([t for _u, _r, t in source.requests[1:]], [update_fetch.SOCKET_TIMEOUT] * 4)
        self.assertTrue(all(r.closed for r in source.responses), "响应全部关闭，没有漏连接")
        self.assertEqual(seen[-1], len(body))

    def test_progress_never_goes_backwards_and_ends_at_total(self):
        body = _body(5 * MB)
        _sha, seen = self.download(FakeSource(body), body)
        self.assertEqual(seen, sorted(seen))
        self.assertGreater(seen[0], 0)
        self.assertEqual(seen[-1], len(body))

    def test_progress_reported_at_most_once_a_second(self):
        body = _body(4 * MB)
        with mock.patch.object(update_fetch, "CHUNK", 64 * 1024):
            _sha, seen = self.download(FakeSource(body, chunk_delay=0.005), body)
        # 先报一次，之后每秒至多一次，下完再报一次总量——64 个小块不至于刷出几十次
        self.assertGreaterEqual(len(seen), 2)
        self.assertLessEqual(len(seen), 4, seen)
        self.assertEqual(seen[-1], len(body))

    def test_failing_segment_stops_the_others(self):
        body = _body(4 * MB)
        source = FakeSource(body)
        barrier = threading.Barrier(4, timeout=15)
        victim = update_fetch._plan(len(body), update_fetch.SEGMENTS)[2][1]   # 第 3 段出事

        def handler(req, rng):
            resp = source.serve(req.full_url, rng)
            start = _span(rng)[0]

            def meet(_resp):
                if _resp.served == 0:
                    barrier.wait()                          # 四段都到齐再出事，其余三段必然还在半路
                    if start == victim:
                        raise OSError("连接被重置")
                    time.sleep(0.05)                        # 留出「出事的那段叫停其余各段」的时间

            resp.on_read = meet
            return resp

        source.handler = handler
        with self.assertRaises(RuntimeError) as cm:
            self.download(source, body)
        self.assertIn("第 3 段", str(cm.exception))
        self.assertIn("连接被重置", str(cm.exception))
        others = [r for r in source.responses if r.served > 0]
        self.assertEqual(len(others), 3)
        for r in others:
            self.assertLessEqual(r.served, update_fetch.CHUNK, "别的段出事后，其余各段应立即收工")
        self.assertTrue(all(r.closed for r in source.responses), "叫停后连接全部关闭")

    def _segments_with(self, body, broken_index, make_data):
        """四段里指定的一段用 make_data(start, end) 给出的内容作答，其余照常。"""
        real = FakeSource(body)
        plan = update_fetch._plan(len(body), update_fetch.SEGMENTS)

        def handler(req, rng):
            if rng == "bytes=0-0":
                return None
            start, end = _span(rng)
            if plan[broken_index][1] == start:
                return make_data(start, end)
            return real.serve(req.full_url, rng)

        return FakeSource(body, handler=handler)

    def test_segment_with_wrong_content_range_fails_the_source(self):
        body = _body(4 * MB)
        source = self._segments_with(
            body, 1, lambda s, e: FakeResponse(206, b"", {"Content-Range": f"bytes {s + 1}-{e}/{len(body)}"}))
        with self.assertRaises(RuntimeError) as cm:
            self.download(source, body)
        self.assertIn("第 2 段", str(cm.exception))
        self.assertIn("分段响应不对", str(cm.exception))

    def test_segment_ending_early_fails_the_source(self):
        body = _body(4 * MB)

        def short(start, end):
            return FakeResponse(206, body[start:end + 1][:-1000], {"Content-Range": f"bytes {start}-{end}/{len(body)}"})

        with self.assertRaises(RuntimeError) as cm:
            self.download(self._segments_with(body, 3, short), body)
        self.assertIn("第 4 段", str(cm.exception))
        self.assertIn("分段提前结束", str(cm.exception))

    def test_extra_tail_beyond_the_range_never_reaches_the_file(self):
        body = _body(4 * MB)

        def too_long(start, end):
            # 源多给了 4096 个字节：每次 read 都只读到本段末尾为止，多出来的尾巴不进文件
            return FakeResponse(206, body[start:end + 1] + b"x" * 4096, {"Content-Range": f"bytes {start}-{end}/{len(body)}"})

        sha, _seen = self.download(self._segments_with(body, 0, too_long), body)
        self.assertEqual(sha, hashlib.sha256(body).hexdigest())
        self.assertEqual(self.dest.read_bytes(), body)

    def test_four_slow_connections_share_one_stall_window(self):
        # 8 MiB，四段各 8 KiB/s。每轮读完四段再推进虚拟时钟，无需等真实的 256 秒。
        body = _body(8 * MB)
        source = FakeSource(body)
        clock = mock.Mock()
        clock.monotonic.return_value = 0
        round_start = threading.Barrier(4, timeout=15)

        def handler(req, rng):
            if rng == "bytes=0-0":
                return None
            resp = source.serve(req.full_url, rng)
            read = resp.read

            def throttled(n):
                if round_start.wait() == 0:
                    clock.monotonic.return_value += n / (8 * 1024)
                round_start.wait()
                return read(n)

            resp.read = throttled
            return resp

        source.handler = handler
        with mock.patch.object(update_fetch, "time", clock):
            sha, seen = self.download(source, body)
        self.assertEqual(sha, hashlib.sha256(body).hexdigest())
        self.assertEqual(seen[-1], len(body))
        self.assertEqual(clock.monotonic.return_value, 256)
        self.assertEqual(len(source.ranges), 4)

    def test_trickle_source_still_fails_without_progress_callback(self):
        body = _body(8 * MB)
        # 四条连接每条仅 2 KiB/s，32 秒后第一个 64 KiB 到达时总量仍不足。
        for expected, error in ((len(body), RuntimeError), (0, ValueError)):
            with self.subTest(expected=expected), mock.patch.object(update_fetch, "time") as clock:
                clock.monotonic.return_value = 0
                source = FakeSource(body)

                def handler(req, rng):
                    resp = source.serve(req.full_url, rng)
                    resp.on_read = lambda _: setattr(clock.monotonic, "return_value", 32)
                    return resp

                source.handler = handler
                with self.assertRaisesRegex(error, "源停滞"):
                    update_fetch.download(URL, self.dest, len(body), expected, opener=source)
                self.assertTrue(all(r.closed for r in source.responses))

    def test_stalled_segment_fails_the_source(self):
        body = _body(5 * MB)
        plan = update_fetch._plan(len(body), update_fetch.SEGMENTS)
        real = FakeSource(body)

        def handler(req, rng):
            resp = real.serve(req.full_url, rng)
            if rng != "bytes=0-0" and _span(rng)[0] == plan[1][1]:
                resp.on_read = lambda _r: time.sleep(0.5)   # 这一条连接每次都要等半秒才给数据
            return resp

        with mock.patch.object(update_fetch, "STALL_WINDOW_SEC", 0.2):
            with self.assertRaises(RuntimeError) as cm:
                self.download(FakeSource(body, handler=handler), body)
        self.assertIn("第 2 段", str(cm.exception))
        self.assertIn("源停滞", str(cm.exception))

    def test_rate_limited_segments_fall_back_to_single_connection(self):
        body = _body(4 * MB)
        limited = []

        def handler(req, rng):
            if rng == "bytes=0-0":
                return None                                # 探测时还没被限流
            if rng:
                limited.append(rng)
                _too_many(req)                             # 一开多连接就被 429
            return None                                    # 不带 Range 的整包请求：放行

        source = FakeSource(body, handler=handler)
        sha, _seen = self.download(source, body)
        self.assertEqual(sha, hashlib.sha256(body).hexdigest())
        self.assertEqual(self.dest.read_bytes(), body)
        self.assertIsNone(source.requests[-1][1], "限流后应退回不带 Range 的单连接请求")
        self.assertEqual(source.requests[0][1], "bytes=0-0")
        self.assertGreaterEqual(len(limited), 1)
        self.assertLessEqual(len(limited), 4)

    def test_source_answering_whole_file_for_a_segment_falls_back_to_single_connection(self):
        body = _body(4 * MB)
        # 探测那一下认 Range（回 206），真要某一段时却当普通请求回 200 整包。
        # 这种源分段之前一直能用，不能因为分段把它整个弃掉
        plan = update_fetch._plan(len(body), update_fetch.SEGMENTS)
        for mode in ("每一段都回整包", "只有一段回整包"):
            with self.subTest(mode=mode):
                real = FakeSource(body)
                asked = []

                def handler(req, rng, real=real, asked=asked, mode=mode):
                    if rng == "bytes=0-0":
                        return None                            # 探测：说支持
                    if rng and (mode == "每一段都回整包" or _span(rng)[0] == plan[2][1]):
                        asked.append(rng)
                        return FakeResponse(200, body)         # 真要某一段：给的是整包
                    return real.serve(req.full_url, rng)       # 其余照常；退回的整包请求放行

                source = FakeSource(body, handler=handler)
                sha, seen = self.download(source, body)
                self.assertEqual(sha, hashlib.sha256(body).hexdigest())
                self.assertEqual(self.dest.read_bytes(), body, "退回单连接后整包重下，文件要完整")
                self.assertEqual(source.requests[0][1], "bytes=0-0")
                self.assertGreaterEqual(len(asked), 1, "应该真的按段要过")
                self.assertLessEqual(len(asked), update_fetch.SEGMENTS)
                self.assertIsNone(source.requests[-1][1], "最后一次应是不带 Range 的整包请求")
                self.assertEqual(seen[-1], len(body))
                self.assertTrue(all(r.closed for r in source.responses), "退回前分段用的连接全部关闭")


class TestFallbacks(_Case):
    def test_source_without_range_support_uses_single_connection(self):
        body = _body(4 * MB)
        source = FakeSource(body, ranged=False)            # Range 被当成普通请求
        sha, seen = self.download(source, body)
        self.assertEqual(sha, hashlib.sha256(body).hexdigest())
        self.assertEqual(self.dest.read_bytes(), body)
        self.assertEqual([rng for _u, rng, _t in source.requests], ["bytes=0-0", None], "探测一次，整包一次")
        self.assertEqual(seen[-1], len(body))

    def test_garbled_probe_is_treated_as_no_range_support(self):
        body = _body(4 * MB)
        real = FakeSource(body)

        def handler(req, rng):
            if rng == "bytes=0-0":                         # 答了 206，但范围说得含糊：不敢按它分段
                return FakeResponse(206, b"x", {"Content-Range": "bytes 0-0/*"})
            return real.serve(req.full_url, rng)

        source = FakeSource(body, handler=handler)
        sha, _seen = self.download(source, body)
        self.assertEqual(sha, hashlib.sha256(body).hexdigest())
        self.assertEqual([rng for _u, rng, _t in source.requests], ["bytes=0-0", None], "不敢按含糊的答复分段：照旧整包一次")

    def test_small_file_is_not_segmented(self):
        body = _body(900 * 1024)                           # 不到分段门槛
        source = FakeSource(body)
        sha, _seen = self.download(source, body)
        self.assertEqual(sha, hashlib.sha256(body).hexdigest())
        self.assertEqual([rng for _u, rng, _t in source.requests], ["bytes=0-0", None], "小文件探测后仍走单连接")
        self.assertEqual(source.max_active, 1)

    def test_without_expected_size_no_probe_at_all(self):
        body = _body(4 * MB)                               # 旧清单没有 size：无从谈分段，维持原样
        source = FakeSource(body)
        sha, _seen = self.download(source, body, expected_size=0)
        self.assertEqual(sha, hashlib.sha256(body).hexdigest())
        self.assertEqual([rng for _u, rng, _t in source.requests], [None], "只发一次整包请求")

    def test_stream_still_caps_size(self):
        body = _body(4 * MB)
        with self.assertRaises(ValueError) as cm:
            self.download(FakeSource(body), body, expected_size=0, max_bytes=len(body) - 1)
        self.assertIn("超出预期大小上限", str(cm.exception))

    def test_rate_limited_connections_are_closed(self):
        body = _body(4 * MB)
        for probe_ok in (False, True):
            with self.subTest(probe_ok=probe_ok):
                sockets, raised = [], []

                def handler(req, rng, probe_ok=probe_ok, sockets=sockets, raised=raised):
                    if not rng or (probe_ok and rng == "bytes=0-0"):
                        return None                          # 整包请求放行；probe_ok 时探测也放行
                    fp = io.BytesIO(b"")                      # 相当于那条连接
                    err = urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, fp)
                    sockets.append(fp)
                    raised.append(err)                       # 攥住异常对象：否则它一被回收，系统会替它关掉连接，测不出差别
                    raise err

                self.download(FakeSource(body, handler=handler), body)
                self.assertTrue(sockets, "这个情形下应该碰到过限流")
                self.assertTrue(all(fp.closed for fp in sockets), "被限流的连接要随手关掉，不能等垃圾回收才放开")

    def test_rate_limited_probe_falls_back_to_single_connection(self):
        body = _body(4 * MB)
        calls = []

        def handler(req, rng):
            calls.append(rng)
            if rng == "bytes=0-0":
                _too_many(req)                             # 探测就被 429：别再并发，直接单连接
            return None

        sha, _seen = self.download(FakeSource(body, handler=handler), body)
        self.assertEqual(sha, hashlib.sha256(body).hexdigest())
        self.assertEqual(calls, ["bytes=0-0", None], "探测之后只发一次不带 Range 的整包请求")

    def test_probe_server_error_gives_up_on_this_source(self):
        body = _body(4 * MB)
        source = FakeSource(body, handler=_bad_gateway)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.download(source, body)
        self.assertEqual(cm.exception.code, 502)
        self.assertEqual(len(source.requests), 1, "5xx 不是限流：这个源直接弃用，不在它身上再试")
        self.assertFalse(self.dest.exists())

    def test_probe_timeout_gives_up_on_this_source(self):
        def handler(req, rng):
            raise TimeoutError("The read operation timed out")

        body = _body(4 * MB)
        source = FakeSource(body, handler=handler)
        with self.assertRaises(TimeoutError):
            self.download(source, body)
        self.assertEqual(len(source.requests), 1)
        self.assertEqual(source.requests[0][2], update_fetch.PROBE_TIMEOUT, "探测用短的等待上限")

    def test_segment_server_error_does_not_fall_back_to_single_connection(self):
        body = _body(4 * MB)

        def handler(req, rng):
            if rng != "bytes=0-0":
                _bad_gateway(req)                          # 探测之后的每一段都 5xx

        source = FakeSource(body, handler=handler)
        with self.assertRaises(RuntimeError):
            self.download(source, body)
        ranges = [rng for _u, rng, _t in source.requests]
        self.assertEqual(ranges[0], "bytes=0-0")
        self.assertNotIn(None, ranges[1:], "出错后不再发整包请求")
        self.assertGreaterEqual(len(ranges), 2, "至少试过一段")
        self.assertLessEqual(len(ranges), 5, "探测 + 至多四段")

    def test_size_mismatch_rejects_source_before_downloading(self):
        body = _body(4 * MB)
        self.dest.write_bytes(b"previous-attempt")
        source = FakeSource(body)                          # 源上的文件比清单多 1 个字节（缓存了别的版本）
        with self.assertRaises(ValueError) as cm:
            self.download(source, body, expected_size=len(body) - 1)
        self.assertIn("大小与清单不符", str(cm.exception))
        self.assertIn(str(len(body)), str(cm.exception))
        self.assertIn(str(len(body) - 1), str(cm.exception))
        self.assertEqual(len(source.requests), 1, "发现大小不对就停，不往下下")
        self.assertEqual(self.dest.read_bytes(), b"previous-attempt", "没动本地文件")


if __name__ == "__main__":
    unittest.main()
