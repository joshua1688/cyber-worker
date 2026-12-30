"""把直播用的画面分一份给另一个进程（游戏智能体）：共享内存里只放最新的一帧，不压缩。

虚拟屏只有创建它的工作室进程录得到（别的进程再开一路录屏，系统不回应），所以由工作室每收到一帧就把
游戏窗口那一块写进来，游戏智能体照着读。写的时候用序号锁（seqlock）：序号是单数 = 正在写，读到一半变了就重读。

格式：头 32 字节 = 序号 u64、时间 f64（time.monotonic，同一台机器各进程一致）、高 u32、宽 u32；
接着是变化记录（哪几块变了，按区域订阅用）：最新编号 u64 + RING 条（编号 u64、x、y、w、h f32，点）；后面是 RGB。
"""

from __future__ import annotations

import struct
import time
from multiprocessing import shared_memory

import numpy as np

from cyber_worker.automation.vision.change import Box, PixelChanges, overlaps

HEAD = struct.Struct("<QdII")
CHANGE = struct.Struct("<Q")      # 最新一条变化的编号
ENTRY = struct.Struct("<Qffff")   # 一条变化：编号、x、y、w、h
RING = 32                         # 留最近这么多块变化（读的一方落后太多就当全变了）
CHANGES_AT = 32
ENTRIES_AT = CHANGES_AT + CHANGE.size
HEAD_SIZE = ENTRIES_AT + RING * ENTRY.size


class FrameWriter:
    """工作室这边：建一块够放 max_w × max_h 的共享内存，write 写进最新一帧。"""

    def __init__(self, max_w: int, max_h: int) -> None:
        self.max_w, self.max_h = max_w, max_h
        self._shm = shared_memory.SharedMemory(create=True, size=HEAD_SIZE + max_w * max_h * 3)
        self._seq = 0
        self._changes = PixelChanges()
        self._n = 0  # 变化编号
        self.name = self._shm.name
        self._put(0.0, 0, 0)
        CHANGE.pack_into(self._shm.buf, CHANGES_AT, 0)

    def _put(self, at: float, h: int, w: int) -> None:
        HEAD.pack_into(self._shm.buf, 0, self._seq, at, h, w)

    def write(self, rgb: np.ndarray) -> None:
        h, w = min(rgb.shape[0], self.max_h), min(rgb.shape[1], self.max_w)
        self._seq += 1  # 单数：正在写
        HEAD.pack_into(self._shm.buf, 0, self._seq, 0.0, 0, 0)
        np.ndarray((h, w, 3), np.uint8, self._shm.buf, HEAD_SIZE)[:] = rgb[:h, :w, :3]
        self._seq += 1  # 双数：写完了
        now = time.monotonic()
        for box in self._changes.feed(rgb[:h, :w, ::-1], t=now):  # 这一帧哪几块变了：订阅那块的人才去看
            self._n += 1
            ENTRY.pack_into(self._shm.buf, ENTRIES_AT + (self._n % RING) * ENTRY.size, self._n, *box)
            CHANGE.pack_into(self._shm.buf, CHANGES_AT, self._n)
        self._put(now, h, w)

    def close(self) -> None:
        self._shm.close()
        try:
            self._shm.unlink()
        except FileNotFoundError:
            pass


class FrameReader:
    """游戏智能体这边：接口和 game.env.FrameStream 一样（latest / newer / stop），尺寸按点。"""

    def __init__(self, name: str, *, borrowed: bool = True) -> None:
        self._shm = shared_memory.SharedMemory(name=name)
        if not borrowed:  # 同一个进程里读写（测试）
            return
        try:  # 只是借用：别让本进程退出时把工作室的那块内存一起收走
            from multiprocessing import resource_tracker

            resource_tracker.unregister(self._shm._name, "shared_memory")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001, S110 —— 收不回只是多一句警告
            pass

    def latest(self) -> tuple[np.ndarray | None, float]:
        for _ in range(50):
            seq, at, h, w = HEAD.unpack_from(self._shm.buf, 0)
            if seq % 2 or not h:
                time.sleep(0.001)
                continue
            frame = np.ndarray((h, w, 3), np.uint8, self._shm.buf, HEAD_SIZE).copy()
            if HEAD.unpack_from(self._shm.buf, 0)[0] == seq:
                return frame, at
        return None, 0.0

    def newer(self, than: float, timeout: float = 1.0) -> tuple[np.ndarray | None, float]:
        """等一张比 than（时间）新的；超时就给最新的。"""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if HEAD.unpack_from(self._shm.buf, 0)[1] > than:
                frame, at = self.latest()
                if frame is not None and at > than:
                    return frame, at
            time.sleep(0.002)
        return self.latest()

    def change_mark(self) -> int:
        """现在的变化编号：拿着它以后问 changed / wait_change「从这儿以后」。"""
        return CHANGE.unpack_from(self._shm.buf, CHANGES_AT)[0]

    def changed(self, after: int, regions: list[Box] | None = None) -> tuple[int, bool]:
        """after 以后有没有落在这几块（点）里的变化：(最新编号, 有没有)。regions 为空 = 整个画面。"""
        last = self.change_mark()
        if last <= after:
            return last, False
        if last - after > RING:  # 落后太多，中间的已经被盖掉：当变了
            return last, True
        for n in range(after + 1, last + 1):
            got, *box = ENTRY.unpack_from(self._shm.buf, ENTRIES_AT + (n % RING) * ENTRY.size)
            if got != n:  # 正好被新的一条盖掉了
                return last, True
            if not regions or any(overlaps(tuple(box), r) for r in regions):
                return last, True
        return last, False

    def wait_change(self, after: int, regions: list[Box] | None = None, timeout: float = 1.0) -> int | None:
        """等到这几块有变化：返回最新编号；等满了没变返回 None（按区域订阅，不用每帧都看）。"""
        end = time.monotonic() + timeout
        while True:
            last, hit = self.changed(after, regions)
            if hit:
                return last
            after = last
            if time.monotonic() >= end:
                return None
            time.sleep(0.005)

    def stop(self) -> None:
        pass  # 好几路共用同一个读者：不在这里关
