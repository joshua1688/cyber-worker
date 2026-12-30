"""分段多连接下载（segmented / multi-connection download，同 aria2、IDM 的做法）。

文件切成 PIECE 大小的块，几条连接同时下，谁下完一块就领下一块（快的连接多干活）；同时开几条按实测速度
自己调（adaptive.Limiter：8 → 16 → 32 三档，升一档变快了才再升，没变快就停），每条连接一直复用（keep-alive）。
每块用 HTTP Range 请求，直接写进 .part 里对应的位置。下完的块记在旁边的 .part.json 里，
停下、断网、程序重启以后只补没下完的块。某块出错重试 RETRIES 次；服务器嫌连接多（429 / 503）就减半。
服务器不支持 Range、文件太小时返回 None，调用方照单连接下。"""
from __future__ import annotations

import json
import queue
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from cyber_worker.automation.media import adaptive

CONNECTIONS = 32         # 最多同时开几条（实际开几条按速度自己调）
PIECE = 4 << 20            # 一块 4 MB
SPLIT_MIN = 8 << 20        # 小于这个就不分段
RETRIES = 3
BACKOFF = 1.0              # 重试等 1、2、4 秒
BUSY_CODES = (429, 503)    # 服务器嫌连接多
READ = 1 << 16
SAVE_EVERY = 1.0           # 下完的块最多每秒记一次
TICK = 0.2                 # 主线程报进度的间隔


class Stopped(Exception):
    """调用方叫停（stop() 为真）：下好的块已经记下，下次接着下。不是这个地址的错，别换地址重试。"""


class Unsupported(Exception):
    """服务器说支持按范围下，真下的时候却整个给：调用方改用单连接从头下。"""


def probe(url: str, headers: dict, opener) -> int | None:
    """问一下支不支持按范围下：支持就返回文件总大小，不支持返回 None。"""
    req = urllib.request.Request(url, headers={**headers, "Range": "bytes=0-0"})
    with opener(req) as r:
        if r.status != 206:
            return None
        rng = r.headers.get("Content-Range") or ""  # bytes 0-0/12345
        total = rng.rpartition("/")[2]
        return int(total) if total.isdigit() else None


def _state_path(part: Path) -> Path:
    return part.with_name(part.name + ".json")


def started(part: Path) -> bool:
    """这个 .part 是分段下了一半的（中间可能有空洞）。"""
    return _state_path(part).exists()


def forget(part: Path) -> None:
    _state_path(part).unlink(missing_ok=True)


def _load(part: Path, total: int, piece: int) -> set[int]:
    """已经下完的块：有记录就读记录；只有旧的单连接 .part 时，开头连续下完的那几块算数。"""
    state = _state_path(part)
    if part.exists() and state.exists():
        try:
            s = json.loads(state.read_text())
            if s.get("total") == total and s.get("piece") == piece and part.stat().st_size == total:
                return set(s.get("done") or [])
        except (OSError, ValueError):
            pass
        return set()
    if part.exists():
        got = part.stat().st_size
        return {i for i in range(-(-total // piece)) if min(total, (i + 1) * piece) <= got}
    return set()


def download(url: str, part: Path, headers: dict, opener, progress=None, timeout: float = 30,
             connections: int | None = None, piece: int | None = None, split_min: int | None = None,
             stop=None) -> bool:
    """分段下到 part（下完返回 True）；服务器不支持或文件太小返回 False，part 原样不动。
    opener 只用来问大小（调用方把 401 / 403 / 404 换成自己的说法）；各块出的 HTTPError 原样抛给调用方。"""
    connections, piece = connections or CONNECTIONS, piece or PIECE
    split_min = SPLIT_MIN if split_min is None else split_min
    total = probe(url, headers, opener)
    if not total or total < split_min:
        return False
    count = -(-total // piece)
    done = _load(part, total, piece)
    with open(part, "r+b" if part.exists() else "wb") as f:
        f.truncate(total)  # 先占好整个文件，各块写到自己的位置
    todo: queue.Queue[int] = queue.Queue()
    for i in range(count):
        if i not in done:
            todo.put(i)
    lock = threading.Lock()
    got = [sum(min(total, (i + 1) * piece) - i * piece for i in done)]
    saved = [0.0]

    def save(force: bool = False) -> None:
        now = time.monotonic()
        if force or now - saved[0] >= SAVE_EVERY:
            saved[0] = now
            _state_path(part).write_text(json.dumps({"total": total, "piece": piece, "done": sorted(done)}))

    def fetch(i: int, f, session: adaptive.KeepAlive) -> None:
        start, end = i * piece, min(total, (i + 1) * piece) - 1
        wrote = 0
        try:
            with session.open(url, {**headers, "Range": f"bytes={start}-{end}"}) as r:
                if r.status != 206:
                    raise Unsupported("服务器没有按范围给")
                f.seek(start)
                while wrote < end - start + 1 and (chunk := r.read1(min(READ, end - start + 1 - wrote))):
                    if stop is not None and stop():  # 每拉一小块看一眼：叫停了一两秒内就停
                        raise Stopped
                    f.write(chunk)
                    wrote += len(chunk)
                    with lock:
                        got[0] += len(chunk)
            if wrote != end - start + 1:
                raise OSError("这一块没下全")
        except BaseException:
            with lock:
                got[0] -= wrote  # 没下完的这一块不算
            raise

    limiter = adaptive.Limiter(top=connections)
    files: dict[int, object] = {}
    busy: dict[int, int] = {}

    def work(i: int, session: adaptive.KeepAlive) -> None:
        f = files.setdefault(threading.get_ident(), open(part, "r+b"))  # noqa: SIM115 —— 每条线程一个句柄，最后统一关
        last: BaseException | None = None
        for attempt in range(RETRIES + 1):
            try:
                fetch(i, f, session)
                f.flush()
                with lock:
                    done.add(i)
                    save()
                return
            except urllib.error.HTTPError as e:
                if e.code not in BUSY_CODES:
                    raise
                with lock:
                    busy[i] = busy.get(i, 0) + 1
                    if busy[i] > RETRIES * 2:  # 少开到一条了还是嫌忙
                        raise
                limiter.busy(adaptive.retry_after(e, BACKOFF))  # 少开几条，等到服务器说的时间；这块放回队列
                todo.put(i)
                return
            except (urllib.error.URLError, OSError, TimeoutError) as e:
                last = e
            if attempt < RETRIES:
                time.sleep(BACKOFF * 2 ** attempt)
        raise last

    try:
        failed = adaptive.run_pool(todo, work, limiter, lambda: got[0],
                                   (lambda: progress(got[0], total)) if progress else None, timeout)
    finally:
        for f in files.values():
            f.close()
    with lock:
        save(force=True)
    if failed:
        raise failed[0]
    if len(done) != count:
        raise OSError("服务器一直很忙，没下完：过一会儿再试")
    if progress:
        progress(total, total)
    _state_path(part).unlink(missing_ok=True)
    return True
