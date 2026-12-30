"""录下一个程序放出来的声音，直到它放完（record until silence）：点开语音消息、播一段提示音、看视频时都用这一份。

先开始录（只录这个程序的声音，按应用抓），再做那个动作（点一下语音），然后等：
一直没声音 → 没听到（多半没点在语音上）；有了声音、又安静了 QUIET 秒 → 放完了；最长 MAX_SECONDS。
只管录和切，转成文字交给语音识别服务（engine/ports/speech），这里不认字。
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

RATE = 48_000         # 按应用抓到的声音（automation/io/mac_audio）
LOUD = 0.01           # 一小段的音量（均方根，满幅 = 1）到这么大算有声音
WAIT_START = 4.0      # 动作做完这么久还没声音：算没听到
QUIET = 1.2           # 有过声音后安静这么久：算放完了（说话中间的停顿短于它）
MAX_SECONDS = 75.0    # 最长录这么久（聊天软件的语音一条最长 60 秒）
PAD = 0.3             # 头尾各多留一点，第一个字不被切掉
TICK = 0.1            # 隔多久看一次


class ListenError(RuntimeError):
    """录不了（没有权限、找不到程序）：说清楚原因。"""


@dataclass(frozen=True)
class Heard:
    samples: np.ndarray   # 单声道 float32（-1..1），采样率 rate；没听到是空的
    rate: int
    started: bool         # 听到声音了
    cut: bool = False     # 到了最长时间还没放完，后面的没录

    @property
    def seconds(self) -> float:
        return len(self.samples) / self.rate if self.rate else 0.0


class Recording:
    """抓声音的回调往这里放（系统线程），等的那边随时看有没有声音、什么时候停的。"""

    def __init__(self, rate: int = RATE):
        self.rate = rate
        self._lock = threading.Lock()
        self._chunks: list[tuple[float, np.ndarray]] = []
        self.first_loud: float | None = None
        self.last_loud: float | None = None

    def push(self, at: float, pcm: np.ndarray) -> None:
        """at：这一段第一个采样的时刻（time.monotonic）；pcm：int16 (采样数, 声道数) 或单声道 float。"""
        x = np.asarray(pcm)
        x = x.astype(np.float32) / 32768 if x.dtype == np.int16 else x.astype(np.float32)
        mono = x.mean(axis=1) if x.ndim == 2 else x
        if not mono.size:
            return
        loud = float(np.sqrt(np.mean(mono ** 2))) >= LOUD
        with self._lock:
            self._chunks.append((at, mono))
            if loud:
                end = at + len(mono) / self.rate
                self.first_loud = at if self.first_loud is None else self.first_loud
                self.last_loud = end

    def heard(self, cut: bool = False) -> Heard:
        """有声音的那一段（头尾各留 PAD），接成一条。"""
        with self._lock:
            chunks, first, last = list(self._chunks), self.first_loud, self.last_loud
        if first is None or last is None or not chunks:
            return Heard(np.zeros(0, np.float32), self.rate, False)
        start = chunks[0][0]
        whole = np.concatenate([c for _, c in chunks])
        a = max(0, int((first - PAD - start) * self.rate))
        b = min(len(whole), int((last + PAD - start) * self.rate))
        return Heard(np.ascontiguousarray(whole[a:b]), self.rate, True, cut)


AUTOPLAY = 1.6         # 听完一条，很多聊天软件自己接着放下一条没听过的：等这么久，没自己放才去点
SPARE = 0.6            # 知道有多长的：到点再多录这么久


def record_each(start_tap: Callable[[Callable[[float, np.ndarray], None]], object],
                notes: list[tuple[Callable[[], None], float]], *, check: Callable[[], None] = lambda: None,
                clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                rate: int = RATE) -> list[Heard]:
    """挨着的几条语音，一次听完（一直抓着声音）：notes = [(点它, 它有几秒)]，返回每条的声音。
    知道有多长，所以按时长收，说话中间停一两秒不会被当成放完了；上一条完了自己接着放的不再点（再点就停了）。"""
    now_on = Recording(rate)
    lock = threading.Lock()

    def push(at: float, pcm: np.ndarray) -> None:
        with lock:
            rec = now_on
        rec.push(at, pcm)

    tap, out = start_tap(push), []
    try:
        for i, (press, seconds) in enumerate(notes):
            rec = Recording(rate)
            with lock:
                now_on = rec
            began, pressed = clock(), i == 0
            if pressed:
                press()
                began = clock()
            limit = min(MAX_SECONDS, seconds + SPARE)
            while True:
                check()
                sleep(TICK)
                now = clock()
                if rec.first_loud is None:
                    if not pressed and now - began > AUTOPLAY:
                        pressed = True
                        press()
                        began = clock()
                    elif pressed and now - began > WAIT_START:
                        break
                    continue
                if now - rec.first_loud >= limit:
                    break
            out.append(rec.heard(cut=seconds > MAX_SECONDS))
        return out
    finally:
        stop = getattr(tap, "stop", None)
        if stop is not None:
            stop()


def record(start_tap: Callable[[Callable[[float, np.ndarray], None]], object], act: Callable[[], None], *,
           check: Callable[[], None] = lambda: None, clock: Callable[[], float] = time.monotonic,
           sleep: Callable[[float], None] = time.sleep, rate: int = RATE, wait_start: float = WAIT_START,
           quiet: float = QUIET, max_seconds: float = MAX_SECONDS) -> Heard:
    """start_tap(回调) 开始抓声音，返回有 stop() 的东西（开不了抛 ListenError）；然后 act()，等声音放完。
    check：每次看之前调一下（用户喊停时它抛异常，照样停掉抓声音）。"""
    rec = Recording(rate)
    tap = start_tap(rec.push)
    try:
        act()
        began = clock()
        while True:
            check()
            sleep(TICK)
            now = clock()
            if rec.first_loud is None:
                if now - began > wait_start:
                    return rec.heard()
                continue
            if now - (rec.last_loud or now) > quiet:
                return rec.heard()
            if now - rec.first_loud > max_seconds:
                return rec.heard(cut=True)
    finally:
        stop = getattr(tap, "stop", None)
        if stop is not None:
            stop()
