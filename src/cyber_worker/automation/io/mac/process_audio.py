"""按程序抓声音（Core Audio process tap，macOS 14.2 起）：任何进程都行，命令行程序也行。
给的是一组程序的进程号（帮手屏幕上的程序），连它们的辅助进程一起收（网页声音由浏览器的媒体辅助进程放）；
follow() 随时换名单，不用重开。

按应用抓（mac_audio.AppAudioTap，ScreenCaptureKit）只认正规的 .app：投屏的 scrcpy 是命令行程序，那条路
抓到的全是静音。这条路由辅助应用 audiotap（studio/cover/audio_tap.swift）做：录系统声音的权限只给带用途说明的
应用，所以它由系统（open）启动，声音写进这边开好的命名管道。包的格式见那个 Swift 文件。
接口和 AppAudioTap 一样：start() 成功返回 True，error 说为什么不行；on_audio(at, pcm int16 (n, 2) 48 kHz)。
"""
from __future__ import annotations

import contextlib
import json
import os
import select
import struct
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterable
from pathlib import Path

import numpy as np

RATE = 48_000
WAIT = 5.0  # 秒：辅助应用这么久没报到就算失败（第一次用时系统会问权限）
HEAD = struct.Struct("<dI")
POLL = 0.5  # 秒：读管道时每隔这么久看一次是不是该停了（没声音时管道里可能一直没东西）


def resample(pcm: np.ndarray, rate: int) -> np.ndarray:
    """不是 48 kHz 的（输出设备设成了别的采样率）：线性插值换成 48 kHz。"""
    if rate == RATE or len(pcm) == 0:
        return pcm
    n = max(1, round(len(pcm) * RATE / rate))
    at = np.linspace(0, len(pcm) - 1, n)
    out = np.stack([np.interp(at, np.arange(len(pcm)), pcm[:, c].astype(np.float32)) for c in range(2)], axis=1)
    return out.astype(np.int16)


class ProcessAudioTap:
    def __init__(self, app: Path, pids: int | Iterable[int], on_audio: Callable[[float, np.ndarray], None] | None,
                 muted: bool = False):
        """muted：只录不放，录的时候这些程序不从喇叭出声。on_audio 为 None：录下来的丢掉（只要它不出声）。"""
        self.app, self.on_audio, self.muted = app, on_audio, muted
        self.pids: frozenset[int] = frozenset([pids] if isinstance(pids, int) else pids)
        self.error = ""
        self.ended = False  # 开起来以后停了（stop() 或者辅助程序自己退了）
        self._fifo: Path | None = None
        self._fd: int | None = None
        self._stop = threading.Event()

    def start(self) -> bool:
        if not (self.app / "Contents/MacOS").is_dir():
            self.error = "抓声音的辅助程序还没装好"
            return False
        self._fifo = Path(tempfile.mkdtemp(prefix="cw-audiotap-")) / "pcm"
        os.mkfifo(self._fifo)
        self._write_list()
        try:
            subprocess.run(["open", "-n", "-g", str(self.app), "--args", str(self._list), str(self._fifo), str(os.getpid()),
                            *(["muted"] if self.muted else [])],
                           capture_output=True, timeout=WAIT, check=True)
        except (OSError, subprocess.SubprocessError) as e:
            self.error = f"开不了抓声音的辅助程序：{e}"
            self._cleanup()
            return False
        ready, head = threading.Event(), {}

        def reader() -> None:
            if self._fifo is None:
                ready.set()
                return
            try:
                fd = self._fd = os.open(self._fifo, os.O_RDONLY)  # 等辅助程序打开写的那头；stop() 会放它出来
            except OSError:
                ready.set()
                return
            try:
                line = self._line(fd)
                with contextlib.suppress(ValueError):
                    head.update(json.loads(line or b"{}"))
                ready.set()
                if "rate" in head:
                    self._pump(fd, int(head["rate"]))
            finally:
                ready.set()
                self.ended = True
                self._fd = None
                with contextlib.suppress(OSError):
                    os.close(fd)   # 只由这个线程关：别的线程去关正在读的管道会互相等住

        threading.Thread(target=reader, daemon=True, name="process-audio").start()
        if not ready.wait(WAIT) or "rate" not in head:
            self.error = str(head.get("error") or "抓声音的辅助程序没有响应（可能还没允许它录系统声音）")
            self.stop()
            return False
        return True

    @property
    def _list(self) -> Path:
        assert self._fifo is not None
        return self._fifo.with_name("pids")

    def _write_list(self) -> None:
        if self._fifo is None:
            return
        tmp = self._list.with_suffix(".tmp")
        tmp.write_text("".join(f"{p}\n" for p in sorted(self.pids)), encoding="utf-8")
        tmp.replace(self._list)   # 整个换掉：辅助程序不会读到写了一半的

    def follow(self, pids: Iterable[int]) -> None:
        """换收声的程序名单（程序开了、关了、借来、还回去）；辅助程序半秒内跟上。"""
        new = frozenset(pids)
        if new != self.pids:
            self.pids = new
            with contextlib.suppress(OSError):
                self._write_list()

    def _read(self, fd: int, n: int) -> bytes | None:
        """读满 n 字节；该停了或对面关了返回 None。每 POLL 秒醒一次看停没停，不会一直卡在读上。"""
        buf = bytearray()
        while len(buf) < n:
            if self._stop.is_set():
                return None
            try:
                ok, _, _ = select.select([fd], [], [], POLL)
                if not ok:
                    continue
                part = os.read(fd, n - len(buf))
            except (OSError, ValueError):
                return None
            if not part:
                return None
            buf += part
        return bytes(buf)

    def _line(self, fd: int) -> bytes:
        """开头那一行（JSON），一个字节一个字节读到换行。"""
        out = bytearray()
        while True:
            b = self._read(fd, 1)
            if b is None:
                return bytes(out)
            out += b
            if b == b"\n":
                return bytes(out)

    def _pump(self, fd: int, rate: int) -> None:
        while not self._stop.is_set():
            raw = self._read(fd, HEAD.size)
            if raw is None:
                break
            at, frames = HEAD.unpack(raw)
            body = self._read(fd, frames * 4)
            if body is None:
                break
            if self.on_audio is None:
                continue
            pcm = np.frombuffer(body, "<i2").reshape(frames, 2)
            try:
                self.on_audio(at, resample(pcm, rate))
            except Exception:  # noqa: BLE001, S110 —— 丢一段声音没关系，不能让读的线程停
                pass

    def stop(self) -> None:
        """只发停的信号：读的线程半秒内自己关掉管道这头，辅助应用下一次写就失败，自己退出。
        这里不去关正在读的管道（会和读的线程互相等住，收尾就卡死）。"""
        self._stop.set()
        if self._fifo is not None and self._fd is None:  # 还没连上：自己当一回写的那头，放读的线程出来
            try:
                os.close(os.open(self._fifo, os.O_WRONLY | os.O_NONBLOCK))
            except OSError:
                pass
        self._cleanup()

    def _cleanup(self) -> None:
        fifo, self._fifo = self._fifo, None
        if fifo is not None:
            fifo.unlink(missing_ok=True)
            fifo.with_name("pids").unlink(missing_ok=True)
            try:
                fifo.parent.rmdir()
            except OSError:
                pass
