"""并发下载的两样共用件：保持连接（HTTP keep-alive）和自适应并发数（adaptive concurrency）。

KeepAlive：每条下载线程一个，同一个网站一直用同一条连接，不再每个请求都重新握手（加密握手常要 1 秒多）。
跟着跳转走；4xx / 5xx 抛 urllib.error.HTTPError（调用方原有的出错处理照用）；连接断了下次请求自动重连。
系统设了代理时退回 urllib（它认代理），只是没有保持连接。

Limiter：同时开几条线程按实测速度在几个档位（TIERS）之间升降：
  从最低一档起，每 WINDOW 秒量一次总速度；升一档后速度涨了 GAIN 以上就再升，没涨就退回上一档并停住，
  过 REPROBE 秒再试探；服务器嫌忙（429 / 503）就降一档（已在最低档则减半），
  所有线程停到它说的时间（Retry-After）再接着下。最多到最高档，不压垮对方。
run_pool：从任务队列里取活，线程数随 Limiter 变：少了就补开，多了的做完手上这一件就退出。
"""
from __future__ import annotations

import datetime as dt
import email.utils
import http.client
import queue
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

TIERS = (8, 16, 32)  # 并发档位：起步、中间、最高
MIN = 1
WINDOW = 2.0       # 每隔这么久量一次速度
GAIN = 1.1         # 加了线程，速度至少涨 10% 才算有用
REPROBE = 20.0     # 停住以后过这么久再试着加
TICK = 0.2
REDIRECTS = 5
RETRY_MAX = 120.0  # 服务器让等得再久，也最多等这么久就再试一次
_SSL = ssl.create_default_context()


def retry_after(e: urllib.error.HTTPError, default: float) -> float:
    """服务器让过多久再来（Retry-After：秒数或一个时间），没说就是 default。"""
    value = str((e.headers or {}).get("Retry-After") or "").strip()
    if not value:
        return default
    try:
        wait = float(value)
    except ValueError:
        try:
            at = email.utils.parsedate_to_datetime(value)
            wait = (at - dt.datetime.now(at.tzinfo)).total_seconds()
        except (TypeError, ValueError):
            return default
    return min(RETRY_MAX, max(default, wait))


class Limiter:
    """自适应并发数：limit 是现在该开几条。tick(已下字节数) 定时调用；busy() 在服务器嫌忙时调用。
    top 小于某些档位时，那些档位不用（最高档就是 top）。"""

    def __init__(self, top: int = TIERS[-1], tiers: tuple[int, ...] = TIERS,
                 clock: Callable[[], float] = time.monotonic):
        self.top, self.clock = max(MIN, top), clock
        self.tiers = (*(t for t in tiers if t < self.top), self.top)
        self.limit = self.tiers[0]
        self._lock = threading.Lock()
        self._mark: tuple[float, int] | None = None
        self._base: float | None = None          # 现在这个线程数下的速度
        self._probe: tuple[int, float] | None = None  # 正在试探：(加之前的线程数, 加之前的速度)
        self._hold_until = 0.0
        self._resume_at = 0.0                    # 服务器嫌忙：到这个时间才接着要

    def tick(self, got: int) -> None:
        now = self.clock()
        with self._lock:
            if self._mark is None:
                if got > 0:  # 数据开始进来才量：开头拿播放列表、建连接那几秒速度是 0，不算
                    self._mark = (now, got)
                return
            t0, g0 = self._mark
            if now - t0 < WINDOW:
                return
            rate, self._mark = (got - g0) / (now - t0), (now, got)
            if self._probe is not None:
                was, before = self._probe
                self._probe = None
                if rate >= before * GAIN:
                    self._base = rate
                    self._grow(now, rate)
                else:  # 加了没用：到顶了，退回去，停一阵
                    self.limit, self._base, self._hold_until = was, before, now + REPROBE
                return
            self._base = rate if self._base is None else (self._base + rate) / 2
            if now >= self._hold_until:
                self._grow(now, self._base)

    def _grow(self, now: float, rate: float) -> None:
        if self.limit >= self.top:
            self._hold_until = now + REPROBE
            return
        self._probe = (self.limit, rate)
        self.limit = next(t for t in self.tiers if t > self.limit)

    def paused(self) -> bool:
        return self.clock() < self._resume_at

    def busy(self, wait: float = 0.0) -> None:
        """服务器嫌忙：降一档（最低档以下减半），停 wait 秒再接着要。同时在下的几条一起被拒只算一次。"""
        with self._lock:
            now = self.clock()
            again, self._resume_at = now < self._resume_at, max(self._resume_at, now + wait)
            if again:
                return
            lower = [t for t in self.tiers if t < self.limit]
            self.limit = lower[-1] if lower else max(MIN, self.limit // 2)
            self._probe, self._hold_until, self._mark = None, self.clock() + REPROBE, None


class KeepAlive:
    """一条线程用的保持连接会话。open() 返回已经跟完跳转、状态 < 400 的响应，调用方读完再发下一个请求。"""

    def __init__(self, timeout: float = 30):
        self.timeout = timeout
        self._conns: dict[tuple[str, str], http.client.HTTPConnection] = {}
        self._proxy = bool(urllib.request.getproxies())

    def open(self, url: str, headers: dict):
        if self._proxy:
            return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=self.timeout)
        for _ in range(REDIRECTS + 1):
            u = urllib.parse.urlsplit(url)
            conn = self._conn(u.scheme, u.netloc)
            path = (u.path or "/") + (f"?{u.query}" if u.query else "")
            try:
                conn.request("GET", path, headers={"Host": u.netloc, **headers})
                r = conn.getresponse()
            except (OSError, http.client.HTTPException):
                self._drop(u.scheme, u.netloc)  # 服务器那头早关了这条连接：重连一次
                conn = self._conn(u.scheme, u.netloc)
                conn.request("GET", path, headers={"Host": u.netloc, **headers})
                r = conn.getresponse()
            if r.status in (301, 302, 303, 307, 308) and r.getheader("Location"):
                r.read()
                url = urllib.parse.urljoin(url, r.getheader("Location"))
                continue
            if r.status >= 400:
                body = r.read()
                raise urllib.error.HTTPError(url, r.status, r.reason, r.headers, _Body(body))
            return _Response(r, self, u.scheme, u.netloc)
        raise urllib.error.URLError("跳转太多次")

    def _conn(self, scheme: str, netloc: str) -> http.client.HTTPConnection:
        key = (scheme, netloc)
        if key not in self._conns:
            cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
            kw = {"context": _SSL} if scheme == "https" else {}
            self._conns[key] = cls(netloc, timeout=self.timeout, **kw)
        return self._conns[key]

    def _drop(self, scheme: str, netloc: str) -> None:
        conn = self._conns.pop((scheme, netloc), None)
        if conn is not None:
            conn.close()

    def close(self) -> None:
        for c in self._conns.values():
            c.close()
        self._conns.clear()


