"""macOS 按应用抓声音（per-application audio capture）：ScreenCaptureKit 的内容过滤器只包含目标应用，
只要声音（视频压到 2×2、每秒 1 帧不用），排除本进程。用户电脑上别的声音（音乐、通话）不会进来。

回调拿到的是 48 kHz 立体声 Float32（非交错），转成 int16 交错 (采样数, 2)，连同第一个采样的时刻
（time.monotonic，和画面帧同一个时钟）交给 on_audio。出错只记一句，不影响游戏和录像。
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable

import CoreMedia
import numpy as np
import objc
import ScreenCaptureKit as SC
from Foundation import NSObject

from cyber_worker.automation.io import sc_streams

RATE = 48_000
CHANNELS = 2
NON_INTERLEAVED = 0x20  # kAudioFormatFlagIsNonInterleaved
FLOAT = 0x1             # kAudioFormatFlagIsFloat
WAIT = 5


def to_int16(raw: bytes, frames: int, channels: int = CHANNELS, planar: bool = True, floating: bool = True) -> np.ndarray:
    """系统给的 PCM 字节 → int16 交错 (采样数, 声道数)。"""
    x = np.frombuffer(raw, np.float32) if floating else np.frombuffer(raw, np.int16).astype(np.float32) / 32768
    x = x[: frames * channels]
    x = x.reshape(channels, frames).T if planar else x.reshape(frames, channels)
    if channels == 1:
        x = np.repeat(x, 2, axis=1)
    return (np.clip(x[:, :2], -1, 1) * 32767).astype(np.int16)


def _format(sample) -> tuple[int, bool, bool]:
    """(声道数, 非交错, 浮点)；读不到格式描述时按 ScreenCaptureKit 的默认（2 声道、非交错、Float32）。"""
    try:
        desc = CoreMedia.CMAudioFormatDescriptionGetStreamBasicDescription(CoreMedia.CMSampleBufferGetFormatDescription(sample))
        asbd = desc[0] if isinstance(desc, tuple | list) else desc
        flags = int(asbd.mFormatFlags)
        return int(asbd.mChannelsPerFrame) or CHANNELS, bool(flags & NON_INTERLEAVED), bool(flags & FLOAT)
    except Exception:  # noqa: BLE001 —— pyobjc 版本不同返回形式不同：用默认
        return CHANNELS, True, True


class _Audio(NSObject):
    def initWithCallback_(self, on_audio):
        self = objc.super(_Audio, self).init()
        self.on_audio = on_audio
        self.chunks = 0
        return self

    def stream_didOutputSampleBuffer_ofType_(self, stream, sample, kind):
        if kind != SC.SCStreamOutputTypeAudio:
            return
        try:
            frames = int(CoreMedia.CMSampleBufferGetNumSamples(sample))
            block = CoreMedia.CMSampleBufferGetDataBuffer(sample)
            if not frames or block is None:
                return
            length = CoreMedia.CMBlockBufferGetDataLength(block)
            status, raw = CoreMedia.CMBlockBufferCopyDataBytes(block, 0, length, None)
            if status != 0 or not raw:
                return
            channels, planar, floating = _format(sample)
            pcm = to_int16(bytes(raw), frames, channels, planar, floating)
            self.chunks += 1
            self.on_audio(time.monotonic() - frames / RATE, pcm)
        except Exception:  # noqa: BLE001, S110 —— 丢一段声音没关系，不能抛回系统线程
            pass


class AppAudioTap:
    """抓一个进程（pid）的声音。start() 成功返回 True；stop() 结束。"""

    def __init__(self, pid: int, on_audio: Callable[[float, np.ndarray], None]):
        self.pid, self.on_audio = pid, on_audio
        self._stream = None
        self._out = None
        self.error = ""

    def start(self) -> bool:
        ready, found = threading.Event(), {}

        def got(content, error):
            found.update(content=content, error=error)
            ready.set()

        SC.SCShareableContent.getShareableContentWithCompletionHandler_(got)
        if not ready.wait(WAIT) or found.get("content") is None:
            self.error = "抓屏服务没有响应或没有权限"
            return False
        content = found["content"]
        apps = [a for a in content.applications() if int(a.processID()) == int(self.pid)]
        displays = list(content.displays())
        if not apps or not displays:
            self.error = "找不到游戏程序"
            return False
        config = SC.SCStreamConfiguration.alloc().init()
        config.setWidth_(2)
        config.setHeight_(2)
        config.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, 1))
        config.setCapturesAudio_(True)
        config.setSampleRate_(RATE)
        config.setChannelCount_(CHANNELS)
        config.setExcludesCurrentProcessAudio_(True)
        flt = SC.SCContentFilter.alloc().initWithDisplay_includingApplications_exceptingWindows_(displays[0], apps, [])
        self._out = _Audio.alloc().initWithCallback_(self.on_audio)
        self._stream = SC.SCStream.alloc().initWithFilter_configuration_delegate_(flt, config, None)
        added, error = self._stream.addStreamOutput_type_sampleHandlerQueue_error_(
            self._out, SC.SCStreamOutputTypeAudio, None, None)
        if not added:
            self.error = f"抓声音启动失败：{error}"
            self._stream = None
            return False
        started = threading.Event()
        self._stream.startCaptureWithCompletionHandler_(lambda _e: started.set())
        sc_streams.track(self)  # 退出前停掉
        started.wait(WAIT)
        return True

    @property
    def chunks(self) -> int:
        return self._out.chunks if self._out is not None else 0

    def stop(self) -> None:
        sc_streams.untrack(self)
        stream, self._stream = self._stream, None
        if stream is not None:
            done = threading.Event()
            stream.stopCaptureWithCompletionHandler_(lambda _e: done.set())
            done.wait(3)
