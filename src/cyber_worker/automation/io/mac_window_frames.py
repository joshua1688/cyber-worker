"""macOS：一个窗口的画面推流（ScreenCaptureKit 窗口过滤），给按区域订阅的变化检测用（automation/vision/window_watch）。

只要窗口自己的像素（被别的窗口挡住也一样），低帧率；画面不动时系统不发帧，几乎不占资源。
"""
from __future__ import annotations

import threading
import time
from contextlib import suppress

import CoreMedia
import numpy as np
import objc
import Quartz
import ScreenCaptureKit as SC
from Foundation import NSObject

from cyber_worker.automation.io import sc_streams

FPS = 2          # 监控不用快：一秒两帧够看出有没有新消息
WAIT = 3.0       # 等系统给窗口列表、开流最多这么久


class _Out(NSObject):
    def initWithCallback_(self, on_frame):
        self = objc.super(_Out, self).init()
        self.on_frame = on_frame
        return self

    def stream_didOutputSampleBuffer_ofType_(self, stream, sample, kind):
        if kind != SC.SCStreamOutputTypeScreen:
            return
        try:
            pixels = CoreMedia.CMSampleBufferGetImageBuffer(sample)
            if pixels is None:  # 画面没变时系统也会来一次空帧
                return
            Quartz.CVPixelBufferLockBaseAddress(pixels, 1)
            try:
                w, h = Quartz.CVPixelBufferGetWidth(pixels), Quartz.CVPixelBufferGetHeight(pixels)
                row = Quartz.CVPixelBufferGetBytesPerRow(pixels)
                raw = np.frombuffer(Quartz.CVPixelBufferGetBaseAddress(pixels).as_buffer(h * row), np.uint8)
                bgr = raw.reshape(h, row)[:, :w * 4].reshape(h, w, 4)[:, :, :3].copy()
            finally:
                Quartz.CVPixelBufferUnlockBaseAddress(pixels, 1)
            self.on_frame(bgr, time.monotonic())
        except Exception:  # noqa: BLE001, S110 —— 丢一帧没关系，不能抛回系统线程
            pass


class WindowFrames:
    """一个窗口（CGWindowID）的画面推流。开不起来（没权限、窗口没了）start 返回 False。"""

    def __init__(self, window_id: int, size: tuple[float, float], scale: float, on_frame) -> None:
        self.window_id, self.size, self.scale = int(window_id), size, scale
        self._out = _Out.alloc().initWithCallback_(on_frame)
        self._stream = None
        self.error = ""

    def start(self) -> bool:
        ready, found = threading.Event(), {}

        def got(content, error):
            found.update(content=content)
            ready.set()

        SC.SCShareableContent.getShareableContentWithCompletionHandler_(got)
        if not ready.wait(WAIT) or found.get("content") is None:
            return False
        target = next((w for w in found["content"].windows() if int(w.windowID()) == self.window_id), None)
        if target is None:
            return False
        config = SC.SCStreamConfiguration.alloc().init()
        config.setWidth_(max(2, int(self.size[0] * self.scale)))
        config.setHeight_(max(2, int(self.size[1] * self.scale)))
        config.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, FPS))
        config.setPixelFormat_(1111970369)  # kCVPixelFormatType_32BGRA
        config.setShowsCursor_(False)
        config.setQueueDepth_(3)
        stream = SC.SCStream.alloc().initWithFilter_configuration_delegate_(
            SC.SCContentFilter.alloc().initWithDesktopIndependentWindow_(target), config, None)
        added, _error = stream.addStreamOutput_type_sampleHandlerQueue_error_(self._out, SC.SCStreamOutputTypeScreen, None, None)
        if not added:
            return False
        started, failed = threading.Event(), []

        def began(error):
            if error is not None:
                failed.append(error)
            started.set()
        stream.startCaptureWithCompletionHandler_(began)
        if not started.wait(WAIT) or failed:
            self.error = str(failed[0]) if failed else "开流没有回应"
            return False
        self._stream = stream
        sc_streams.track(self)  # 退出前停掉
        return True

    def stop(self) -> None:
        sc_streams.untrack(self)
        stream, self._stream = self._stream, None
        if stream is not None:
            done = threading.Event()
            with suppress(Exception):
                stream.stopCaptureWithCompletionHandler_(lambda _e: done.set())
                done.wait(3)
