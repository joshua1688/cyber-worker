"""按回合采集（episode capture），父进程这一侧：后台线程把画面源的最新帧（已编码的 JPEG，原样）按固定帧率转给录像子进程
（worker.py），回合起止和时间轴标记也转过去。父进程不加载 PyAV、不解码图像。

画面源只要两个函数：frame() → 编码后的图像字节或 None，frame_at() → 这帧的时间戳（没变就不重复发）。
cursor（可选）：cursor(now) → (光标状态或 None, [(时刻, PCM)])，broadcast.cursor.CursorTrack.tick；
画面没变、光标在动时把上一帧再发一次，光标照样动。
"""
from __future__ import annotations

import json
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from .worker import write_message

RECORD_FPS = 30
RECORD_HEIGHT = 1080      # 录像高度上限（等比缩放；4K 屏也只录 1080p）
RECORD_BITRATE = 8_000_000
SEND_FPS = 25             # 转发帧的上限（画面源本身约 25 帧，录像端按挂钟补成恒定帧率）


class EpisodeCapture:
    def __init__(self, root: Path, frame: Callable[[], bytes | None], frame_at: Callable[[], float],
                 max_bytes: int = 10 << 30, fps: int = RECORD_FPS, watermark: bool = True,
                 on_saved: Callable[[Path], None] | None = None,
                 cursor: Callable[[float], tuple[dict | None, list]] | None = None):
        self.root, self.frame, self.frame_at, self.on_saved, self.cursor = root, frame, frame_at, on_saved, cursor
        self._last: bytes | None = None
        self._state: dict | None = None
        self.cfg = {"root": str(root), "fps": fps, "height": RECORD_HEIGHT, "bitrate": RECORD_BITRATE,
                    "max_bytes": max_bytes, "watermark": watermark}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._on = False
        self._sent_at = -1.0
        self.saved: list[Path] = []
        self.errors: list[str] = []

    def _send(self, kind: bytes, payload: bytes) -> None:
        if self._proc is None or self._proc.poll() is not None:
            self._spawn()
        try:
            write_message(self._proc.stdin, kind, payload)
        except (BrokenPipeError, OSError):
            self._proc = None

    def _spawn(self) -> None:
        self._proc = subprocess.Popen([sys.executable, "-m", "cyber_worker.automation.broadcast.worker"], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._read, args=(self._proc,), daemon=True, name="episode-out").start()
        threading.Thread(target=self._loop, daemon=True, name="episode-capture").start()

    def _read(self, proc: subprocess.Popen) -> None:
        for line in proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("saved"):
                self.saved.append(Path(msg["saved"]))
                if self.on_saved is not None:
                    with suppress(Exception):  # 回调出错不影响录像
                        self.on_saved(Path(msg["saved"]))
            if msg.get("error"):
                self.errors.append(msg["error"])

    def _loop(self) -> None:
        while not self._stop.wait(1 / SEND_FPS):
            with self._lock:
                if not self._on:
                    continue
                now = time.monotonic()
                state, sounds = self._effects(now)
                for t, pcm in sounds:
                    self._send(b"A", struct.pack(">d", t) + pcm.astype("<i2", copy=False).tobytes())
                at = self.frame_at()
                moved = state != self._state
                if at == self._sent_at and not moved:
                    continue
                data = self.frame() if at != self._sent_at else self._last
                if data is None:
                    continue
                if moved:
                    self._send(b"C", json.dumps(state).encode())
                self._sent_at, self._last, self._state = at, data, state
                self._send(b"F", struct.pack(">d", now) + data)

    def _effects(self, now: float) -> tuple[dict | None, list]:
        if self.cursor is None:
            return None, []
        try:
            return self.cursor(now)
        except Exception:  # noqa: BLE001 —— 光标、音效画不出来不影响录画面
            return None, []

    def start(self, game: str, round_no: int | None = None, title: str = "") -> None:
        """开始录：round_no = 第几局；None = 不分局（一个帮手做的整件事）。"""
        with self._lock:
            self._send(b"S", json.dumps({**self.cfg, "game": game, "round": round_no, "title": title}).encode())
            self._on, self._sent_at, self._state = True, -1.0, None

    def audio(self, at: float, pcm) -> None:
        """一段声音（声音源的回调线程里调）：at = 第一个采样的时刻（time.monotonic），pcm = int16 (采样数, 2)，48 kHz。"""
        with self._lock:
            if self._on and self._proc is not None:
                self._send(b"A", struct.pack(">d", at) + pcm.astype("<i2", copy=False).tobytes())

    def mark(self, kind: str, text: str = "", n: int = 0) -> None:
        with self._lock:
            if self._on:
                self._send(b"M", json.dumps({"kind": kind, "text": text, "n": n}).encode())

    def end(self, score=None, reason: str | None = None, title: str = "") -> None:
        """这一段录完。title：换一个录像名（空 = 用开始时的）。"""
        with self._lock:
            if self._on:
                self._send(b"E", json.dumps({"score": score, "reason": reason, "title": title}).encode())
            self._on = False

    def discard(self) -> None:
        """不要正在录的这一段了（文件删掉）。"""
        with self._lock:
            if self._on:
                self._send(b"D", b"")
            self._on = False

    def close(self, reason: str | None = None, wait: float = 10, title: str = "") -> None:
        """结束当前这一局并让子进程写完退出（最多等 wait 秒）。"""
        self.end(reason=reason, title=title)
        self._stop.set()
        proc = self._proc
        if proc is None:
            return
        with self._lock:
            self._send(b"Q", b"")
        try:
            proc.stdin.close()
            proc.wait(wait)
        except (subprocess.TimeoutExpired, OSError):
            proc.kill()
