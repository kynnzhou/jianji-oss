# -*- coding: utf-8 -*-
"""假下载源：给更新包下载的测试当 urllib.request.urlopen 用（不出网）。

按请求头里的 Range 回 206、按 Range 切片返回内容；不带 Range 或声明不支持时回 200 整包。
能按需制造故障（超时、5xx、429、提前断流、多给字节、答错 Content-Range、停滞），
并记录每一次请求与同时在飞的连接数。Response 可以挂 on_read 钩子：每次 read 之前调用，
可让这一条连接睡一会儿（模拟停滞）或在读到一半时抛异常。
"""
import email.message
import threading
import time


class FakeResponse:
    def __init__(self, status, data, headers=None, chunk_delay=0.0):
        self.status = status
        self.headers = email.message.Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v
        self._data, self._pos = data, 0
        self._delay = chunk_delay
        self.on_read = None  # 可选钩子：fn(resp)，在每次 read 之前调用
        self.served = 0      # 已经交出去的字节数
        self._on_close = None
        self.closed = False

    def read(self, n=-1):
        if self.on_read is not None:
            self.on_read(self)
        if self._delay:
            time.sleep(self._delay)
        if n is None or n < 0:
            n = len(self._data)
        chunk = self._data[self._pos:self._pos + n]
        self._pos += len(chunk)
        self.served += len(chunk)
        return chunk

    def close(self):
        self.closed = True
        if self._on_close is not None:
            self._on_close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


class FakeSource:
    """当 urllib.request.urlopen 用。

    handler(req, rng)：返回 FakeResponse 就用它；抛异常就照抛（模拟超时 / 5xx / 429）；
    返回 None 走默认行为（ranged 为真时按 rng 回 206，否则回 200 整包）。
    chunk_delay：每次 read 之前睡的秒数（模拟慢速传输）。"""

    def __init__(self, body, ranged=True, handler=None, chunk_delay=0.0):
        self.body, self.ranged, self.handler, self.chunk_delay = body, ranged, handler, chunk_delay
        self.requests = []  # [(url, Range 头或 None, timeout)]，请求一发出就记（哪怕源直接报错）
        self.responses = []  # 发出去的响应（探针、各段、整包都在里面）
        self._lock = threading.Lock()
        self.active = 0
        self.max_active = 0

    @classmethod
    def concurrent(cls, body, connections=4):
        """所有分段首次读之前会合，避免快线程在其余连接打开前就已读完。"""
        barrier = threading.Barrier(connections, timeout=15)
        source = cls(body)

        def on_read(resp):
            if resp.served == 0:
                barrier.wait()

        def handler(req, rng):
            if not rng or rng == "bytes=0-0":
                return None
            resp = source.serve(req.full_url, rng)
            resp.on_read = on_read
            return resp

        source.handler = handler
        return source

    def __call__(self, req, timeout=None):
        rng = req.get_header("Range")
        with self._lock:
            self.requests.append((req.full_url, rng, timeout))  # 先记账：handler 抛异常时这次请求也算发生过
        resp = self.handler(req, rng) if self.handler is not None else None
        if resp is None:
            resp = self.serve(req.full_url, rng)
        with self._lock:
            self.responses.append(resp)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        resp._on_close = self._done
        return resp

    def serve(self, url, rng):
        """默认行为：按 rng 回 206 切片，或回 200 整包。handler 想只改一点时可以调它。"""
        total = len(self.body)
        headers = {"Content-Length": str(total)}
        if rng and self.ranged:
            a, b = (int(x) for x in rng.removeprefix("bytes=").split("-"))
            headers["Content-Range"] = f"bytes {a}-{b}/{total}"
            return FakeResponse(206, self.body[a:b + 1], headers, self.chunk_delay)
        return FakeResponse(200, self.body, headers, self.chunk_delay)

    def _done(self):
        with self._lock:
            self.active -= 1

    @property
    def ranges(self):
        """各次请求的 Range 头，去掉探测那一次（bytes=0-0）。"""
        return [rng for _u, rng, _t in self.requests if rng not in (None, "bytes=0-0")]
