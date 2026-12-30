"""语音播报进录像、进手机：助手每开始一步，后台把那行想法合成出来，加进这件事的录像，也送给正在看直播的手机，不管电脑上有没有页面在放。

电脑上的页面自己放给人听（studio/static/assistant/broadcast.js）；同一步只合成一次，两边用同一份。
"""
from __future__ import annotations

import io
import re
import threading
import time
import wave
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from cyber_worker.engine.shown import for_user

from .audio import RATE, AudioBus, Listener, resample

CHUNK = 0.2   # 秒：一次送多长。一小段一小段送，中途换句、关掉时才停得住
AHEAD = 0.1   # 秒：比放到那里早这么多送，免得线程醒晚了赶不上混音
KEEP = 20     # 留着最近几步合成好的
LET_FINISH = 4.0    # 秒：下一句好了、这一句还剩这么多以内就让它念完，更长就换（和 broadcast.js 一样）
THINK_WAIT = 60.0   # 秒：有的步骤开始以后才写出想法，最多等这么久
SCREEN_WAIT = 3.0   # 秒：第一步开始时录像可能还没开
PAGE_WORDS = 1.5    # 秒：游戏字幕由页面按人格换说法，等它先要；没有页面就念原来那句
TICK = 0.1
RUNS_KEEP = 20
LAST_WAIT = 30.0    # 秒：事情做完了，最后一句最多等这么久念完
FRAME, SEEK = 0.04, 0.012  # 秒：变速时每一片多长、前后找多远对齐波形


def stretch(mono: np.ndarray, src_rate: int, speed: float) -> np.ndarray:
    """变快变慢、音高不变（WSOLA）：和页面调播放速度听起来一样。"""
    size, seek = int(FRAME * src_rate) // 2 * 2, int(SEEK * src_rate)
    if speed == 1 or len(mono) < size * 3:
        return mono
    hop, total = size // 2, int(len(mono) / speed)
    x = np.concatenate([np.zeros(seek), mono, np.zeros(size * 2 + seek * 2)]).astype(np.float32)
    window = np.hanning(size + 1)[:size].astype(np.float32)
    out = np.zeros(total + size * 2, np.float32)
    out[:size] = x[seek:seek + size]
    out[hop:size] *= window[hop:]
    at = seek
    for start in range(hop, total, hop):
        follow = x[at + hop:at + hop + size]           # 接着上一片原样往下该是什么样
        lo = int(start * speed)                        # 加过 seek 的下标：正好是「往前找 seek」的起点
        best = int(np.argmax(np.correlate(x[lo:lo + size + 2 * seek], follow, "valid")))
        at = lo + best
        out[start:start + size] += x[at:at + size] * window
    return out[:total]


def pcm_of(wav: bytes, speed: float) -> np.ndarray:
    with wave.open(io.BytesIO(wav)) as w:
        rate = w.getframerate()
        mono = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32768
    return resample(stretch(mono, rate, speed), rate)


def words_of(step: Any) -> str:
    """这一步念什么：和页面上看到的那行一样，对着你说。"""
    return re.sub(r"用户(?!名)", "你", for_user(step.think or "").removeprefix("⟲ ")).strip()


@dataclass
class _Line:
    wav: bytes | None = None
    done: threading.Event = field(default_factory=threading.Event)


@dataclass
class _Playing:
    until: float  # 念到什么时候（time.monotonic）
    halt: threading.Event = field(default_factory=threading.Event)


