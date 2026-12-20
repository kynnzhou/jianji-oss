# -*- coding: utf-8 -*-
"""服务端的「请求停顿超时」（2026-12-12）。

uvicorn 默认只给「响应发完之后闲着的」连接计时（timeout_keep_alive，5 秒）。但请求没收完的连接它不管，
可以一直开着：连上来什么都不发、请求头发一半停住、请求体发一部分停住；「没读完请求体就提前回包」
（比如请求体超限直接回 413）之后客户端才把剩下的发完，这条连接也没有任何计时。
同一台机器上开上成百上千条，就能把连接资源占满，正常用户连不上
（思源 2026-12-05 为同类问题发了安全公告：GHSA-q8fw-8mjr-p9wm）。

这里给协议层加一条规则：一条连接如果既没有请求在处理、uvicorn 也没给它排 keep-alive 计时，
连续 timeout 秒没收到任何字节，就断开。数据在走就不断——正常使用、慢速上传都不受影响；AI 流式回答是
服务器往客户端发，客户端不用发东西，也不受影响。两种「慢在服务端」的情形也不算客户端停顿：
请求收完了但处理得久；请求体太大、uvicorn 暂停读取等应用来消费（恢复读取后重新给一个完整周期）。

uvicorn 自己没有这个选项（只有 timeout_keep_alive / timeout_graceful_shutdown /
limit_concurrency），所以在它的 HTTP/1.1 协议类上包一层。
真实连接的行为由 tests/test_api.py::TestRound55RequestStallTimeout 用套接字实测。
"""
import logging
import time

import uvicorn.protocols.http.h11_impl as _h11_impl

__all__ = ["REQUEST_STALL_TIMEOUT_SEC", "on_shutdown", "stall_guarded"]

REQUEST_STALL_TIMEOUT_SEC = 30

_log = logging.getLogger("jianji.server")
_stall_log = {"at": 0.0, "count": 0}  # 同一分钟内的关闭合并成一条日志，免得被人拿连接刷日志
_STALL_LOG_WINDOW_SEC = 60.0
_shutdown_hooks = []


def on_shutdown(fn) -> None:
    """登记进程停机钩子：uvicorn 收到 SIGTERM 调 connection.shutdown() 时立刻触发，
    用于唤醒 /api/events 等长连接，不必等到 timeout_graceful_shutdown 超时。"""
    if fn not in _shutdown_hooks:
        _shutdown_hooks.append(fn)


def _fire_shutdown() -> None:
    for fn in list(_shutdown_hooks):
        try:
            fn()
        except Exception:
            pass


def stall_guarded(base=None, timeout=REQUEST_STALL_TIMEOUT_SEC):
    """返回一个带停顿超时的 HTTP 协议类，交给 uvicorn.run(..., http=...)。

    base 默认是 uvicorn 的 HTTP/1.1 协议类。这里不跟随 uvicorn 的「自动选择」：装了 httptools 的
    环境里它会换成另一个协议类，这层包装就被绕过去了。timeout <= 0 表示不设防（原样返回 base）。"""
    base = base or _h11_impl.H11Protocol
    if timeout <= 0:
        return base

    class StallGuardedProtocol(base):
        """连接上没有进展（没收完请求、也没排 keep-alive 计时）连续 timeout 秒，就关闭连接。"""

        _guard_handle = None
        _was_paused = False

        # ---- uvicorn 协议类的入口：每次状态变化之后重新排一次计时 ----

        def connection_made(self, transport):
            super().connection_made(transport)
            self._reschedule()

        def data_received(self, data):
            super().data_received(data)
            self._reschedule()

        def on_response_complete(self):
            super().on_response_complete()
            self._reschedule()

        def connection_lost(self, exc):
            self._cancel()
            super().connection_lost(exc)

        def shutdown(self):
            _fire_shutdown()
            super().shutdown()

        # ---- 判定 ----

        def _active(self) -> bool:
            # 连接被升级成别的协议（WebSocket）之后，这条连接不再归本协议类管
            return self.transport.get_protocol() is self

        def _request_in_flight(self) -> bool:
            # cycle 还是空的 = 连请求头都没收齐；more_body 为真 = 请求体没收完
            cycle = self.cycle
            return cycle is None or cycle.more_body

        def _response_done(self) -> bool:
            cycle = self.cycle
            return cycle is not None and cycle.response_complete

        # ---- 计时 ----

        def _reschedule(self):
            """排下一次检查；请求收完了且 uvicorn 自己有 keep-alive 计时的连接不归这里管。"""
            self._cancel()
            if not self._active() or self.transport.is_closing():
                return
            if self._request_in_flight():
                self._guard_handle = self.loop.call_later(timeout, self._on_tick)
            elif self._response_done() and self.timeout_keep_alive_task is None:
                # 请求与响应都完成了，但 uvicorn 没排 keep-alive 计时：自己兜底，闲置 timeout 秒就关。
                # 响应还没发完的请求不在此列——处理得再久也不该被掐。
                self._guard_handle = self.loop.call_later(timeout, self._close_idle)

        def _cancel(self):
            if self._guard_handle is not None:
                self._guard_handle.cancel()
                self._guard_handle = None

        def _on_tick(self):
            self._guard_handle = None
            if not self._active() or self.transport.is_closing():
                return
            paused = self.flow.read_paused
            if paused != self._was_paused:
                self._was_paused = paused
                if not paused:
                    # uvicorn 刚恢复读取：之前停表的时间不算，从现在起重新给一个完整周期
                    self._guard_handle = self.loop.call_later(timeout, self._on_tick)
                    return
            if paused:
                # uvicorn 自己暂停了读取（应用还没来得及消费已经收到的数据）：这不算客户端停顿，
                # 过一个周期再看
                self._guard_handle = self.loop.call_later(timeout, self._on_tick)
                return
            if not self._request_in_flight():
                return  # 请求已经收完：停表（之后 uvicorn 的 keep-alive 计时或下一次来数据时再排）
            self._close("请求 %s 秒内没有收完" % ("%g" % timeout))

        def _close_idle(self):
            self._guard_handle = None
            if (self._active() and not self.transport.is_closing() and not self._request_in_flight()
                    and self._response_done() and self.timeout_keep_alive_task is None):
                self._close("响应已发完，闲置 %s 秒" % ("%g" % timeout))

        def _close(self, why):
            _note_stall(self.client, why)
            self.transport.close()

    return StallGuardedProtocol


def _note_stall(peer, why) -> None:
    now = time.monotonic()
    _stall_log["count"] += 1
    if now - _stall_log["at"] >= _STALL_LOG_WINDOW_SEC:
        _log.info("已关闭 %d 条没有进展的连接（%s；最近一条来自 %s）",
                  _stall_log["count"], why, ("%s:%s" % peer) if peer else "未知地址")
        _stall_log["at"] = now
        _stall_log["count"] = 0
