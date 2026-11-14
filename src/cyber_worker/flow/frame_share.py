"""把直播用的画面分一份给另一个进程（游戏智能体）：共享内存里只放最新的一帧，不压缩。

虚拟屏只有创建它的工作室进程录得到（别的进程再开一路录屏，系统不回应），所以由工作室每收到一帧就把
游戏窗口那一块写进来，游戏智能体照着读。写的时候用序号锁（seqlock）：序号是单数 = 正在写，读到一半变了就重读。

格式：头 32 字节 = 序号 u64、时间 f64（time.monotonic，同一台机器各进程一致）、高 u32、宽 u32；后面是 RGB。
"""

from __future__ import annotations

import struct
import time
from multiprocessing import shared_memory

import numpy as np

HEAD = struct.Struct("<QdII")
HEAD_SIZE = 32


class FrameWriter:
    """工作室这边：建一块够放 max_w × max_h 的共享内存，write 写进最新一帧。"""

    def __init__(self, max_w: int, max_h: int) -> None:
        self.max_w, self.max_h = max_w, max_h
        self._shm = shared_memory.SharedMemory(create=True, size=HEAD_SIZE + max_w * max_h * 3)
        self._seq = 0
        self.name = self._shm.name
        self._put(0.0, 0, 0)

    def _put(self, at: float, h: int, w: int) -> None:
        HEAD.pack_into(self._shm.buf, 0, self._seq, at, h, w)

    def write(self, rgb: np.ndarray) -> None:
        h, w = min(rgb.shape[0], self.max_h), min(rgb.shape[1], self.max_w)
        self._seq += 1  # 单数：正在写
        HEAD.pack_into(self._shm.buf, 0, self._seq, 0.0, 0, 0)
        np.ndarray((h, w, 3), np.uint8, self._shm.buf, HEAD_SIZE)[:] = rgb[:h, :w, :3]
        self._seq += 1  # 双数：写完了
        self._put(time.monotonic(), h, w)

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

    def stop(self) -> None:
        pass  # 好几路共用同一个读者：不在这里关