class _Body:
    def __init__(self, data: bytes):
        self.data = data

    def read(self, *a):
        return self.data

    def close(self):
        pass


class _Response:
    """包一层：读的过程中出错就把这条连接丢掉（半截的响应不能接着用）。"""

    def __init__(self, r: http.client.HTTPResponse, owner: KeepAlive, scheme: str, netloc: str):
        self._r, self._owner, self._key = r, owner, (scheme, netloc)
        self.status, self.headers = r.status, r.headers

    def _guard(self, fn, *a):
        try:
            return fn(*a)
        except (OSError, http.client.HTTPException) as e:
            self._owner._drop(*self._key)
            raise OSError(f"连接断了：{e}") from e

    def read(self, n: int | None = None) -> bytes:
        return self._guard(self._r.read, n) if n is not None else self._guard(self._r.read)

    def read1(self, n: int) -> bytes:
        return self._guard(self._r.read1, n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if not self._r.isclosed():
            if exc[0] is not None:
                self._owner._drop(*self._key)  # 没读完就出错了：这条连接不要了
            else:
                self._r.read()


def run_pool(todo: queue.Queue, work: Callable[[object, KeepAlive], None], limiter: Limiter,
             got: Callable[[], int], on_tick: Callable[[], None] | None = None, timeout: float = 30) -> list[BaseException]:
    """多条线程从 todo 里取活做（work(活, 这条线程的会话)），线程数跟着 limiter.limit 变。
    work 抛出的异常记下来，所有线程停手；返回这些异常（空 = 都做完了）。"""
    failed: list[BaseException] = []
    lock = threading.Lock()
    alive = [0]

    def worker() -> None:
        session = KeepAlive(timeout)
        try:
            while not failed:
                with lock:
                    if alive[0] > limiter.limit:  # 线程多了：这条退出
                        return
                if limiter.paused():
                    time.sleep(TICK)
                    continue
                try:
                    item = todo.get_nowait()
                except queue.Empty:
                    return
                try:
                    work(item, session)
                except BaseException as e:  # noqa: BLE001 —— 记下来，交给调用方
                    failed.append(e)
                    return
        finally:
            session.close()
            with lock:
                alive[0] -= 1

    threads: list[threading.Thread] = []
    while not failed:
        with lock:
            room = 0 if todo.empty() else limiter.limit - alive[0]
            alive[0] += max(0, room)
        for _ in range(max(0, room)):
            t = threading.Thread(target=worker, daemon=True, name="fetch")
            threads.append(t)
            t.start()
        with lock:
            if alive[0] == 0 and todo.empty():
                break
        limiter.tick(got())
        if on_tick:
            on_tick()
        time.sleep(TICK)
    for t in threads:
        t.join()
    return failed
