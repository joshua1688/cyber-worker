"""虚拟屏最近几帧的告示板：工作室录屏时顺手贴上去（JPEG，共享内存），同一台电脑上别的进程要看就取一张。

只有建虚拟屏的工作室录得到它；别的进程自己去截，会和直播抢同一个系统服务，连续截几秒就把直播也堵停了（实测）。
名字按屏的编号定，读的一方不用工作室告诉它。留着最近 SLOTS 帧，能取「刚才」的画面。
每一格用序号锁：单数 = 正在写，读到一半变了就不要这一格。
"""
from __future__ import annotations

import struct
import time
from multiprocessing import resource_tracker, shared_memory

HEAD = struct.Struct("<QId")  # 序号、JPEG 长度、什么时候的（time.monotonic，同一台电脑各进程一致）
MAX_JPEG = 2 * 1024 * 1024
SLOTS = 12
SLOT = HEAD.size + MAX_JPEG


def board_name(display: int) -> str:
    return f"cw-screen-{display}"


class FrameBoard:
    def __init__(self, display: int) -> None:
        name, size = board_name(display), SLOT * SLOTS
        try:
            self._shm = shared_memory.SharedMemory(name=name, create=True, size=size)
        except FileExistsError:  # 上次没收干净（工作室被强制结束）
            old = shared_memory.SharedMemory(name=name)
            old.close()
            old.unlink()
            self._shm = shared_memory.SharedMemory(name=name, create=True, size=size)
        self._buf: memoryview = self._shm.buf  # type: ignore[assignment]
        self._n = 0

    def post(self, jpeg: bytes, at: float | None = None) -> None:
        if len(jpeg) > MAX_JPEG:
            return
        start = self._n % SLOTS * SLOT
        self._n += 1
        HEAD.pack_into(self._buf, start, self._n * 2 - 1, 0, 0.0)
        self._buf[start + HEAD.size:start + HEAD.size + len(jpeg)] = jpeg
        HEAD.pack_into(self._buf, start, self._n * 2, len(jpeg), time.monotonic() if at is None else at)

    def close(self) -> None:
        del self._buf  # 还有人引用着就关不掉
        self._shm.close()
        try:
            self._shm.unlink()
        except FileNotFoundError:
            pass


def picture_at(display: int, at: float, *, same_process: bool = False) -> bytes | None:
    """这块屏在 at 这一刻的画面（画面没变时系统不发新帧，所以是那之前最新的一帧；都比它新就给最早的）。
    没有工作室在录是 None。"""
    try:
        shm = shared_memory.SharedMemory(name=board_name(display))
    except FileNotFoundError:
        return None
    buf: memoryview = shm.buf  # type: ignore[assignment]
    try:
        if not same_process:  # 只是借看：别让本进程退出时把工作室的那块一起收走
            resource_tracker.unregister(shm._name, "shared_memory")  # type: ignore[attr-defined]
        heads = [(*HEAD.unpack_from(buf, i * SLOT), i) for i in range(SLOTS)]
        ready = sorted((when, seq, size, i) for seq, size, when, i in heads if size and seq % 2 == 0)
        order = [x for x in reversed(ready) if x[0] <= at] + [x for x in ready if x[0] > at]
        for _when, seq, size, i in order:
            start = i * SLOT
            got = bytes(buf[start + HEAD.size:start + HEAD.size + size])
            if HEAD.unpack_from(buf, start)[0] == seq:
                return got
        return None
    finally:
        del buf
        shm.close()