class Narration:
    def __init__(self, capture_of: Callable[[str], Any], say: Callable[[str], bytes | None],
                 allowed: Callable[[], bool], speed: Callable[[], float] = lambda: 1.0,
                 aloud: Callable[[str], bool] = lambda run: False) -> None:
        """capture_of：一件事的编号 → 它正在录的录像（没在录是 None）。say：一句话 → WAV（来了更新的一句是 None）。
        allowed：录像里要不要播报（和喇叭出不出声无关）。speed：语速。
        aloud：这件事现在要不要念给手机听（开着播报、不在免打扰、正看着的就是它）。"""
        self.phones = AudioBus()  # 正在看直播的手机：各订阅一份
        self._aloud = aloud
        self._capture_of, self._say, self._allowed, self._speed = capture_of, say, allowed, speed
        self._lock = threading.Lock()
        self._lines: OrderedDict[str, _Line] = OrderedDict()   # 哪一步 → 合成的声音
        self._latest: OrderedDict[str, tuple[int, Any]] = OrderedDict()  # 哪件事 → 做到第几步
        self._said: dict[str, str] = {}  # 哪件事 → 上一次念的话：连着两步想的一样只念一遍
        self._playing: dict[str, _Playing] = {}
        self._busy: dict[str, int] = {}     # 哪件事 → 有几句正在合成、正在念
        self._ended: dict[str, float] = {}  # 哪件事 → 最近一句念到什么时候

    def line(self, step: str, make: Callable[[], bytes | None]) -> bytes | None:
        """这一步的声音：第一个来要的去合成，别的等它，拿到的是同一份。"""
        with self._lock:
            got = self._lines.get(step)
            mine = got is None
            if got is None:
                got = self._lines[step] = _Line()
                while len(self._lines) > KEEP:
                    self._lines.popitem(last=False)
        if not mine:
            got.done.wait()
            return got.wav
        try:
            got.wav = make()
        finally:
            if got.wav is None:  # 没合成出来：下次来要再试
                with self._lock:
                    self._lines.pop(step, None)
            got.done.set()
        return got.wav

    def begin(self, run: str, n: int, step: Any) -> None:
        """一件事开始第 n 步了。马上返回。"""
        with self._lock:
            self._latest[run] = (n, step)
            self._latest.move_to_end(run)
            while len(self._latest) > RUNS_KEEP:
                old = self._latest.popitem(last=False)[0]
                self._said.pop(old, None)
                self._ended.pop(old, None)
        if self._allowed() or self._to_phone(run):
            self._go(run, n, step)

    def again(self) -> None:
        """播报刚打开：正在做的这一步从头念。"""
        with self._lock:
            now = [(run, n, step) for run, (n, step) in self._latest.items()]
            self._said.clear()
        for run, n, step in now:
            if self._capture_of(run) is not None:
                self._go(run, n, step)

    def said_by(self, run: str) -> float | None:
        """等这件事正在念的都念完。回最后一句念到什么时候（time.monotonic）；一句没念过是 None。"""
        until = time.monotonic() + LAST_WAIT
        while time.monotonic() < until:
            with self._lock:
                if not self._busy.get(run):
                    break
            time.sleep(TICK)
        with self._lock:
            return self._ended.get(run)

    def _to_phone(self, run: str) -> bool:
        return self.phones.active and self._aloud(run)

    def _outs(self, run: str) -> list[Listener]:
        """这一刻要送到哪几处：录像、手机。"""
        capture = self._capture_of(run) if self._allowed() else None
        return ([capture.audio] if capture is not None else []) + ([self.phones.push] if self._to_phone(run) else [])

    def _placed(self, run: str, n: int) -> bool:
        """有地方放了。第一步先等录像开起来，免得录像里少了开头；后面的步子有手机在听就不等。"""
        if self._allowed() and self._capture_of(run) is not None:
            return True
        return self._to_phone(run) and (n > 1 or not self._allowed())

    def _go(self, run: str, n: int, step: Any) -> None:
        threading.Thread(target=self._narrate, args=(run, n, step), daemon=True, name="narration").start()

    def _wait(self, run: str, n: int, sec: float, ready: Callable[[], Any]) -> bool:
        """等到 ready，最多 sec 秒；这件事已经到下一步了就不等。"""
        until = time.monotonic() + sec
        while not ready():
            if not self._current(run, n) or time.monotonic() >= until:
                return False
            time.sleep(TICK)
        return self._current(run, n)

    def _current(self, run: str, n: int) -> bool:
        with self._lock:
            return self._latest.get(run, (0, None))[0] == n

    def _narrate(self, run: str, n: int, step: Any) -> None:
        self._wait(run, n, SCREEN_WAIT, lambda: self._placed(run, n))
        if not self._outs(run) or not self._wait(run, n, THINK_WAIT, lambda: words_of(step)):
            return
        with self._lock:
            self._busy[run] = self._busy.get(run, 0) + 1
        try:
            self._read(run, n, step)
        finally:
            with self._lock:
                self._busy[run] -= 1
                if not self._busy[run]:
                    del self._busy[run]

    def _read(self, run: str, n: int, step: Any) -> None:
        key = f"{run}:{n}"
        if step.moment:
            self._wait(run, n, PAGE_WORDS, lambda: key in self._lines)
        text = words_of(step)
        with self._lock:
            if self._said.get(run) == text:
                return
            self._said[run] = text
        try:
            wav = self.line(key, lambda: self._say(text))
        except Exception:  # noqa: BLE001 - 合成不了：录像里没这一句，不影响做事；页面那边会提示
            return
        if wav is None:
            return
        with self._lock:
            before = self._playing.get(run)
        if before is not None:
            left = before.until - time.monotonic()
            if 0 < left <= LET_FINISH:
                self._wait(run, n, left, lambda: False)
        if not self._current(run, n) or not self._outs(run):
            return
        pcm, begin = pcm_of(wav, self._speed()), time.monotonic()
        now = _Playing(begin + len(pcm) / RATE)
        with self._lock:
            before, self._playing[run] = self._playing.get(run), now
            self._ended[run] = now.until
        if before is not None:
            before.halt.set()
        self._feed(run, pcm, begin, now)

    def _feed(self, run: str, pcm: np.ndarray, begin: float, now: _Playing) -> None:
        size = int(CHUNK * RATE)
        for i in range(0, len(pcm), size):
            at = begin + i / RATE
            if now.halt.wait(max(0.0, at - AHEAD - time.monotonic())):
                break
            outs = self._outs(run)
            if not outs:
                break
            for out in outs:
                out(at, pcm[i:i + size])
        with self._lock:
            if self._playing.get(run) is now:
                del self._playing[run]
