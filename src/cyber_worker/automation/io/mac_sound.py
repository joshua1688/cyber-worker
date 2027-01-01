"""macOS：用 sounddevice（PortAudio → Core Audio）把 sounds.Mixer 混好的声音送进声卡。

和 Windows 一样自己混音，几个声音叠在一起响（打字时一个字的声音还没完，下一个字就来了）；
录制 / 执行开始的提示音走 afplay，是另一个音频流，不会互相打断。

声音是单声道，但流按立体声开、两个声道写同样的采样：Mac 上单声道的流只进左声道
（内置扬声器听着小一半、耳机只有左耳响），Windows 的 waveOut 则会自动送到两边。

PortAudio 在自己的音频线程里回调要下一块声音：play() 只把声音放进队列，回调里取出来交给 Mixer。
第一次出声时打开声卡，安静一会儿就关掉，不一直占着声卡。
"""

from __future__ import annotations

import queue
import random
import threading
import time

from cyber_worker.automation.io.sounds import RATE, KeyPace, Mixer, cues, pick

BLOCK = 512  # 每块采样数（约 12 毫秒），和 Windows 一样
IDLE_CLOSE = 1.5  # 安静这么久就关掉声卡（秒）


class MacSound:
    """Sound 的 macOS 实现。play() 只把声音放进队列，开关声卡在自己的线程里，混音在音频回调里。"""

    def __init__(self) -> None:
        self._q: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._rng = random.Random()
        self._pace = KeyPace()

    def play(self, kind: str, **kw) -> None:
        todo = cues(kind, kw)
        if not todo:
            return
        with self._lock:
            placed = self._pace.fit(todo, time.monotonic())
            if self._thread is None or not self._thread.is_alive():  # 和 Windows 一样：close() 之后再 play() 照常出声
                self._closed.clear()
                self._thread = threading.Thread(target=self._loop, name="sounds", daemon=True)
                self._thread.start()
        for name, delay, gain in placed:
            self._q.put((pick(name, self._rng) * gain, delay))

    def close(self) -> None:
        self._closed.set()
        self._q.put(None)  # 叫醒在等声音的线程
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)  # 等它把声卡关好：程序紧接着退出时，关到一半会被 Core Audio 报错

    def _loop(self) -> None:
        mixer = Mixer()  # 跨几次开关声卡都用这一个：关声卡那一刻刚取出来的声音下次接着放
        while not self._closed.is_set():
            item = self._q.get()  # 安静时就在这里等，不占声卡
            if item is not None:
                mixer.add(*item)
            if mixer.active and not self._stream(mixer):
                _feed(self._q, Mixer())  # 声卡打不开：这次排着的声音都不放了
                mixer = Mixer()

    def _stream(self, mixer: Mixer) -> bool:
        """打开声卡一直送声音，直到安静了 IDLE_CLOSE 秒或 close()。返回 False = 声卡打不开。"""
        import sounddevice as sd

        last_sound = [time.monotonic()]

        def callback(outdata, frames, _time, _status) -> None:
            _feed(self._q, mixer)
            outdata[:] = mixer.mix(frames)[:, None]  # 左右声道一样
            if mixer.active:
                last_sound[0] = time.monotonic()

        try:
            stream = sd.OutputStream(samplerate=RATE, channels=2, dtype="int16", blocksize=BLOCK,
                                     latency="low", callback=callback)
        except Exception:  # noqa: BLE001 —— 没有输出设备、被占用
            return False
        with stream:
            while not self._closed.wait(0.1):
                if time.monotonic() - last_sound[0] > IDLE_CLOSE and self._q.empty():
                    break
        return True


def _feed(q: queue.Queue, mixer: Mixer) -> None:
    """把排着的声音都交给 mixer（None 是 close() 的叫醒信号，跳过）。"""
    try:
        while True:
            item = q.get_nowait()
            if item is not None:
                mixer.add(*item)
    except queue.Empty:
        pass

