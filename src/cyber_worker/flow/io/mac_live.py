"""macOS 的直播：私有 CGVirtualDisplay 建虚拟屏，ScreenCaptureKit 抓画面，AX 操作计算器。

不用 CGDisplayCreateImage / CGWindowListCreateImage：实测它们会突然变成一次卡 5～30 秒（主屏也一样）。

CGVirtualDisplay 没有官方文档，系统升级可能失效，所以出错都变成 LiveError，让页面说清楚。
操作计算器只读控件树、按控件：不动鼠标键盘，不抢前台，也不改它的任何设定。
"""

from __future__ import annotations

import base64
import functools
import gc
import json
import os
import plistlib
import re
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.parse
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

import CoreMedia
import cv2
import HIServices as AX
import numpy as np
import objc
import Quartz
import ScreenCaptureKit as SC
from AppKit import NSApplicationActivateIgnoringOtherApps, NSPasteboard, NSPasteboardTypeString, NSRunningApplication, NSScreen
from Foundation import NSAppleEventDescriptor, NSObject, NSPoint, NSSize

from cyber_worker.flow.frame_share import FrameWriter
from cyber_worker.flow.io import sc_streams
from cyber_worker.flow.io.base import WindowGeometry
from cyber_worker.flow.io.mac_post import HOLD_PRIMER_GAP, Gesture
from cyber_worker.flow.live import BLIND_CHARS, NOT_FOUND, TOGGLE_OFF, TOGGLE_ON, LiveError, Rect
from cyber_worker.flow.locator.text import normalize
from cyber_worker.flow.observation import scroll_words
from cyber_worker.flow.vision.change import Change, ChangeFeed, PixelChanges, overlaps, where_in
from cyber_worker.flow.vision.change_kind import classify

BASE = 1920, 1080  # 虚拟屏「看起来」多大：比例跟你的屏幕走，大小不跟分辨率涨（4K 屏也一样大，只是更清楚）
MAX_LONG = 2560  # 带鱼屏最宽到这里
STREAM_SCALE = 1  # 原样传：缩小后全屏放大，字会糊（只在本机传，不缩也不费事）
STREAM_FPS = 25
SHARE_FPS = 60  # 画面分给游戏智能体时：它按 60 帧调的，蛇 0.15 秒一格，帧少了来不及转弯（直播照样只压 25 帧）
FIRST_FRAME_WAIT = 15.0  # 抓屏服务第一次启动可能要好几秒
BGRA = 1111970369  # kCVPixelFormatType_32BGRA
JPEG_QUALITY = 90  # 75 时文字边缘起毛，全屏看得出来
OPEN_WAIT = 15.0
RELAUNCH_AFTER = 4.0  # 后台打开这么久还没窗口：关掉重开一次（正常 0.3 秒就有窗口）
QUIT_WAIT = 5.0  # 关掉等它退干净的时间，过了就强制退
SERIAL = 0x43574C56

objc.registerMetaDataForSelector(b"CGVirtualDisplayMode", b"initWithWidth:height:refreshRate:",
                                 {"arguments": {2: {"type": b"I"}, 3: {"type": b"I"}, 4: {"type": b"d"}}})
objc.registerMetaDataForSelector(b"CGVirtualDisplayDescriptor", b"setSizeInMillimeters:",
                                 {"arguments": {2: {"type": b"{CGSize=dd}"}}})

CHAR_KEYS = {".": "点", "+": "加", "-": "减", "*": "乘", "×": "乘", "x": "乘", "X": "乘", "/": "除", "÷": "除"}
# 系统语言不同，按钮叫法不同
NAMES = {**{d: (d,) for d in "0123456789"},
         "点": ("点", "小数点", "Decimal", "decimal", "Point"), "加": ("加", "Add", "add"), "减": ("减", "Subtract", "subtract"),
         "乘": ("乘", "Multiply", "multiply"), "除": ("除", "Divide", "divide"), "等于": ("等于", "Equals", "equals"),
         "全部清除": ("全部清除", "All Clear", "清除", "Clear")}


def display_size(width: float, height: float) -> tuple[int, int]:
    """按你的屏幕比例定虚拟屏大小（点）。比 16:9 宽的保持高 1080 加宽，比 16:9 高的保持宽 1920 加高；
    比例限制在 4:3 到 32:9 之间，边长取偶数。"""
    w0, h0 = BASE
    ratio = width / height if width > 0 and height > 0 else w0 / h0
    ratio = min(max(ratio, 4 / 3), 32 / 9)
    if ratio >= w0 / h0:
        w, h = min(h0 * ratio, MAX_LONG), h0
    else:
        w, h = w0, w0 / ratio
    return int(round(w / 2) * 2), int(round(h / 2) * 2)


def main_screen_size() -> tuple[int, int]:
    """主屏幕的大小（点），定虚拟屏比例用。"""
    b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
    return display_size(b.size.width, b.size.height)


def system_cursor() -> tuple[bytes, float, float] | None:
    """系统现在的箭头光标：PNG + 点击点。在子进程里取，工作室主进程不碰 NSApplication（AppKit 要主线程）。"""
    code = (
        "import AppKit,base64,json;AppKit.NSApplication.sharedApplication();c=AppKit.NSCursor.arrowCursor();"
        "r=AppKit.NSBitmapImageRep.imageRepWithData_(c.image().TIFFRepresentation());"
        "d=r.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG,{});h=c.hotSpot();s=c.image().size();"
        "print(json.dumps([base64.b64encode(bytes(d)).decode(),h.x/s.width,h.y/s.height]))"
    )
    try:
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=10, check=True).stdout
        png, hx, hy = json.loads(out)
    except (subprocess.SubprocessError, ValueError, OSError):
        return None
    return base64.b64decode(png), hx, hy


def _dirty_rects(sample) -> list | None:
    """抓屏服务说这一帧哪几块动过（dirty rects，画面像素）；说不出来就 None（整帧都比）。"""
    try:
        info = CoreMedia.CMSampleBufferGetSampleAttachmentsArray(sample, False)[0]
        rects = info.get(SC.SCStreamFrameInfoDirtyRects)
        if rects is None:
            return None
        out = []
        for d in rects:
            ok, r = Quartz.CGRectMakeWithDictionaryRepresentation(d, None)
            if ok:
                out.append((r.origin.x, r.origin.y, r.size.width, r.size.height))
        return out
    except Exception:  # noqa: BLE001
        return None


class _Frames(NSObject):
    """抓屏服务的回调：每来一帧压成 JPEG，只留最新的。出错也不能抛回系统线程。"""

    def init(self):
        self = objc.super(_Frames, self).init()
        self.latest = None
        self.at = 0.0  # 最新这一帧什么时候到的
        self.tap = None  # 另有人要原样的画面（游戏智能体）：每帧交给它一份，见 MacVirtualDisplay.share
        self.changes = None  # 每帧找画面哪里变了（变化检测），见 MacVirtualDisplay._pixel_changes
        self.first = threading.Event()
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
                bgr = raw.reshape(h, row)[:, :w * 4].reshape(h, w, 4)[:, :, :3]
                if self.changes is not None:
                    with suppress(Exception):  # 找不出变化不影响画面
                        self.changes(bgr, _dirty_rects(sample))
                if self.tap is not None:
                    self.tap(bgr)
                    if time.monotonic() - self.at < 1 / STREAM_FPS:  # 直播用不了这么多帧：不压 JPEG
                        return
                ok, jpeg = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
            finally:
                Quartz.CVPixelBufferUnlockBaseAddress(pixels, 1)
            if ok:
                self.latest = jpeg.tobytes()
                self.at = time.monotonic()
                self.first.set()
        except Exception:  # noqa: BLE001, S110 —— 丢一帧没关系
            pass


def display_origins() -> dict[int, tuple[float, float]]:
    """现在每块屏的左上角（全局坐标，点）。"""
    out = {}
    for d in Quartz.CGGetActiveDisplayList(32, None, None)[1]:
        b = Quartz.CGDisplayBounds(d)
        out[int(d)] = (b.origin.x, b.origin.y)
    return out


def keep_arrangement(before: dict[int, tuple[float, float]], new_id: int) -> None:
    """加一块屏时系统会重排显示器（新屏可能插到中间、把别的屏挤开）；窗口按全局坐标留在原地，就落到了别的屏上
    （正在玩的游戏窗口落到新帮手的屏上，和它开的计算器叠在一起，游戏那块屏上反而空了）。
    所以把原有的屏放回原位，新屏放到最右边。每块虚拟屏开出来都这样做（帮手的屏、直播场景屏）。"""
    now = display_origins()
    moved = {d: xy for d, xy in before.items() if d in now and now[d] != xy}
    right = max((x + Quartz.CGDisplayBounds(d).size.width for d, (x, _) in before.items()), default=0)  # 按原来的位置算
    if not moved and now.get(new_id, (0, 0))[0] >= right:
        return
    err, config = Quartz.CGBeginDisplayConfiguration(None)
    if err:
        return
    for d, (x, y) in before.items():
        if d in now:
            Quartz.CGConfigureDisplayOrigin(config, d, int(x), int(y))
    Quartz.CGConfigureDisplayOrigin(config, new_id, int(right), 0)
    Quartz.CGCompleteDisplayConfiguration(config, Quartz.kCGConfigureForSession)


def restore_arrangement(before: dict[int, tuple[float, float]]) -> None:
    """关掉一块屏后系统也会重排剩下的屏：挪了的放回原位（留着的虚拟屏、正在用的帮手的屏上的窗口才对得上）。"""
    now = display_origins()
    moved = {d: xy for d, xy in before.items() if d in now and now[d] != xy}
    if not moved:
        return
    err, config = Quartz.CGBeginDisplayConfiguration(None)
    if err:
        return
    for d, (x, y) in moved.items():
        Quartz.CGConfigureDisplayOrigin(config, d, int(x), int(y))
    Quartz.CGCompleteDisplayConfiguration(config, Quartz.kCGConfigureForSession)


class _WindowShare:
    """每来一帧，把窗口那一块（全局坐标，点）原样写进共享内存，给游戏智能体。窗口挪了改 rect 就行。
    这块屏在全局坐标里的位置每帧都重新问：别的帮手新开一块虚拟屏时系统会重排各块屏，这块屏跟着挪，
    拿开始时的位置去裁就裁错了地方（游戏智能体看不到自己，每局一开局就当成结束了）。"""

    def __init__(self, writer: FrameWriter, display: Callable[[], tuple[float, float, float]],
                 rect: tuple[float, float, float, float]):
        self.writer, self.display, self.rect = writer, display, rect

    def __call__(self, bgr: np.ndarray) -> None:
        bx, by, bw = self.display()
        x, y, w, h = self.rect
        k = bgr.shape[1] / bw  # 画面像素 / 点
        x0, y0 = max(0, round((x - bx) * k)), max(0, round((y - by) * k))
        part = bgr[y0:y0 + round(h * k), x0:x0 + round(w * k)]
        if part.size == 0:
            return
        if k != 1:  # 智能体按点算尺寸
            part = cv2.resize(part, (round(w), round(h)), interpolation=cv2.INTER_AREA)
        self.writer.write(part[:, :, ::-1])


_SERIALS: set[int] = set()  # 开着的虚拟屏用了哪些序号：几个帮手同时干活时各一块，序号不能重
_SERIALS_LOCK = threading.Lock()
_FRONT = threading.Lock()  # 把程序换到前台做一下：几个帮手不能同时换，不然前台被抢来抢去


class MacVirtualDisplay:
    def __init__(self) -> None:
        self._serial = 0
        self._display = None
        self._id = 0
        self._size = BASE
        self._stream = None
        self._frames = None
        self.changes = ChangeFeed()  # 这块屏上的画面变化（像素那一路；程序的通知也报进来）

    def _take_serial(self) -> int:
        """最小的一个空着的序号：只有一块时总是同一个（系统记得它放在哪）。"""
        with _SERIALS_LOCK:
            if not self._serial:
                self._serial = next(SERIAL + i for i in range(64) if SERIAL + i not in _SERIALS)
                _SERIALS.add(self._serial)
            return self._serial

    @staticmethod
    def _make_display(width: int, height: int, serial: int = SERIAL):
        """建一块虚拟屏；系统没建出来就抛错（由 start 重试）。"""
        d = objc.lookUpClass("CGVirtualDisplayDescriptor").alloc().init()
        d.setName_("赛博打工人")
        d.setMaxPixelsWide_(width)
        d.setMaxPixelsHigh_(height)
        d.setSizeInMillimeters_((width * 0.25, height * 0.25))
        d.setVendorID_(0xC0DE)
        d.setProductID_(1)
        d.setSerialNum_(serial)
        display = objc.lookUpClass("CGVirtualDisplay").alloc().initWithDescriptor_(d)
        settings = objc.lookUpClass("CGVirtualDisplaySettings").alloc().init()
        settings.setHiDPI_(0)
        settings.setModes_([objc.lookUpClass("CGVirtualDisplayMode").alloc()
                            .initWithWidth_height_refreshRate_(width, height, 60)])
        if display is None or not display.applySettings_(settings) or not display.displayID():
            raise RuntimeError("系统没有建出虚拟屏")
        return display

    def start(self, size: tuple[int, int] | None = None, serial: int | None = None) -> Rect:
        """size：固定分辨率（直播场景用 16:9）；不给就按主屏的比例。serial：固定序列号（直播场景用自己的，
        不占帮手的序号段）；不给就取最小的空闲序号。"""
        if not Quartz.CGPreflightScreenCaptureAccess():
            raise LiveError("没有屏幕录制权限，看不到虚拟屏的画面",
                            "到 系统设置 › 隐私与安全性 › 屏幕录制 里打开终端的权限，然后重启工作室。")
        self._size = size or main_screen_size()  # 每个任务开始时按当时的屏幕定：换了显示器，下个任务就跟上
        before = display_origins()
        display, error = None, None
        for attempt in range(3):  # 上一个任务的虚拟屏刚关、系统还没收走时建不出来：清一下、等一会儿再建
            try:
                display = self._make_display(*self._size, serial or self._take_serial())
                break
            except Exception as e:  # noqa: BLE001 —— 系统接口报什么都只是「这次没建出来」
                error = e
                gc.collect()
                time.sleep(1 + attempt)
        if display is None:
            raise LiveError("虚拟屏没建出来", f"可能是上一个任务的虚拟屏还没关掉，等几秒再试。系统返回：{error}")
        self._display, self._id = display, int(display.displayID())
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:  # 系统要一会儿才把它排进显示器列表
            if self._id in Quartz.CGGetActiveDisplayList(32, None, None)[1]:
                break
            time.sleep(0.05)
        else:
            self.stop()
            raise LiveError("虚拟屏建好了，但系统没有启用它", "再试一次；还不行就重启工作室。")
        keep_arrangement(before, self._id)
        b = Quartz.CGDisplayBounds(self._id)
        try:
            self._start_stream()
        except LiveError:
            self.stop()
            raise
        return (b.origin.x, b.origin.y, b.size.width, b.size.height)

    def _start_stream(self) -> None:
        ready = threading.Event()
        found: dict = {}

        def got(content, error):
            found.update(content=content, error=error)
            ready.set()

        SC.SCShareableContent.getShareableContentWithCompletionHandler_(got)
        if not ready.wait(FIRST_FRAME_WAIT):
            raise LiveError("系统的抓屏服务没有响应", "再试一次；还不行就重启电脑。")
        if found.get("content") is None:  # 权限被拒时这里才知道（CGPreflightScreenCaptureAccess 可能还说有权限）
            raise LiveError("系统拒绝了屏幕录制，看不到虚拟屏的画面",
                            "到 系统设置 › 隐私与安全性 › 屏幕录制 里打开终端的权限，然后重启工作室。")
        screens = [d for d in found["content"].displays() if d.displayID() == self._id]
        if not screens:
            raise LiveError("抓屏服务找不到这块虚拟屏", "再试一次。")
        config = SC.SCStreamConfiguration.alloc().init()
        config.setWidth_(int(round(self._size[0] * STREAM_SCALE / 2) * 2))
        config.setHeight_(int(round(self._size[1] * STREAM_SCALE / 2) * 2))
        config.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, STREAM_FPS))
        config.setPixelFormat_(BGRA)
        config.setShowsCursor_(False)  # 真实鼠标不属于这块屏；Agent 的光标由页面画
        config.setQueueDepth_(3)
        self._config = config
        self._frames = _Frames.alloc().init()
        self._frames.changes = self._pixel_changes()
        self._stream = SC.SCStream.alloc().initWithFilter_configuration_delegate_(
            SC.SCContentFilter.alloc().initWithDisplay_excludingWindows_(screens[0], []), config, None)
        added, error = self._stream.addStreamOutput_type_sampleHandlerQueue_error_(
            self._frames, SC.SCStreamOutputTypeScreen, None, None)
        if not added:
            raise LiveError("抓屏服务启动失败", f"系统返回：{error}")
        self._stream.startCaptureWithCompletionHandler_(lambda _error: None)
        sc_streams.track(self)  # 退出前停掉：解释器收尾时再来一帧会让进程崩掉
        if not self._frames.first.wait(FIRST_FRAME_WAIT):  # 等真的有画面，免得开头的操作看不到
            raise LiveError("等了很久也没有收到虚拟屏的画面", "确认屏幕录制权限开着，再试一次。")

    def frame(self) -> bytes | None:
        return self._frames.latest if self._frames is not None else None

    def frame_at(self) -> float:
        return self._frames.at if self._frames is not None else 0.0

    def _pixel_changes(self) -> Callable[[np.ndarray, list | None], None]:
        """每帧找变化（在抓屏的线程里，一帧不到 2 毫秒），换成全局坐标（点）报进变化流。"""
        finder, where = PixelChanges(), {"at": 0.0, "b": None}

        def seen(bgr: np.ndarray, dirty: list | None) -> None:
            now = time.monotonic()
            if now - where["at"] > 1.0:  # 屏的位置每秒问一次（别的屏开关时系统会挪它）
                where["at"], where["b"] = now, Quartz.CGDisplayBounds(self._id)
            b = where["b"]
            k = b.size.width / bgr.shape[1]  # 点 / 画面像素
            for x, y, w, h in finder.feed(bgr, dirty, now):
                self.changes.post(Change(now, (b.origin.x + x * k, b.origin.y + y * k, w * k, h * k), "pixels"))
        return seen

    def crop(self, x: float, y: float, w: float, h: float, data: bytes | None = None) -> np.ndarray | None:
        """从直播用的画面流里把屏幕上这一块裁出来（全局坐标，点）。data = 用哪一帧（默认最新的）。
        没有画面、不在这块屏上就返回 None。"""
        data = data if data is not None else self.frame()
        if data is None or not self._id:
            return None
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None
        b = Quartz.CGDisplayBounds(self._id)
        k = img.shape[1] / b.size.width  # 画面像素 / 点
        x0, y0 = round((x - b.origin.x) * k), round((y - b.origin.y) * k)
        x1, y1 = round(x0 + w * k), round(y0 + h * k)
        if x0 < 0 or y0 < 0 or x1 > img.shape[1] or y1 > img.shape[0] or x1 <= x0 or y1 <= y0:
            return None
        return img[y0:y1, x0:x1].copy()

    def share(self, rect: tuple[float, float, float, float]) -> str:
        """把这个窗口的画面原样分给别的进程：返回共享内存的名字（flow/frame_share.FrameReader 读）。"""
        self.unshare()
        writer = FrameWriter(int(rect[2]) + 64, int(rect[3]) + 64)  # 留点余量：窗口稍微变大也放得下
        self._share = _WindowShare(writer, self._bounds, rect)
        if self._frames is not None:
            self._frames.tap = self._share
        self._fps(SHARE_FPS)
        return writer.name

    def _bounds(self) -> tuple[float, float, float]:
        """这块屏现在在全局坐标里的左上角和宽（点）。"""
        b = Quartz.CGDisplayBounds(self._id)
        return b.origin.x, b.origin.y, b.size.width

    def _fps(self, fps: int) -> None:
        """改录屏的帧率（不用停）。改不了就照旧：只是游戏玩得差一点。"""
        stream, config = self._stream, getattr(self, "_config", None)
        if stream is None or config is None:
            return
        config.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, fps))
        done = threading.Event()
        stream.updateConfiguration_completionHandler_(config, lambda _error: done.set())
        done.wait(2)

    def move_share(self, rect: tuple[float, float, float, float]) -> None:
        if getattr(self, "_share", None) is not None:
            self._share.rect = rect

    def unshare(self) -> None:
        share, self._share = getattr(self, "_share", None), None
        if self._frames is not None:
            self._frames.tap = None
        if share is not None:
            self._fps(STREAM_FPS)
        if share is not None:
            share.writer.close()

    def stop(self) -> None:
        sc_streams.untrack(self)
        self.unshare()
        stream, self._stream = self._stream, None
        if stream is not None:
            stopped = threading.Event()
            stream.stopCaptureWithCompletionHandler_(lambda _error: stopped.set())
            stopped.wait(3)
        gone = self._id
        others = {d: xy for d, xy in display_origins().items() if d != gone} if gone else {}
        self._id = 0
        self._display = None  # 放掉引用，虚拟屏就没了；进程崩溃时也一样
        with _SERIALS_LOCK:
            _SERIALS.discard(self._serial)
            self._serial = 0
        if gone:
            gc.collect()
            deadline = time.monotonic() + GONE_WAIT
            while time.monotonic() < deadline and gone in Quartz.CGGetActiveDisplayList(32, None, None)[1]:
                time.sleep(0.05)
            restore_arrangement(others)

    def bounds(self) -> Rect:
        """这块屏现在在全局坐标里的位置和大小（点）：别的屏开开关关时系统可能挪它，用之前重新问。"""
        b = Quartz.CGDisplayBounds(self._id)
        return (b.origin.x, b.origin.y, b.size.width, b.size.height)


GONE_WAIT = 2.0  # 关屏后等系统把它从显示器列表里拿掉，最多这么久，再把剩下的屏放回原位
FRESH_WAIT = 0.15  # 截图时等一帧新的画面最多这么久：画面没变时系统不发新帧，最新那帧就是现在的样子


def capture_on(display: MacVirtualDisplay, capture):
    """截虚拟屏上的窗口：直接从直播的画面流里裁（系统截屏工具截不到虚拟屏上的窗口，每次都失败、往终端打一行
    「could not create image from window」，还白等）。裁不到才退回系统截屏。"""
    def grab(geo):
        asked = time.monotonic()
        while display.frame_at() < asked and time.monotonic() - asked < FRESH_WAIT:  # 刚操作完：等一帧新的
            time.sleep(0.01)
        img = display.crop(geo.x, geo.y, geo.width, geo.height)
        return img if img is not None else capture(geo)
    return grab


class _Spot:
    """截图上认出来的一个能点的东西（程序读不到控件时，检测模型找的）：只有位置和看得到的字，点它就是点那个位置。"""
    __slots__ = ("label", "rect")

    def __init__(self, rect: Rect, label: str) -> None:
        self.rect, self.label = rect, label


def _apart(items: list[tuple[_Spot, str]]) -> list[tuple[_Spot, str]]:
    """同一处有几个没字的图标时名字一样（「图标（右上方）」），模型说不清是哪个：按顺序补上第几个。
    排得横就左右数（在右边从右数），排得竖就从上数。"""
    groups: dict[str, list[int]] = {}
    for i, (_spot, name) in enumerate(items):
        groups.setdefault(name, []).append(i)
    out = list(items)
    for name, idx in groups.items():
        if len(idx) < 2 or not name.startswith("图标（"):
            continue
        rects = [items[i][0].rect for i in idx]
        cx = [r[0] + r[2] / 2 for r in rects]
        cy = [r[1] + r[3] / 2 for r in rects]
        where = name[3:-1]
        if max(cx) - min(cx) >= max(cy) - min(cy):
            side = "右" if "右" in where else "左"
            order = sorted(range(len(idx)), key=lambda j: -cx[j] if side == "右" else cx[j])
        else:
            side, order = "上", sorted(range(len(idx)), key=lambda j: cy[j])
        for n, j in enumerate(order, start=1):
            out[idx[j]] = (items[idx[j]][0], f"图标（{where}，从{side}数第 {n} 个）")
    return out


SPOTS_MAX = 60  # 一个画面最多列这么多个认出来的东西
SPOT_MIN = 6.0  # 小于这么多点的框不要（检测模型偶尔给出的碎点）


def _attr(element, name):
    if isinstance(element, _Spot):  # 截图上认出来的东西没有辅助功能属性
        return None
    err, value = AX.AXUIElementCopyAttributeValue(element, name, None)
    return value if err == 0 else None


def _utf16_index(text: str, units: int) -> int | None:
    """系统给的位置按 UTF-16 数（表情符号占两格），换成字符串里的位置。"""
    count = 0
    for i, ch in enumerate(text):
        if count == units:
            return i
        count += 2 if ord(ch) > 0xFFFF else 1
    return len(text) if count == units else None


def _selection(element, text: str, empty: bool = False) -> tuple[int, int] | None:
    """输入框里选中的那段（开头, 长度）；没选中、读不到或对不上框里的字就是 None。

    empty=True 时没选中也返回光标位置 (位置, 0)。
    """
    value = _attr(element, "AXSelectedTextRange")
    if value is None:
        return None
    ok, picked = AX.AXValueGetValue(value, AX.kAXValueCFRangeType, None)
    if not ok:
        return None
    location, length = picked
    start, end = _utf16_index(text, location), _utf16_index(text, location + length)
    if start is None or end is None or (end == start and not empty):
        return None
    return start, end - start


class _Budget:
    """读一次控件树最多花多少：卡住的程序、特别大的界面不能让助手一直等。"""

    def __init__(self) -> None:
        self.nodes, self.deadline, self.cut = WALK_NODES, time.monotonic() + WALK_SECONDS, False

    def take(self) -> bool:
        self.nodes -= 1
        if self.nodes < 0 or time.monotonic() > self.deadline:
            self.cut = True
        return not self.cut


class _Look(list):
    """读到的一屏字。whole = False：读到一半被时间 / 数量上限截断了，后面的没读到。"""

    whole: bool = True


def differs(before: list, after: list) -> bool:
    """画面是不是真的变了。读全的两次直接比；有一次被截断，只比两次都读到的前面那段：
    后面没读到的不知道，长短不同也不算变（不然没按上的也会被当成按上了）。"""
    if getattr(before, "whole", True) and getattr(after, "whole", True):
        return before != after
    n = min(len(before), len(after))
    return before[:n] != after[:n]


def _secure(element) -> bool:
    """密码框（网页的 type=password、原生的安全输入框）：读回来的不是真的字。"""
    return "AXSecureTextField" in (_attr(element, "AXRole"), _attr(element, "AXSubrole"))


def _walk(element, want, depth=0, out=None, budget=None):
    out = [] if out is None else out
    budget = budget or _Budget()
    if depth > MAX_DEPTH or not budget.take():
        return out
    AX.AXUIElementSetMessagingTimeout(element, AX_TIMEOUT)
    if want(element):
        out.append(element)
    for child in _attr(element, "AXChildren") or []:
        _walk(child, want, depth + 1, out, budget)
    return out


def _overlap(a: Rect, b: Rect) -> Rect | None:
    x, y = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    return (x, y, right - x, bottom - y) if right > x and bottom > y else None


def _holds_children(element, rect: Rect) -> bool:
    """它的框装得下自己的内容吗（看第一个和最后一个）：网页里常有高度很小、内容溢出到外面的容器，
    只看它自己的框会把画面上的内容当成看不见的。装不下就不能按它的框跳过。"""
    kids = _attr(element, "AXChildren") or []
    for kid in (kids[0], kids[-1]) if kids else ():
        box = _rect(kid)
        if box is not None and box[2] > 0 and box[3] > 0 and not _within(box, rect):
            return False
    return True


def _read_tree(element, budget, out, urgent=False, depth=0, away=None, clip=None) -> None:
    """按屏幕顺序收集能给模型看的控件：（控件, 角色, 是不是在弹窗里）。
    away 给了（一个字典）就只收看得见的：整个在滚动区域可见部分外面的，连同里面的都跳过，
    并记下上面 / 下面有被跳过的（away["above"] / away["below"]），以及路过的滚动区域（away["areas"]：(区域, 框)）。"""
    if depth > MAX_DEPTH or not budget.take():
        return
    AX.AXUIElementSetMessagingTimeout(element, AX_TIMEOUT)
    role = _attr(element, "AXRole")
    if away is not None:
        rect = _rect(element) if clip is not None or role == "AXScrollArea" else None
        if clip is not None and rect is not None and rect[2] > 0 and rect[3] > 0 and _overlap(rect, clip) is None \
                and _holds_children(element, rect):
            if rect[1] + rect[3] <= clip[1]:
                away["above"] = True
            elif rect[1] >= clip[1] + clip[3]:
                away["below"] = True
            return
        if role == "AXScrollArea" and rect is not None:  # 里面的只有落在这块可见部分里的才看得见
            away.setdefault("areas", []).append((element, rect))
            clip = _overlap(rect, clip) if clip is not None else rect
            if clip is None:
                return
    urgent = urgent or role in _SHEETS or (role == "AXWindow" and _attr(element, "AXSubrole") in _DIALOGS)
    if role in _ROLES:
        out.append((element, role, urgent))
    if role == "AXMenuItem" and not _attr(element, "AXSelected"):  # 没展开的子菜单：屏幕上没有
        return
    if role == "AXColumn":  # 表格按行列过一遍了，按列再列一遍是重复的，表一大就把别的内容挤出去
        return
    for child in _attr(element, "AXChildren") or []:
        _read_tree(child, budget, out, urgent, depth + 1, away, clip)


def _within(inner: Rect, outer: Rect) -> bool:
    return (inner[0] >= outer[0] and inner[1] >= outer[1]
            and inner[0] + inner[2] <= outer[0] + outer[2] and inner[1] + inner[3] <= outer[1] + outer[3])


def _moved(element, was: Rect) -> None:
    """滚完等位置真的变了再往下读：刚滚完马上读，读到的还是滚之前的位置。"""
    deadline = time.monotonic() + REVEAL_WAIT
    while time.monotonic() < deadline and _rect(element) == was:
        time.sleep(0.03)


def _scrollers_of(element) -> list:
    """控件所在的滚动区域，从里到外（网页里的小滚动框外面还有整页）。"""
    out = []
    for _ in range(UP_TO_SCROLLER):
        element = _attr(element, "AXParent")
        if element is None:
            break
        if _attr(element, "AXRole") == "AXScrollArea":
            out.append(element)
    return out


def _area_name(area) -> str:
    """滚动区域叫什么：网页、表格、列表……读不出就叫「这块内容」。"""
    label = str(_attr(area, "AXDescription") or _attr(area, "AXTitle") or "").strip()
    kids = _attr(area, "AXChildren") or []
    kind = next((_AREA_NAMES[k] for k in (_attr(c, "AXRole") for c in kids) if k in _AREA_NAMES), "")
    return kind or label[:12] or "这块内容"


def _scroll_place(area) -> str | None:
    """这块滚到了哪（一句话）；读不出来 None。没有竖的滚动条、内容也没比这块高：一屏放得下。"""
    bar = _attr(area, "AXVerticalScrollBar")
    value = _attr(bar, "AXValue") if bar is not None else None
    if isinstance(value, int | float):
        words = scroll_words(max(0.0, min(1.0, float(value))))
    else:
        box, kids = _rect(area), _attr(area, "AXChildren") or []
        inner = [_rect(k) for k in kids]
        if box is None or not inner or any(r is None for r in inner):
            return None
        if any(r[3] > box[3] + 4 for r in inner):
            return None  # 内容比这块高、却读不到滚动条：说不准滚到了哪，不说
        words = scroll_words(None, fits=True)
    if _attr(area, "AXHorizontalScrollBar") is not None:
        words += "；还能左右滚"
    return "：" + words


def _scroller_of(element):
    """控件所在的滚动区域（最近的一层）；不在滚动区域里就是 None。"""
    return next(iter(_scrollers_of(element)), None)


GLIDE_FPS = 60  # 平滑滚动每秒几小步


def _ease(t: float) -> float:
    """缓入缓出（easeInOutCubic）：起步慢、中间快、快到了再慢下来，像人用触控板滚。"""
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


# 像人用触控板刷长帖子：远的一下一下划（每下大半屏，有惯性，停住扫一眼再划），近了最后一下慢慢挪到画面中间
FLICK_TICKS = 3  # 划一下滚轮响几格
FLICK, FLICK_SEC, FLICKS_MAX = 0.7, 0.45, 25  # 每下划多少屏、一下多久、最多划几下（再远每下就划得更远）
GLANCE_MIN, GLANCE_MAX = 0.08, 0.6  # 划完一下扫一眼多久：离得越远越短
SETTLE_MIN, SETTLE_MAX = 0.6, 1.0  # 最后一下慢慢挪过去的用时


def _ease_out(t: float) -> float:
    """惯性（easeOutCubic）：一划出去最快，慢慢停住。"""
    return 1 - (1 - t) ** 3


def flick_plan(start: float, end: float, view: float) -> list[tuple[float, float, float, str]]:
    """从 start 滚到 end（点）怎么划：每一下（到哪, 用几秒, 停下扫一眼几秒, 缓动 out / inout）。
    一屏以内一下慢慢挪过去；远的先一下一下划到剩一屏以内，再慢慢挪。"""
    d = end - start
    if not view or abs(d) <= view:
        return [(end, max(SETTLE_MIN, min(SETTLE_MAX, SETTLE_MIN + abs(d) / max(view, 1) * 0.4)), 0.0, "inout")]
    step = max(FLICK * view, (abs(d) - view) / FLICKS_MAX)
    n = int((abs(d) - view) // step) + 1
    glance = max(GLANCE_MIN, min(GLANCE_MAX, GLANCE_MAX * 4 * view / abs(d)))
    sign = 1 if d > 0 else -1
    plan = [(start + sign * step * i, FLICK_SEC, glance, "out") for i in range(1, n + 1)]
    return [*plan, (end, SETTLE_MIN, 0.0, "inout")]


def _set_bar(bar, value: float) -> bool:
    return AX.AXUIElementSetAttributeValue(bar, "AXValue", max(0.0, min(1.0, value))) == 0


def _glide_bar(bar, end: float, span: float, view: float = 0.0, on_flick: Callable[[], None] | None = None) -> bool:
    """把滚动条像人一样挪到 end（0–1）：按 flick_plan 一下一下划。span = 能滚的总长（点），view = 看得见的高度。
    设不了返回 False。"""
    now = _attr(bar, "AXValue")
    end = max(0.0, min(1.0, float(end)))
    if not isinstance(now, int | float) or span <= 0:
        return _set_bar(bar, end)
    at = float(now) * span
    for to, seconds, pause, ease in flick_plan(at, end * span, view):
        if on_flick is not None:  # 每划一下：直播、录像里响一声滚轮
            with suppress(Exception):
                on_flick()
        curve = _ease_out if ease == "out" else _ease
        n = max(2, round(seconds * GLIDE_FPS))
        for i in range(1, n + 1):
            if not _set_bar(bar, (at + (to - at) * curve(i / n)) / span):
                return False
            time.sleep(1 / GLIDE_FPS)
        at = to
        if pause:
            time.sleep(pause)
    return True


def _span_of(scroller) -> float:
    """滚动区域里内容能滚的总长（点）：里面最高的那块减去看得见的高度。读不到给 0。"""
    view = _rect(scroller)
    inner = [r for c in _attr(scroller, "AXChildren") or [] if (r := _rect(c)) is not None]
    if view is None or not inner:
        return 0.0
    return max(0.0, max(r[3] for r in inner) - view[3])


def _in_view(rect: Rect, element) -> bool:
    """在每一层滚动区域里都看得见。比画面还高的，只要露出一部分就算（整个放不下）。"""
    for scroller in _scrollers_of(element):
        view = _rect(scroller)
        if view is None:
            continue
        if rect[3] > view[3]:
            if rect[1] + rect[3] <= view[1] or rect[1] >= view[1] + view[3]:
                return False
        elif not _within(rect, view):
            return False
    return True


def _web_page(window):
    """窗口里正在显示的网页（地址是 http(s) 的那一块，浏览器自己的地址栏也是网页，不算）。"""
    stack, seen = [window], 0
    while stack and seen < CONTENT_NODES:
        element, seen = stack.pop(), seen + 1
        if _attr(element, "AXRole") == "AXWebArea":
            url = str(_attr(element, "AXURL") or "")
            if url.startswith(("http://", "https://")):
                return element
            continue
        stack.extend(reversed(_attr(element, "AXChildren") or []))
    return None


def _content_start(page):
    """网页正文从哪开始：先看网页标的「正文」（main 区域），没标就用级别最高的第一个标题。都没有就是 None。"""
    stack, seen, heading, level = [page], 0, None, 99
    while stack and seen < CONTENT_NODES:
        element, seen = stack.pop(), seen + 1
        role = _attr(element, "AXRole")
        if _attr(element, "AXSubrole") == "AXLandmarkMain":
            return element
        if role == "AXHeading":
            n = _attr(element, "AXValue")
            n = n if isinstance(n, int) and n > 0 else 6
            if n < level:
                heading, level = element, n
        stack.extend(reversed(_attr(element, "AXChildren") or []))
    return heading


def _four(code: str) -> int:
    return int.from_bytes(code.encode(), "big")


def open_url_in(pid: int, url: str) -> bool:
    """把网址交给指定进程（系统的「打开网址」事件 GURL，和点链接时系统发的一样），不经过「按程序名找」。
    发出去了返回 True。"""
    try:
        target = NSAppleEventDescriptor.descriptorWithProcessIdentifier_(pid)
        event = NSAppleEventDescriptor.appleEventWithEventClass_eventID_targetDescriptor_returnID_transactionID_(
            _four("GURL"), _four("GURL"), target, -1, 0)
        event.setParamDescriptor_forKeyword_(NSAppleEventDescriptor.descriptorWithString_(url), _four("----"))
        _reply, error = event.sendEventWithOptions_timeout_error_(GURL_NO_REPLY, GURL_TIMEOUT, None)
    except Exception:  # noqa: BLE001 —— 发不出去就退回 open 命令
        return False
    return error is None


def read_clipboard() -> str:
    """剪贴板里的字（没有字就空）。"""
    return str(NSPasteboard.generalPasteboard().stringForType_(NSPasteboardTypeString) or "")


def write_clipboard(text: str) -> None:
    board = NSPasteboard.generalPasteboard()
    board.clearContents()
    board.setString_forType_(text, NSPasteboardTypeString)


def _press(element) -> str:
    """AXPress，点到按钮里的字就往上找能按的。"pressed" 发出去了；"busy" 程序没答复，可能已经按了；"" 确实没按上。"""
    for _ in range(3):
        err = AX.AXUIElementPerformAction(element, "AXPress")
        if err == 0:
            return "pressed"
        if err == AX_BUSY:
            return "busy"
        element = _attr(element, "AXParent")
        if element is None:
            break
    return ""


def _toggle_mark(element, role) -> str:
    """勾选框、单选框现在的状态：字不变，只有状态变，不写出来就看不出按没按上。"""
    if role not in _TOGGLES:
        return ""
    value = _attr(element, "AXValue")
    return TOGGLE_ON if value == 1 else TOGGLE_OFF if value == 0 else ""


def _grab(capture, geo):
    """截窗口。系统截屏工具偶尔失败一下（返回错误、卡住）：等一会儿再截，三次都不行才报错。"""
    for attempt in range(3):
        try:
            return capture(geo)
        except (subprocess.SubprocessError, OSError):
            if attempt == 2:
                raise
            time.sleep(0.5)
    return None


def _inside(bounds, x: float, y: float) -> bool:
    return bounds["X"] <= x < bounds["X"] + bounds["Width"] and bounds["Y"] <= y < bounds["Y"] + bounds["Height"]


def _rect(element) -> Rect | None:
    if isinstance(element, _Spot):
        return element.rect
    pos, size = _attr(element, "AXPosition"), _attr(element, "AXSize")
    if pos is None or size is None:
        return None
    ok1, p = AX.AXValueGetValue(pos, AX.kAXValueCGPointType, None)
    ok2, s = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)
    return (p.x, p.y, s.width, s.height) if ok1 and ok2 else None


def _range_rect(element, start: int, length: int) -> Rect | None:
    """一段字（按 UTF-16 数的开头、长度）在屏幕上的范围：参数化属性 AXBoundsForRange，不支持就是 None。"""
    rng = AX.AXValueCreate(AX.kAXValueCFRangeType, (start, length))
    err, value = AX.AXUIElementCopyParameterizedAttributeValue(element, "AXBoundsForRange", rng, None)
    if err != 0 or value is None:
        return None
    ok, r = AX.AXValueGetValue(value, AX.kAXValueCGRectType, None)
    if not ok or r.size.width <= 0 or r.size.height <= 0:
        return None
    return (r.origin.x, r.origin.y, r.size.width, r.size.height)


LINE_CHARS = 600  # 一句话最多量这么多个字的位置（再长的只量前面这些）
MIN_CHAR_W = 3  # 量出来的几行加起来，平均每个字至少这么宽（点），不然当量错了
TEXT_CACHE = 30.0  # 画面标注找字时，整个窗口的字记多久（秒）


def _line_rects(element, start: int, length: int) -> list[Rect]:
    """一段字每一行的范围：一个字一个字量位置，同一行的合起来。
    一段跨行的字整段去问，系统给的是整块控件的框（实测网页里两行都占满全宽），所以要按字量。"""
    lines: list[list[float]] = []
    for i in range(min(length, LINE_CHARS)):
        r = _range_rect(element, start + i, 1)
        if r is None:
            continue
        x, y, w, h = r
        line = next((ln for ln in lines if abs(ln[1] - y) < max(ln[3], h) / 2), None)
        if line is None:
            lines.append([x, y, w, h])
        else:
            right = max(line[0] + line[2], x + w)
            line[0] = min(line[0], x)
            line[2] = right - line[0]
            line[3] = max(line[3], h)
    return [tuple(ln) for ln in sorted(lines, key=lambda ln: ln[1])]


def _flat(text: str) -> str:
    return " ".join(text.split())


QUOTE_HEAD = 16  # 关键句跨了好几个控件（网页里一段话被链接切开）：按开头这几个字找到第一块


QUOTE_PIECE = 10  # 整句对不上时，至少这么多个字连着对得上才算找到（取最长的那一段）
QUOTE_PART = 0.5  # 而且至少是整句的这么多


def _skeleton(text: str) -> tuple[str, list[int]]:
    """只留字和数字（全角半角、大小写一样；空白、标点都不算），和每个字在原文里的位置：
    模型抄的原句常把弯引号写成直的、「...」写成「…」、换了空格，这些不该让它对不上。"""
    out, where = [], []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKC", ch).casefold():
            if c.isalnum():
                out.append(c)
                where.append(i)
    return "".join(out), where


def quote_span(text: str, quote: str) -> tuple[int, int] | None:
    """关键句在控件文字里的位置（UTF-16 开头, 长度）：先原样找，再只比字和数字找（空白、标点、全角半角的差别不算）；
    整句还是对不上（模型改了几个字、句子被截断）就取连着对得上的最长一段（够长才算）。找不到是 None。"""
    units = lambda x: len(x.encode("utf-16-le")) // 2  # noqa: E731
    at = text.find(quote)
    if at >= 0:
        return units(text[:at]), units(quote)
    bones, where = _skeleton(text)
    want, _ = _skeleton(quote)
    if not want or not bones:
        return None
    lo, n = bones.find(want), len(want)
    if lo < 0:
        from difflib import SequenceMatcher
        m = SequenceMatcher(None, bones, want, autojunk=False).find_longest_match(0, len(bones), 0, len(want))
        if m.size < max(QUOTE_PIECE, len(want) * QUOTE_PART):
            return None
        lo, n = m.a, m.size
    start, end = where[lo], where[lo + n - 1] + 1
    return units(text[:start]), units(text[start:end])


# 程序由用户这句话决定，电脑上有的都能开（_bundle_of 按显示名找）。这里只放平时的叫法；碰了会出大事的程序不开
APP_NAMES = {"记事本": "TextEdit", "字典": "Dictionary", "词典": "Dictionary", "电报": "Telegram", "tg": "Telegram",
             "谷歌浏览器": "Google Chrome", "chrome": "Google Chrome", "浏览器": "Google Chrome"}
NEVER_OPEN = {"com.apple.Terminal", "com.googlecode.iterm2", "com.apple.systempreferences", "com.apple.keychainaccess",
              "com.apple.finder", "com.apple.ScriptEditor2"}
_ROLES = {"AXButton": "", "AXLink": "", "AXCheckBox": "", "AXRadioButton": "", "AXPopUpButton": "", "AXMenuButton": "",
          "AXMenuItem": "",
          "AXStaticText": "", "AXTextField": "输入框", "AXTextArea": "输入框", "AXSearchField": "输入框", "AXComboBox": "输入框"}
_INPUTS = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
SAFARI = "com.apple.Safari"
ADDRESS_LABEL = "地址和搜索"  # 自己的浏览器地址栏的 aria-label（browser/chrome.html）


def host_of(url: str) -> str:
    """网址的主机名（小写，去掉 www.）：比的是同一个网站，不管路径和参数。"""
    host = (urllib.parse.urlsplit(url.strip()).hostname or "") if url.strip() else ""
    return host.removeprefix("www.")
OWN_BROWSER, OWN_BROWSER_NAME = "com.cyberworker.browser", "赛博打工人浏览器"
_browser_app: Path | None = None  # 助手自己的浏览器（studio/cover 编的 .app）；没编好就退回 Safari


def use_browser(app: Path | None) -> None:
    """打开网址用助手自己的浏览器（不碰用户的浏览器，每次全新）。工作室编好以后告诉这里。"""
    global _browser_app
    _browser_app = app


def browser() -> tuple[str, Path | None]:
    """打开网址用哪个浏览器：(bundle id, 自己的浏览器的 .app；用 Safari 时是 None)。
    Safari 是退路：它的网页内容读得到控件（Chrome 不改启动设定读不到）。"""
    if _browser_app is not None and (_browser_app / "Contents/MacOS").is_dir():
        return OWN_BROWSER, _browser_app
    return SAFARI, None
STOP_LABELS = {"停止", "Stop", "停止载入此页面", "Stop loading this page"}  # 浏览器在加载时刷新按钮变成的样子
STOP_NODES = 400  # 找工具栏的「停止」最多看这么多个控件（只看网页以外的部分，很小）
GOTO_WAIT = 6.0  # 打开网址后最多等这么久看网页开始变
LOAD_WAIT = 10.0  # 打开网址后最多等这么久网页加载完（加载完才找得到正文）
DROPDOWN_WAIT = 1.5  # 点开下拉框后最多等这么久选项出来
_TAB_CLOSE = re.compile(r"\s*(?:关闭标签页|关闭此标签页|关闭|Close Tab|Close)\s*$", re.I)  # 并进标签页名字里的关闭按钮
HOLD_KEY_MAX = 10.0  # 按住一个键最多多久
TAB_TITLE_CHARS = 30  # 「当前画面」里每个标签页的名字最多带几个字
FIND_NODES = 20000  # find 读整个窗口最多看多少个控件（实测 1180 集的网页 3656 个，0.13 秒）
FIND_NEST = 3  # 嵌在已找到的控件里几层以内、字又一样的，算同一处
# find 的 role：照 ARIA / Playwright getByRole 的叫法
FIND_ROLES = {"link": {"AXLink"}, "button": {"AXButton", "AXPopUpButton", "AXMenuButton"}, "textbox": _INPUTS,
              "checkbox": {"AXCheckBox"}, "radio": {"AXRadioButton"}, "menuitem": {"AXMenuItem"}, "text": {"AXStaticText"}}
GURL_NO_REPLY, GURL_TIMEOUT = 0x1 | 0x8, 5.0  # 打开网址事件：不等回复（kAENoReply）、不弹窗（kAENeverInteract）
CONTENT_FOLD = 1 / 3  # 正文开头在画面上方这一段以内：打开时就看得到，不滚
CONTENT_MARGIN = 16.0  # 滚到正文时，正文开头离画面顶上留这么多
CONTENT_NODES = 3000  # 找正文最多看多少个控件
REVEAL_WAIT = 0.6  # 滚到看得见以后最多等这么久画面停下
UP_TO_SCROLLER = 40  # 从控件往外找它所在的滚动区域最多找几层
SCROLL_AREAS = 3  # 画面描述里最多说几块滚动区域滚到了哪
CONTENT_POINTS = 200  # 找内容在哪时最多看这么多个控件
SCROLL_SHARE = 0.1  # 占窗口面积这么多以上的滚动区域才说（小下拉框、输入框里的不说）
_AREA_NAMES = {"AXWebArea": "网页", "AXTable": "表格", "AXOutline": "列表", "AXList": "列表", "AXTextArea": "文字"}
URL_SAFE = ":/?&=%#+@,;~-._!$'()*"  # 网址里本来就能有的符号，不转码
_TOGGLES = {"AXCheckBox", "AXRadioButton"}
_SHEETS = {"AXSheet", "AXPopover", "AXMenu"}
_DIALOGS = {"AXDialog", "AXSystemDialog", "AXFloatingWindow"}
# macOS 虚拟键码，顺序就是键码。10 是部分键盘才有的 § 键：漏了它，b 以后的字母和数字全错一位（按 R 发出去的是 E）
_LETTERS = {k: v for k, v in zip("asdfhgzxcv§bqweryt123465=97-80]ou[ip", range(36), strict=True) if k != "§"}
_KEYS = {**{k: v for k, v in _LETTERS.items() if k not in "]["}, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
         "minus": 27, "plus": 24, "equal": 24, ",": 43, ".": 47, "/": 44, ";": 41, "'": 39, "\\": 42, "`": 50, "[": 33, "]": 30,
         "enter": 36, "return": 36, "回车": 36, "tab": 48, "space": 49, "空格": 49, "backspace": 51, "delete": 51, "退格": 51,
         "forwarddelete": 117, "escape": 53, "esc": 53, "left": 123, "right": 124, "down": 125, "up": 126,
         "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
         **{f"f{i}": c for i, c in enumerate((122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111), start=1)}}
_MODS = {"cmd": Quartz.kCGEventFlagMaskCommand, "command": Quartz.kCGEventFlagMaskCommand,
         "ctrl": Quartz.kCGEventFlagMaskControl,
         "control": Quartz.kCGEventFlagMaskControl, "alt": Quartz.kCGEventFlagMaskAlternate,
         "option": Quartz.kCGEventFlagMaskAlternate, "shift": Quartz.kCGEventFlagMaskShift}
_BUTTONS = {"left": (Quartz.kCGMouseButtonLeft, Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp,
                     Quartz.kCGEventLeftMouseDragged),
            "right": (Quartz.kCGMouseButtonRight, Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp,
                      Quartz.kCGEventRightMouseDragged),
            "middle": (Quartz.kCGMouseButtonCenter, Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp,
                       Quartz.kCGEventOtherMouseDragged)}
MAX_ELEMENTS = 80  # 只给模型看这么多，够用又省
LABEL_CHARS = 60  # 按钮每项给模型多少字
TEXT_CHARS = 400  # 一段文字给多少：评论、棋盘这类一大段，截在 60 字就看不到后半截（贪吃蛇的果子在后几行）
INPUT_CHARS = 1500  # 输入框、大块文字
PAGE_KEYS = {"down": "PageDown", "up": "PageUp"}
EDGE_KEYS = {"down": "End", "up": "Home"}  # 滚动条设不了时，一下到底 / 到顶的键
EDGE_ROUNDS = 5  # 滚到底以后又加载出新内容：最多再到底这么多次
EDGE_SETTLE = 0.8  # 滚到底以后等这么久看有没有加载出新内容
FOCUS_UP = 8  # 给要滚的那一块焦点时，最多往外找几层
AX_POLL, AX_POLLS = 0.05, 8  # 按完看程序有没有反应：一变就走，一直没变才等满（慢的程序也不会被当成没反应）
MOVE_TRIES = 3  # 搬窗口试几次
ACTIVE_TRIES = 8  # 到前台后最多试几次（每次 0.1 秒）
MOVE_SLOP = 4.0  # 位置差多少点以内算到了
WALK_NODES = 4000  # 读一次控件树最多看多少个
WALK_SECONDS = 3.0  # 读一次控件树最多花多久
MAX_DEPTH = 25
AX_TIMEOUT = 1.0  # 问程序一件事最多等多久（系统默认 6 秒）
AX_BUSY = -25204  # kAXErrorCannotComplete：程序没答复。按钮可能已经按了（比如它弹出了一个要等的对话框），不算没按上
READ_BACK_WAIT = 0.5  # 写完字最多等多久再对一遍


_DOWNLOAD_WORD = re.compile(r"^\s*(?:下载|download|保存|save)", re.I)  # 以它开头：「下载 1」「Download PDF」，不是「某某下载器」
_MEDIA_QUERY = re.compile(r"mime_type=(?:video|audio)|[?&](?:response-content-disposition|attachment)=", re.I)


def downloadable(url: str, label: str = "") -> bool:
    """链接下下来是文件：网址是文件（有文件后缀、视频播放列表、写明是视频 / 附件），或者链接上的字以「下载」开头。
    普通网页（没有后缀、.html、.php …）不算。"""
    from cyber_worker.flow.media.browser_downloads import KINDS
    path = urllib.parse.urlparse(url).path.lower()
    ext = "." + path.rsplit(".", 1)[-1] if "." in path.rsplit("/", 1)[-1] else ""
    if (ext and any(ext in exts for exts in KINDS.values())) or path.endswith(".m3u8") or _MEDIA_QUERY.search(url):
        return True
    return bool(_DOWNLOAD_WORD.search(label)) and ext not in (".html", ".htm", ".php", ".asp", ".aspx", ".jsp")


def _tell_browser(url: str) -> None:
    """给助手自己的浏览器发一条指令（cwbrowser://…，由 application(_:open:) 收）。"""
    _, app = browser()
    if app is not None:
        subprocess.run(["open", "-g", "-a", str(app), url], capture_output=True)


def _launch(bundle: str, new: bool = False) -> None:
    """在后台启动一个程序（不抢焦点）。助手自己的浏览器不在「应用程序」里，按路径开。
    new：另开一份（-n），不交给已经在跑的那一份。"""
    own, app = browser()
    subprocess.run(["open", "-g", *(["-n"] if new else []),
                    *(["-a", str(app)] if bundle == own and app is not None else ["-b", bundle])], capture_output=True)


def _bundle_of(name: str) -> str:
    """程序的名字（中文显示名也行）→ bundle id，找不到返回空字符串。"""
    clean = name.replace('"', "").replace("'", "")
    for shown in (clean, f"{clean}.app"):
        query = f"kMDItemContentType == 'com.apple.application-bundle' && kMDItemDisplayName == '{shown}'c"
        found = subprocess.run(["mdfind", query], capture_output=True, text=True, timeout=10).stdout.split("\n")[0].strip()
        if found:
            got = subprocess.run(["mdls", "-raw", "-name", "kMDItemCFBundleIdentifier", found],
                                 capture_output=True, text=True, timeout=10).stdout.strip()
            if got and got != "(null)":
                return got
    got = subprocess.run(["osascript", "-e", f'id of application "{clean}"'], capture_output=True, text=True, timeout=10)
    if got.returncode == 0:
        return got.stdout.strip()
    return _bundle_by_chinese_name(clean)


_APP_DIRS = ("/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities")


def _chinese_names(app: Path) -> set[str]:
    """程序自带的中文名。英文系统语言下，Spotlight 和 AppleScript 都只认英文名（「字体册」要叫 Font Book）。"""
    table = app / "Contents/Resources/InfoPlist.loctable"
    if not table.is_file():
        return set()
    try:
        names = plistlib.loads(table.read_bytes())
    except (OSError, ValueError, plistlib.InvalidFileException):
        return set()
    found = set()
    for locale in ("zh_CN", "zh-Hans", "zh_Hans"):
        entry = names.get(locale) if isinstance(names, dict) else None
        if isinstance(entry, dict):
            found |= {v for k, v in entry.items() if k in ("CFBundleDisplayName", "CFBundleName") and isinstance(v, str)}
    return found


def _bundle_by_chinese_name(name: str, dirs=_APP_DIRS) -> str:
    for folder in dirs:
        for app in sorted(Path(folder).glob("*.app")):
            if name in _chinese_names(app):
                try:
                    return plistlib.loads((app / "Contents/Info.plist").read_bytes()).get("CFBundleIdentifier", "")
                except (OSError, ValueError, plistlib.InvalidFileException):
                    continue
    return ""


def _screen_locked() -> bool:
    return bool((Quartz.CGSessionCopyCurrentDictionary() or {}).get("CGSSessionScreenIsLocked"))


def _front_bundle() -> str:
    """现在最前面的程序。问系统的 lsappinfo：不用额外权限，也不会卡住。"""
    try:
        asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, timeout=3).stdout.strip()
        got = subprocess.run(["lsappinfo", "info", "-only", "bundleid", asn], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    found = re.search(r'"([^"]+)"', got)
    return found.group(1) if found else ""


def key_event(combo: str) -> tuple[int, int] | None:
    """「cmd+shift+a」→（键码, 修饰键）。不认识的键返回 None。"""
    parts = [p.strip().casefold() for p in combo.replace("＋", "+").split("+") if p.strip()]
    if not parts:
        return None
    flags = 0
    for mod in parts[:-1]:
        flag = _MODS.get(mod)
        if flag is None:
            return None
        flags |= flag
    code = _KEYS.get(parts[-1])
    return None if code is None else (code, flags)


def _text_of(element, limit: int = 60) -> str:
    for name in ("AXValue", "AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp"):
        value = _attr(element, name)
        if isinstance(value, str) and value.strip():
            text = " ".join(value.split())
            return text if len(text) <= limit else text[:limit] + "…（没显示完）"
    return ""


GROUP_MAX = 8  # 一组最多几项：再多就是整个列表，不算一条
GROUP_UP = 6  # 往外找几层


def _group(seen: dict) -> dict[str, int]:
    """每一项往外找：第一个把两项以上（又不太多）包在一起的那层，就是它所在的那一条。"""
    chains = {}
    for ref, element in seen.items():
        chain, at = [], element
        for _ in range(GROUP_UP):
            at = _attr(at, "AXParent")
            if at is None or _attr(at, "AXRole") in ("AXWindow", "AXWebArea", "AXApplication"):
                break
            chain.append(at)
        chains[ref] = chain
    count: dict = {}
    for chain in chains.values():
        for at in chain:
            count[at] = count.get(at, 0) + 1
    ids: dict = {}
    out = {}
    for ref, chain in chains.items():
        fits = [at for at in chain if 2 <= count[at] <= GROUP_MAX]
        row = next((at for at in fits if _attr(at, "AXRole") == "AXRow"), None)  # 表格：一整行是一条，不按格子分
        box = row or (fits[0] if fits else None)
        if box is not None:
            out[ref] = ids.setdefault(box, len(ids) + 1)
    if len(out) * 2 >= len(seen):
        return out
    return _group_by_layout(seen)  # 网页常把一条帖子的外框省掉：按排版分，挨得紧的是一条


def _group_by_layout(seen: dict) -> dict[str, int]:
    """按屏幕顺序：和上一项同一行、或者上下几乎贴着（空隙不到半行），就是同一条；空出一截就是下一条。"""
    rects = {ref: _rect(e) for ref, e in seen.items()}
    heights = sorted(r[3] for r in rects.values() if r and r[3] > 0)
    if not heights:
        return {}
    line = heights[len(heights) // 2]
    out, gid, last = {}, 0, None
    for ref in seen:
        r = rects[ref]
        if r is None:
            continue
        overlap = 0 if last is None else min(r[1] + r[3], last[1] + last[3]) - max(r[1], last[1])
        same_line = last is not None and overlap >= 0.5 * min(r[3], last[3])
        if last is None or (not same_line and r[1] >= last[1] + last[3] + line * 0.5):
            gid += 1
        out[ref] = gid
        last = r if last is None or r[1] + r[3] >= last[1] + last[3] else last
    return out if gid > 1 else {}


# 助手自己开过、还没关的程序记在一个小文件里（ledger）：工作室没正常退出（关了终端、崩了）时，
# 虚拟显示器已经没了，程序却还开着，下次助手会当成你在用的不敢碰。工作室启动时按这本账补关。
# 只记自己开的（pid + bundle 都对上才关），你自己开的程序从不在账上。
LEDGER: Path | None = None


def keep_ledger(path: Path) -> None:
    global LEDGER
    LEDGER = path


_LEDGER_LOCK = threading.Lock()  # 几个帮手的程序同时开、同时关：账本一次只改一处


def _ledger() -> list[dict]:
    try:
        got = json.loads(LEDGER.read_text()) if LEDGER else []
    except (OSError, ValueError):
        return []
    return got if isinstance(got, list) else []


def _ledger_save(items: list[dict]) -> None:
    if LEDGER is None:
        return
    try:
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        LEDGER.write_text(json.dumps(items))
    except OSError:
        pass


def _ended(app) -> bool:
    """程序退出了没有。isTerminated 只在主线程的消息循环里更新（工作室的主线程是网页服务，没有这个循环），
    程序退了它还一直说没退：直接问系统这个进程还在不在。"""
    if app.isTerminated():
        return True
    try:
        os.kill(int(app.processIdentifier()), 0)
    except ProcessLookupError:
        return True
    except (PermissionError, OSError):
        return False
    return False


def _hidden(app, on: bool) -> None:
    """藏起 / 露出一个程序，不换前台。不在程序坞里的程序（助手自己的浏览器）不理 hide / unhide（实测返回 False，
    窗口还在屏上，挡住了后开的贪吃蛇），就走辅助功能的 AXHidden（和按 ⌘H 一样，实测藏得住、前台不变）。"""
    if not (app.hide() if on else app.unhide()):
        AX.AXUIElementSetAttributeValue(AX.AXUIElementCreateApplication(int(app.processIdentifier())), "AXHidden", on)


def _quit(apps) -> None:
    """请它退出；QUIT_WAIT 秒还没退就强制退（程序不理「退出」时窗口会一直留在你屏幕上）。"""
    apps = [a for a in apps if not _ended(a)]
    for a in apps:
        a.terminate()
    gone = time.monotonic() + QUIT_WAIT
    while any(not _ended(a) for a in apps) and time.monotonic() < gone:
        time.sleep(0.1)
    for a in apps:
        if not _ended(a):
            a.forceTerminate()


def sweep_leftovers() -> list[str]:
    """工作室启动时：上次助手开了没关掉的程序，现在关掉。返回关了哪些（程序名）。"""
    closed = []
    for item in _ledger():
        for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(item.get("bundle", "")):
            if int(a.processIdentifier()) == item.get("pid"):
                _quit([a])
                closed.append(str(a.localizedName() or item["bundle"]))
    _ledger_save([])
    return closed


WATCHED = ("AXLoadComplete", "AXLayoutChanged", "AXValueChanged", "AXUIElementDestroyed", "AXCreated",
           "AXWindowCreated", "AXFocusedUIElementChanged", "AXTitleChanged", "AXSelectedChildrenChanged",
           "AXElementBusyChanged", "AXSelectedTextChanged", "AXRowCountChanged", "AXMenuOpened", "AXSheetCreated")
CHANGE_REGIONS = 2  # 结果摘要里最多说几块像素变化（最大的几块）
WHOLE_SHARE = 0.5  # 变的那块占窗口这么大以上：说「整个画面换了」，不再逐块说
READ_SHARE = 0.15  # 变的那块占窗口这么大以内才认字比前后（提示、按钮、数字）；大块只比图
CHANGE_MIN = 24.0  # 小于这么多点见方的变化不单独说（光标、小图标闪一下）
_AX_LOOP: dict = {}  # 收辅助功能通知的消息循环（一个后台线程，所有程序共用）
_AX_LOOP_LOCK = threading.Lock()


def _ax_loop():
    """收通知的消息循环：工作室的主线程是网页服务，没有消息循环，单开一个线程跑 CFRunLoop。"""
    with _AX_LOOP_LOCK:
        if "loop" in _AX_LOOP:
            return _AX_LOOP["loop"]
        from CoreFoundation import (
            CFAbsoluteTimeGetCurrent,
            CFRunLoopAddTimer,
            CFRunLoopGetCurrent,
            CFRunLoopRun,
            CFRunLoopTimerCreate,
            kCFRunLoopDefaultMode,
        )
        ready = threading.Event()

        def run() -> None:
            _AX_LOOP["loop"] = CFRunLoopGetCurrent()
            # 没有任何来源时 CFRunLoopRun 立刻返回：挂一个永远不到点的定时器让它一直跑
            _AX_LOOP["keep"] = CFRunLoopTimerCreate(None, CFAbsoluteTimeGetCurrent() + 1e9, 1e9, 0, 0,
                                                    lambda *_a: None, None)
            CFRunLoopAddTimer(_AX_LOOP["loop"], _AX_LOOP["keep"], kCFRunLoopDefaultMode)
            ready.set()
            while True:
                CFRunLoopRun()

        threading.Thread(target=run, daemon=True, name="ax-observer").start()
        ready.wait(2)
        return _AX_LOOP.get("loop")


_AX_KIND = {"AXWindowCreated": "window", "AXSheetCreated": "window", "AXMenuOpened": "menu", "AXLoadComplete": "load",
            "AXFocusedUIElementChanged": "focus", "AXValueChanged": "value", "AXTitleChanged": "title",
            "AXLayoutChanged": "layout", "AXCreated": "created", "AXUIElementDestroyed": "destroyed",
            "AXElementBusyChanged": "busy", "AXSelectedChildrenChanged": "selection",
            "AXSelectedTextChanged": "selection", "AXRowCountChanged": "rows"}


class AXWatch:
    """一个程序的变化通知（AXObserver，语义那一路）：程序自己说哪里变了、变成什么，报进变化流。"""

    def __init__(self, pid: int, feed: ChangeFeed) -> None:
        from CoreFoundation import CFRunLoopAddSource, CFRunLoopWakeUp, kCFRunLoopDefaultMode
        self.pid = pid
        loop = _ax_loop()
        if loop is None:
            raise LiveError("收不到程序的变化通知")

        @objc.callbackFor(AX.AXObserverCreate)
        def heard(_observer, element, name, _refcon) -> None:
            name = str(name)
            # 位置不在这里问（回调里少做事）：语义的变化都算这个程序的，摘要时再去问那个控件是什么
            feed.post(Change(time.monotonic(), None, "ax", _AX_KIND.get(name, "other"), name, element))

        self._heard = heard  # 留着引用：回调被回收了程序会崩
        err, self._observer = AX.AXObserverCreate(pid, heard, None)
        if err or self._observer is None:
            raise LiveError("收不到程序的变化通知")
        self._app = AX.AXUIElementCreateApplication(pid)
        self.names = [n for n in WATCHED if AX.AXObserverAddNotification(self._observer, self._app, n, None) == 0]
        if not self.names:
            raise LiveError("这个程序不发变化通知")
        self._source = AX.AXObserverGetRunLoopSource(self._observer)
        CFRunLoopAddSource(loop, self._source, kCFRunLoopDefaultMode)
        CFRunLoopWakeUp(loop)

    def close(self) -> None:
        from CoreFoundation import CFRunLoopRemoveSource, kCFRunLoopDefaultMode
        with suppress(Exception):
            for n in self.names:
                AX.AXObserverRemoveNotification(self._observer, self._app, n)
            if _AX_LOOP.get("loop") is not None:
                CFRunLoopRemoveSource(_AX_LOOP["loop"], self._source, kCFRunLoopDefaultMode)


def _element_at(pid: int, x: float, y: float):
    """屏幕上这一点是这个程序的哪个控件（hit testing）。"""
    with suppress(Exception):
        err, el = AX.AXUIElementCopyElementAtPosition(AX.AXUIElementCreateApplication(pid), x, y, None)
        if err == 0:
            return el
    return None


def _merge_boxes(boxes: list[Rect]) -> list[Rect]:
    """一阵变化里报了很多次的块（逐帧报的）合成几块，大的在前。"""
    out: list[list[float]] = []
    for x, y, w, h in boxes:
        for m in out:
            if x < m[0] + m[2] and m[0] < x + w and y < m[1] + m[3] and m[1] < y + h:
                x1, y1 = max(m[0] + m[2], x + w), max(m[1] + m[3], y + h)
                m[0], m[1] = min(m[0], x), min(m[1], y)
                m[2], m[3] = x1 - m[0], y1 - m[1]
                break
        else:
            out.append([x, y, w, h])
    return sorted((tuple(m) for m in out), key=lambda b: -b[2] * b[3])


def change_note(events: list[Change]) -> str:
    """程序自己报的变化，说成一句（弹出了什么窗口、网页加载完了、焦点到了哪个输入框）。只说看得出的，不猜。"""
    kinds = {c.kind for c in events}
    parts = []
    popped = next((c for c in events if c.kind == "window"), None)
    if popped is not None:
        title = str(_attr(popped.ref, "AXTitle") or "").strip()
        parts.append(f"弹出了{'「' + title[:20] + '」' if title else '一个新'}窗口")
    if "menu" in kinds:
        parts.append("打开了一个菜单")
    if "load" in kinds:
        parts.append("网页加载完了")
    focus = next((c.ref for c in reversed(events) if c.kind == "focus"), None)
    if focus is not None:
        label = str(_attr(focus, "AXTitle") or _attr(focus, "AXDescription") or _attr(focus, "AXPlaceholderValue") or "").strip()
        role = str(_attr(focus, "AXRole") or "")
        if label and role in ("AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"):
            parts.append(f"焦点到了「{label[:20]}」输入框")
    return "；".join(dict.fromkeys(parts))


class MacApp:
    """模型操作的程序（辅助功能）：读控件、按控件、给输入框写字，不动鼠标键盘，也不改程序的设定。"""

    def __init__(self, capture) -> None:
        self._capture = capture  # ScreenIO.capture：截窗口自己的画面
        self._watches: dict[int, AXWatch | None] = {}  # 程序（进程号）→ 它的变化通知；None = 挂不上
        self._feed = ChangeFeed()  # 变化流：程序的通知、虚拟屏画面的像素变化（attach_changes 接上以后）都在这里
        self._pixels: Callable[[float, float, float, float, bytes | None], np.ndarray | None] | None = None
        self._frame: Callable[[], bytes | None] | None = None
        self._detect = None  # 在截图上找能点的东西（读不到控件的程序用）：ControlDetector
        self._ocr: Callable | None = None  # 认字：说「哪块变成了什么」时用
        self._before: bytes | None = None  # 这一下操作开始时的画面（比前后用）
        self._mark = self._cursor = 0  # 这一下操作开始时 / 已经看过到第几个变化
        self._opened: list[dict] = []  # 这次任务自己开的程序，收尾时只关这些
        self._launched: set[str] = set()  # 这次任务自己启动过的程序（包括窗口没出来的）
        self._started: dict[str, set[int]] = {}  # 自己启动的程序 → 见过的进程号：没接上窗口的按进程号关，不碰你开的
        self._now: dict = {}
        self._lent: tuple[float, float] | None = None  # 交给用户操作时窗口原来在虚拟屏的哪儿（交还时放回去）
        self._pid = 0
        self._win = None
        self._seen: dict[str, object] = {}
        self._input = None
        self._screen_at: tuple[float, float] | None = None  # 窗口该在虚拟屏的哪儿
        self._fresh = False  # 刚点进输入框，还没写字
        self._text_doc = False
        self._refs: dict[object, str] = {}  # 控件 → 编号：同一个控件一直是同一个编号，编号也不会给别的控件
        self._unsure = None  # 上一下发出去了但画面没变；模型看过画面还要再来，才换到前台做
        self._held = None  # 按下还没松开的手势（长按、拖动）
        self._hidden = 0
        self._groups: dict[str, int] = {}
        self._complete = True
        self._wanted = ""  # find 要找的字：找到的排在最前面
        self._hits: list = []  # find 找到的控件（画面外的也算）
        self._found: list[tuple[str, str]] = []  # find 找到的（编号, 字）：去掉重复，按页面顺序
        self._away: dict = {}  # 上次读画面时，画面上面 / 下面有没有看不见的内容

    def open(self, target: str) -> None:
        if "://" in target or target.startswith("www."):
            self._goto(target if "://" in target else f"https://{target}")
            return
        if not AX.AXIsProcessTrusted():
            raise LiveError("没有辅助功能权限", "到 系统设置 › 隐私与安全性 › 辅助功能 里打开终端的权限，然后重启工作室。")
        raw = target.strip().removesuffix(".app")
        own, own_app = browser()
        bundle = own if own_app is not None and raw == OWN_BROWSER_NAME else _bundle_of(APP_NAMES.get(raw.casefold(), raw))
        if not bundle:
            raise LiveError(f"{NOT_FOUND}「{target}」这个程序。换它的英文名或别的叫法再试一次，还没有再告诉用户")
        if bundle in NEVER_OPEN:
            raise LiveError(f"「{target}」不能交给助手操作，碰错了后果太大")
        for mine in list(self._opened):  # 这次任务自己开过的，切回去就行
            if mine["bundle"] != bundle:
                continue
            if _ended(mine["app"]):  # 中途被关掉了（你关了窗口，或者它自己退了）：当没开过，重新打开
                self._opened.remove(mine)
                self._launched.discard(bundle)
                continue
            self._use(mine)
            return
        mine_already = bundle in self._launched  # 这次自己开的，只是窗口还没出来：接着等，不当成用户的
        # 助手自己的浏览器从来不是用户在用的：每个帮手另开一份，只认这一份（别的帮手的、上一件留下的都不碰）
        separate = bundle == OWN_BROWSER
        if not mine_already and not separate and NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle):
            raise LiveError(f"{target}已经开着了，可能是用户自己在用的，我不碰它")
        others = {int(a.processIdentifier()) for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
                  } if separate else set()

        def running() -> list:
            return [a for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
                    if int(a.processIdentifier()) not in others]

        self._launched.add(bundle)
        _launch(bundle, new=separate)
        started = time.monotonic()
        deadline = started + OPEN_WAIT
        relaunched = False
        while time.monotonic() < deadline:
            apps = running()
            if not relaunched and time.monotonic() - started > RELAUNCH_AFTER:
                # 后台启动偶尔起来一个没窗口的（系统日志：没有可恢复的窗口），之后再说「打开」、reopen 都不理；
                # 是这次自己开的，关掉在后台再开一次就有了（实测 0.05 秒出窗口，不抢焦点）
                relaunched = True
                if apps and not self._has_window(int(apps[0].processIdentifier()), bundle):
                    for a in apps:
                        a.terminate()
                    gone = time.monotonic() + QUIT_WAIT
                    while running() and time.monotonic() < gone:
                        time.sleep(0.1)
                    for a in running():  # 退得慢：强制退，
                        a.forceTerminate()  # 不然「打开」会交给正在退的那个，被吞掉（实测）
                    time.sleep(0.3)
                _launch(bundle, new=separate)
                deadline = max(deadline, time.monotonic() + RELAUNCH_AFTER * 2)  # 重开的这一次也给够时间
                continue
            if apps:
                self._note_started(bundle, apps)
                self._pid, self._text_doc = int(apps[0].processIdentifier()), bundle == "com.apple.TextEdit"
                if self._text_doc and not self._document():  # 第一次打开可能只弹「打开文件」，要一个空白文档
                    subprocess.run(["osascript", "-e", 'tell application id "com.apple.TextEdit" to make new document'],
                                   capture_output=True, timeout=5)
                self._win = self._document()
                if self._win is not None:
                    self._use({"bundle": bundle, "app": apps[0], "pid": self._pid, "win": self._win,
                               "text_doc": self._text_doc, "home": None, "size": None})
                    self._opened.append(self._now)
                    self._started.pop(bundle, None)
                    return
            time.sleep(0.1)
        raise LiveError(f"{target}打开了，但窗口一直没出来。再用 open 打开一次试试")

    def _note_started(self, bundle: str, apps) -> None:
        """记下这次启动起来的进程（也写进账本：工作室中途退出，下次启动照样关掉）。"""
        pids = self._started.setdefault(bundle, set())
        new = {int(a.processIdentifier()) for a in apps} - pids
        if new:
            pids |= new
            with _LEDGER_LOCK:
                _ledger_save([*_ledger(), *({"bundle": bundle, "pid": pid} for pid in sorted(new))])

    def drop_strays(self) -> None:
        """这次启动了却一直没接上窗口的程序：一件事做完就关掉（虚拟屏留着也一样，它们没用了）。"""
        strays = {b: pids for b, pids in self._started.items() if b not in {m["bundle"] for m in self._opened}}
        for bundle, pids in strays.items():
            _quit([a for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
                   if int(a.processIdentifier()) in pids])
            self._started.pop(bundle, None)
            self._launched.discard(bundle)
        gone = {pid for pids in strays.values() for pid in pids}
        if gone:
            with _LEDGER_LOCK:
                _ledger_save([x for x in _ledger() if x.get("pid") not in gone])

    def _goto(self, url: str) -> None:
        """打开网址：让系统把网址交给这次任务自己开的浏览器（和在别的程序里点一个链接一样），它在当前窗口开一个新标签页。
        不往地址栏里写字再按回车：浏览器在后台时，地址栏写进去的字它不认，回车也不跳转（实测一直停在原来的网页）。"""
        bundle, own = browser()
        mine = next((m for m in self._opened if m["bundle"] == bundle), None)
        if mine is None:
            self.open(OWN_BROWSER_NAME if own is not None else "Safari")
        elif mine is not self._now:
            self._use(mine)
        before, old_page = self._looks(), self._page()
        url = urllib.parse.quote(url, safe=URL_SAFE)  # 搜索词里的中文、空格要转码，不然系统不当它是网址
        # 自己的浏览器可能同时开着好几个（几个帮手各一个，或上一件留着的）：按进程号交给这件事用的那一个。
        # 「open -a 程序 网址」只能说交给这个程序，系统随便挑一个，网址会跑进别的帮手的浏览器
        if not (own is not None and self._pid and open_url_in(self._pid, url)):
            done = subprocess.run(["open", "-g", *(["-a", str(own)] if own is not None else ["-b", bundle]), url],
                                  capture_output=True, text=True)
            if done.returncode != 0:
                raise LiveError(f"这个网址打不开：{(done.stderr or '').strip()[:80] or url}")
        deadline = time.monotonic() + GOTO_WAIT
        while time.monotonic() < deadline and not self._changed(before):  # 新标签页出来、网页开始加载
            pass
        self._input, self._unsure = None, None
        if not urllib.parse.urlsplit(url).fragment:  # 网址里指了位置（#…）的，浏览器自己会跳过去
            self._to_content(old_page)

    def _page(self):
        return _web_page(self._win) if self._win is not None else None

    def _to_content(self, old_page) -> None:
        """打开网页后跳到正文（像读屏软件的「跳到正文」）：等网页加载完，正文开头不在画面上方就滚到顶上。
        网页顶上常是大块公告、广告，不跳的话模型和你看到的都是它们。"""
        deadline = time.monotonic() + LOAD_WAIT
        page = None
        while time.monotonic() < deadline:
            page = self._page()
            if page is not None and page != old_page and _attr(page, "AXLoaded"):
                break
            page = None
            if self._heard_anything():  # 等下一个变化（加载完了也是一个），不再隔 0.2 秒问一次
                self._feed.wait(self._feed.seq, 0.2, self._region)
            else:
                time.sleep(0.2)
        if page is not None:
            self._jumped = str(_attr(page, "AXURL") or "")
            self._jump(page)

    _jumped = ""  # 跳过正文的是哪个网址：同一个网页只跳一次，你或模型自己滚过的不拉回去

    def page_url(self) -> str:
        """现在打开的网页的地址；不是网页、读不到是空。"""
        try:
            page = self._page() if self._win is not None and self._web() else None
            return str(_attr(page, "AXURL") or "") if page is not None else ""
        except Exception:  # noqa: BLE001 —— 只是给提示用，读不到就不给
            return ""

    def _new_page(self) -> None:
        """进了新网页（不管是打开网址、点链接、按回车还是提交表单进来的）：加载完就跳到正文，每个网页一次。"""
        if self._win is None or not self._web():
            return
        page = self._page()
        if page is None or not _attr(page, "AXLoaded"):
            return
        url = str(_attr(page, "AXURL") or "")
        if url == self._jumped:
            return
        self._jumped = url
        self._input = None  # 换了网页：上一页点过的输入框已经没了，再往里写会失败
        if not urllib.parse.urlsplit(url).fragment:  # 网址里指了位置（#…）的，浏览器自己会跳过去
            self._jump(page)

    def _jump(self, page) -> None:
        """正文开头不在画面上方就把它滚到顶上。"""
        start, scroller = _content_start(page), _scroller_of(page)
        place, view, whole = (_rect(start) if start is not None else None, _rect(scroller) if scroller is not None else None,
                              _rect(page))
        if place is None or view is None or whole is None or place[1] - view[1] <= view[3] * CONTENT_FOLD:
            return
        bar = _attr(scroller, "AXVerticalScrollBar")
        room = whole[3] - view[3]
        if bar is not None and room > 0:  # 滚动条能精确放：正文开头放到画面顶上
            offset = place[1] - whole[1] - CONTENT_MARGIN
            if AX.AXUIElementSetAttributeValue(bar, "AXValue", max(0.0, min(1.0, offset / room))) == 0:
                _moved(start, place)
                return
        if AX.AXUIElementPerformAction(start, "AXScrollToVisible") == 0:
            _moved(start, place)

    def reveal(self, ref: str) -> None:
        """动手前先把它滚进画面（像 Playwright 那样）：列给模型的控件也有画面外的，不滚的话
        按下去你看不见，按坐标点的退路也点不着。已经整个看得见就不动；滚动由系统做，会把它放到中间。"""
        element = self._seen.get(ref)
        rect = _rect(element) if element is not None else None
        if rect is None or isinstance(element, _Spot) or _in_view(rect, element):  # 截图上认出来的本来就在画面上
            return
        if self._glide_into_view(element, rect, self._flicked):
            return
        if AX.AXUIElementPerformAction(element, "AXScrollToVisible") != 0:
            return
        deadline = time.monotonic() + REVEAL_WAIT
        last = rect
        while time.monotonic() < deadline:  # 平滑滚动要一会儿：位置停下再动手
            time.sleep(0.05)
            now = _rect(element)
            if now is None or (now == last and now != rect):
                return
            last = now

    on_op: Callable[[str, dict], None] | None = None  # 每做一个真实操作叫一次（LiveRunner 接上）：直播、录像按它出声

    def attach_changes(self, feed: ChangeFeed, crop, frame, read=None) -> None:
        """接上虚拟屏的变化流（像素那一路）：crop(x, y, w, h, 画面) 裁一块、frame() 现在的画面、read 认字。
        程序的通知也改报进这条流，动手后等的、说的都是同一条。"""
        if feed is self._feed:
            return
        for pid in list(self._watches):
            self._unwatch(pid)
        self._feed, self._pixels, self._frame, self._ocr = feed, crop, frame, read

    def use_detector(self, detector) -> None:
        """程序读不到控件时（游戏、画布、只有画面的窗口），在截图上找能点的东西给模型编号。"""
        self._detect = detector if detector is not None and detector.available else None

    def _spots(self) -> list[tuple[_Spot, str]]:
        """截图上找到的能点的东西 + 框里认出的字（认不出写「图标」），全局坐标（点）。"""
        try:
            shot, (x0, y0, w, _h) = self.capture(), self._bounds()
        except LiveError:
            return []
        k = shot.shape[1] / w  # 截图像素 / 点
        texts = []
        if self._ocr is not None:
            with suppress(Exception):
                texts = self._ocr(shot)
        out = []
        for bx, by, bw, bh, _score in self._detect.detect(shot, scale=k)[:SPOTS_MAX]:
            if bw / k < SPOT_MIN or bh / k < SPOT_MIN:
                continue
            inside = [t.text for t in texts if bx <= t.x + t.w / 2 <= bx + bw and by <= t.y + t.h / 2 <= by + bh]
            label = " ".join(inside).strip()[:LABEL_CHARS] or "图标"
            rect = (x0 + bx / k, y0 + by / k, bw / k, bh / k)
            where = where_in(rect, (x0, y0, w, _h))  # 没有字的只能说在哪：「图标（右上方）」
            out.append((_Spot(rect, label), f"图标（{where}）" if label == "图标" else label))
        out = _apart(out)
        out.sort(key=lambda it: (round(it[0].rect[1] / 20), it[0].rect[0]))  # 按屏幕顺序：从上到下、从左到右
        return out

    def _spot_ref(self, spot: _Spot) -> str:
        """同一个位置的东西下次还是同一个编号（大致同一块，挪了几点也算）。"""
        key = ("spot", round(spot.rect[0] / 8), round(spot.rect[1] / 8), round(spot.rect[2] / 8), round(spot.rect[3] / 8))
        return self._refs.setdefault(key, f"e{len(self._refs) + 1}")

    def _watch(self) -> AXWatch | None:
        """正在用的程序的变化通知：第一次用到才挂上，挂不上（不发通知的程序）记成 None 不再试。"""
        if not self._pid:
            return None
        if self._pid not in self._watches:
            try:
                self._watches[self._pid] = AXWatch(self._pid, self._feed)
            except Exception:  # noqa: BLE001 —— 挂不上：只剩像素那一路（或者按老办法一遍遍读）
                self._watches[self._pid] = None
        return self._watches[self._pid]

    def _heard_anything(self) -> bool:
        """收得到变化吗：程序发通知，或者接上了画面流。都没有就只能按老办法一遍遍读。"""
        return self._watch() is not None or self._pixels is not None

    def _region(self) -> Rect | None:
        """只关心正在用的这个窗口那块（别的窗口、别处变了不算）。"""
        return self._real_rect()

    def _unwatch(self, pid: int) -> None:
        w = self._watches.pop(int(pid), None)
        if w is not None:
            w.close()

    def next_change(self, timeout: float) -> bool | None:
        """等这个窗口的下一阵变化过去（事件驱动 + 防抖）：True = 变了、已经稳定；False = 等满了没变；None = 收不到变化。"""
        if not self._heard_anything():
            return None
        if not self._feed.wait(self._cursor, timeout, self._region):
            return False
        self._cursor = self._feed.quiet(self._region)
        return True

    def change_note(self) -> str:
        """这一下操作之后画面怎么变了，一句话：程序报的（弹出窗口、网页加载完、焦点）+ 最大的几块像素变化
        说成「哪块变成了什么」（「HP」那一条变短了、数字 120 → 150、中间出现了新内容……）。收不到变化就空。"""
        events = self._feed.since(self._mark, self._region())
        parts = [note] if (note := change_note([c for c in events if c.source == "ax"])) else []
        parts += self._pixel_notes([c.box for c in events if c.source == "pixels" and c.box is not None])
        return "；".join(parts)

    def changed_at(self, rect: Rect) -> bool | None:
        """这一下操作以后，屏幕上这一块的像素变了没有（以画面为准：选中是打勾、加框还是变色都一样）。
        没接画面流就 None（不知道）。"""
        if self._pixels is None:
            return None
        return any(c.source == "pixels" and c.box is not None and overlaps(c.box, rect)
                   for c in self._feed.since(self._mark))

    def changed_boxes(self) -> list[Rect] | None:
        """这一下操作以后，这个窗口里哪几块像素变了（屏幕上的点，合并过）。没接画面流就 None。"""
        if self._pixels is None:
            return None
        return _merge_boxes([c.box for c in self._feed.since(self._mark, self._region())
                             if c.source == "pixels" and c.box is not None])

    def _pixel_notes(self, boxes: list[Rect]) -> list[str]:
        win = self._region()
        if not boxes or win is None or self._pixels is None or self._before is None:
            return []
        out, area = [], win[2] * win[3]
        for box in _merge_boxes(boxes)[:CHANGE_REGIONS]:
            if box[2] < CHANGE_MIN and box[3] < CHANGE_MIN:
                continue
            share = box[2] * box[3] / area if area else 1.0
            if share >= WHOLE_SHARE:  # 大半个窗口都换了（换了网页、换了一屏）：一句话就够，不逐块认字（整屏认字要好几秒）
                return ["整个画面换了"]
            before, after = self._pixels(*box, self._before), self._pixels(*box, None)
            if before is None or after is None:
                continue
            kind = classify(before, after, self._ocr if share <= READ_SHARE else None)  # 认字只认小块
            out.append(f"{self._name_of(box, win)}{kind.detail}")
        return out

    def _name_of(self, box: Rect, win: Rect) -> str:
        """这块是什么：先问那个位置的控件叫什么；问不到说方位（「右下方」）。"""
        el = _element_at(self._pid, box[0] + box[2] / 2, box[1] + box[3] / 2)
        for _ in range(4):  # 往上找一层有名字的（按钮里的图标没名字，按钮有）
            if el is None:
                break
            label = str(_attr(el, "AXTitle") or _attr(el, "AXDescription") or "").strip()
            if label and len(label) <= 20:
                return f"「{label}」那块"
            el = _attr(el, "AXParent")
        return f"{where_in(box, win)}那块"

    def _op(self, kind: str, info: dict | None = None) -> None:
        if getattr(self, "_feed", None) is not None:
            self._watch()  # 第一次动这个程序：挂上它的通知
            self._mark = self._cursor = self._feed.seq  # 从这一下开始算「之后的变化」
            self._before = self._frame() if self._frame is not None else None
        if self.on_op is not None:
            with suppress(Exception):
                self.on_op(kind, info or {})

    def _flicked(self) -> None:
        """像人一样划了一下：一声滚轮。"""
        self._op("scroll", {"dy": FLICK_TICKS})

    @staticmethod
    def _glide_into_view(element, rect: Rect, on_flick: Callable[[], None] | None = None) -> bool:
        """像人一样平滑地把它滚到画面中间（只管最近一层竖着滚的区域）。算不出位置返回 False（退回系统的一下跳过去）。"""
        scroller = _scroller_of(element)
        bar = _attr(scroller, "AXVerticalScrollBar") if scroller is not None else None
        view = _rect(scroller) if scroller is not None else None
        now = _attr(bar, "AXValue") if bar is not None else None
        span = _span_of(scroller) if scroller is not None else 0.0
        if view is None or not isinstance(now, int | float) or span <= 0:
            return False
        top = float(now) * span + (rect[1] - view[1])  # 它在整段内容里离顶上多远
        want = (top - (view[3] - min(rect[3], view[3])) / 2) / span  # 放到画面中间
        if not _glide_bar(bar, want, span, view[3], on_flick):
            return False
        return _in_view(_rect(element) or rect, element)

    def _web(self) -> bool:
        return self._now.get("bundle") in (OWN_BROWSER, SAFARI)

    def scroll_fraction(self, direction: str = "down", ref: str | None = None) -> float | None:
        """滚动条现在在哪（0 开头、1 结尾）：读到哪了、还要多久按它算。没有滚动条是 None。"""
        bar = self._bar(direction, ref)
        value = _attr(bar, "AXValue") if bar is not None else None
        return max(0.0, min(1.0, float(value))) if isinstance(value, int | float) else None

    def where(self) -> tuple[str, str]:
        """现在用的是哪个程序（bundle id）、哪个网站（host，不是浏览器就空）：保密内容只能填回给它的地方。"""
        bundle = str(self._now.get("bundle") or "")
        if not self._web() or self._win is None:
            return bundle, ""
        if bundle == OWN_BROWSER:  # 自己的浏览器：地址栏里就是当前标签页的网址
            found = _walk(self._win, lambda e: _attr(e, "AXRole") == "AXTextField"
                          and _attr(e, "AXDescription") == ADDRESS_LABEL)
            url = str(_attr(found[0], "AXValue") or "") if found else ""
        else:  # Safari 的地址栏常只写域名：读网页区域自己的网址
            found = _walk(self._win, lambda e: _attr(e, "AXRole") == "AXWebArea"
                          and str(_attr(e, "AXURL") or "").startswith(("http://", "https://")))
            url = str(_attr(found[0], "AXURL") or "") if found else ""
        return bundle, host_of(url)

    def _use(self, mine: dict) -> None:
        self._screen_at = None
        self._now, self._pid, self._win, self._text_doc = mine, mine["pid"], mine["win"], mine["text_doc"]
        self._input, self._seen = None, {}
        self._unsure, self._wanted, self._hits = None, "", []
        self._secret = ""
        self._only(mine)

    def _only(self, mine: dict) -> None:
        """虚拟屏上只露出正在用的程序：这次（或留着的屏上上一件事）开过的别的程序先藏起来，不关，切回去再露出来。
        不藏的话新开的窗口叠在旧窗口上（计算器盖在贪吃蛇上）。藏、露都不会把程序换到前台。"""
        for other in self._opened:
            if other is not mine and not _ended(other["app"]):
                _hidden(other["app"], True)
        _hidden(mine["app"], False)  # 不先问藏没藏：isHidden 在工作室进程里不更新（没有主线程的消息循环）

    def pid(self) -> int | None:
        return self._pid or None

    def _has_window(self, pid: int, bundle: str) -> bool:
        return bool(_attr(AX.AXUIElementCreateApplication(pid), "AXWindows")) if bundle != "com.apple.TextEdit" else True

    def _document(self):
        windows = _attr(AX.AXUIElementCreateApplication(self._pid), "AXWindows") or []
        if self._text_doc:
            return next((w for w in windows if _walk(w, lambda e: _attr(e, "AXRole") == "AXTextArea")), None)
        return windows[0] if windows else None

    def _real_rect(self) -> Rect | None:
        """窗口实际在哪：问系统，不问程序。有的程序（用 iOS 技术做的）答应搬了、也说搬了，其实没动。"""
        try:
            b = self._cg_window()["kCGWindowBounds"]
        except LiveError:
            return None
        return (float(b["X"]), float(b["Y"]), float(b["Width"]), float(b["Height"]))

    def _arrived(self, x: float) -> bool:
        real = self._real_rect()
        return real is not None and abs(real[0] - x) <= MOVE_SLOP

    def move_to(self, x: float, y: float) -> Rect:
        """搬到虚拟屏。系统确认到了才算；搬不过去就不操作它，不能在你的屏幕上动手。"""
        home = self._real_rect()
        if home and self._now.get("home") is None:
            self._now["home"] = (home[0], home[1])
        value = AX.AXValueCreate(AX.kAXValueCGPointType, NSPoint(x, y))
        for _ in range(MOVE_TRIES):
            AX.AXUIElementSetAttributeValue(self._win, "AXPosition", value)
            time.sleep(0.3)
            if self._arrived(x):
                time.sleep(0.5)  # 有的程序过一会儿又弹回去：再看一眼
                if self._arrived(x):
                    self._screen_at = (x, y)
                    return self._real_rect()
        if self._move_while_active(x, y, value):
            self._screen_at = (x, y)
            return self._real_rect()
        if _screen_locked():  # 不是程序的问题，模型换什么办法都没用
            raise LiveError("屏幕锁着，窗口搬不动。解锁以后再试一次")
        raise LiveError("这个程序的窗口搬不到虚拟屏上，为了不动你的屏幕，这次不操作它")

    def frame(self) -> Rect | None:
        return self._real_rect()

    def lend(self, back_url: str = "") -> str:
        """接管（take over）：把正在用的窗口挪到用户的主屏幕中间、放到最前面，用户用自己的鼠标键盘操作。
        自己的浏览器还会换成「你在操作 · 交还给助手」，点了就访问 back_url。返回程序名。"""
        if not self._now or self._win is None:
            raise LiveError("现在没有正在用的窗口，没什么可以交给你操作的")
        rect = self._real_rect()
        self._lent = (rect[0], rect[1]) if rect else self._screen_at
        main = NSScreen.screens()[0].frame()  # 主屏幕（有菜单栏的那块）；全局坐标的原点在它左上角
        w, h = (rect[2], rect[3]) if rect else (1280.0, 820.0)
        x, y = max(0.0, (main.size.width - w) / 2), max(40.0, (main.size.height - h) / 2)
        app = self._now["app"]
        _hidden(app, False)
        AX.AXUIElementSetAttributeValue(self._win, "AXPosition", AX.AXValueCreate(AX.kAXValueCGPointType, NSPoint(x, y)))
        AX.AXUIElementPerformAction(self._win, "AXRaise")
        app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
        if self._now.get("bundle") == OWN_BROWSER and back_url:
            _tell_browser(f"cwbrowser://lent?back={urllib.parse.quote(back_url, safe='')}")
        return str(app.localizedName() or "")

    def take_back(self) -> None:
        """交还：窗口挪回虚拟屏原来的位置（搬到了才算），助手接着做；自己的浏览器换回「助手」标。"""
        if self._lent is None:
            return
        x, y = self._lent
        self._lent = None
        if self._now.get("bundle") == OWN_BROWSER:
            _tell_browser("cwbrowser://returned")
        self.move_to(x, y)
        self._input, self._unsure, self._seen = None, None, {}  # 你动过了：控件、输入框都重新看

    def resize(self, w: float, h: float) -> Rect:
        """在虚拟屏上把太大的窗口缩到放得下。原来的大小记下，收尾时放回去（下次你打开它还是原来的样子）。"""
        now = self._real_rect()
        if now and self._now.get("size") is None:
            self._now["size"] = (now[2], now[3])
        AX.AXUIElementSetAttributeValue(self._win, "AXSize", AX.AXValueCreate(AX.kAXValueCGSizeType, NSSize(w, h)))
        time.sleep(0.3)
        got = self._real_rect()
        if got is None or (now and abs(got[2] - now[2]) < 1 and abs(got[3] - now[3]) < 1):
            raise LiveError("这个窗口不让改大小")
        return got

    def _move_while_active(self, x: float, y: float, value) -> bool:
        """有的程序（用 iOS 技术做的，比如时钟、地图）在后台不听搬窗口：让它到前台一下，搬完立刻把焦点还给用户。"""
        app = self._now.get("app")
        if app is None:
            return False

        def move() -> None:
            for _ in range(ACTIVE_TRIES):
                time.sleep(0.1)
                AX.AXUIElementSetAttributeValue(self._win, "AXPosition", value)
                if self._arrived(x):
                    return

        self._while_front(move)  # 不管搬没搬成，都把焦点还回去
        time.sleep(0.5)  # 还焦点后再确认一次：有的程序会弹回去
        return self._arrived(x)

    def _gone(self) -> bool:
        """当前程序已经退出了（你关掉了它，或者它自己退了）：忘掉它，当成现在没有在用的程序。
        不忘的话，留着的虚拟屏会把它带进下一件事，一读画面就去搬一个已经没有的窗口，每件事一开始就失败。"""
        app = self._now.get("app")
        if app is None or not _ended(app):
            return False
        self._opened = [m for m in self._opened if m is not self._now]
        self._launched.discard(self._now.get("bundle"))
        self._now, self._pid, self._win, self._screen_at = {}, 0, None, None
        return True

    def _keep_on_screen(self) -> None:
        """操作过程中窗口跑回你的屏幕（比如程序自己调整位置）：搬回来；搬不回来就停。"""
        if self._screen_at and not self._arrived(self._screen_at[0]):
            self.move_to(*self._screen_at)

    def _read(self, visible: bool = False) -> list[tuple]:
        """读控件树。visible=True 只读画面上看得见的（给模型看的「当前画面」），画面外有什么记在 self._away。"""
        budget = _Budget()
        out: list[tuple] = []
        away: dict | None = {} if visible else None
        for window in self._windows():
            _read_tree(window, budget, out, away=away)
        self._complete = not budget.cut
        if away is not None:
            self._away = away
        return out

    def _matches(self, element, role: str) -> bool:
        return normalize(self._wanted) in normalize(_text_of(element, INPUT_CHARS if role in _INPUTS else LABEL_CHARS))

    def elements(self) -> list[tuple[str, str]]:
        """给模型看的控件。放不下时：正在输入的和 find 找到的最优先，然后弹窗里的、能操作的、普通文字；显示时还按屏幕顺序。"""
        if self._win is None or self._gone():  # 没有在用的程序（或刚被关掉）：画面是空的，要用就重新打开
            return []
        self._keep_on_screen()
        self._new_page()
        found = self._read(visible=True)  # 只给看得见的（像浏览器助手只看视口）：长网页滚到哪，看到的就是哪
        listed = {item[0] for item in found}
        found += [hit for hit in self._hits if hit[0] not in listed]  # find 找到的画面外的也列上，点它时会先滚过去
        focused = _attr(AX.AXUIElementCreateApplication(self._pid), "AXFocusedUIElement")

        def rank(item) -> int:
            element, role, urgent = item[1]
            if element == focused or (self._wanted and self._matches(element, role)):
                return 0
            return 1 if urgent else 3 if role == "AXStaticText" else 2

        ranked = sorted(enumerate(found), key=rank)
        chosen: list[tuple[int, object, str, str]] = []
        looked = 0
        for at, (element, role, _urgent) in ranked:
            if len(chosen) >= MAX_ELEMENTS:
                break
            looked += 1
            # 大块文字（比如系统信息的详情）截短了就读不到内容
            text = _text_of(element, INPUT_CHARS if role in _INPUTS else TEXT_CHARS if role == "AXStaticText" else LABEL_CHARS)
            if text or role in _INPUTS:
                chosen.append((at, element, role, text))
        self._hidden = len(found) - looked
        self._seen = {}
        out = []
        for _at, element, role, text in sorted(chosen, key=lambda c: c[0]):
            ref = self._refs.setdefault(element, f"e{len(self._refs) + 1}")
            self._seen[ref] = element
            if role in _INPUTS:  # 点中输入框界面不会变：写明白，不然模型以为没点上
                text = f"{_ROLES[role]}{'（已选中）' if element == self._input else ''}：{text}"
            out.append((ref, f"{text}{_toggle_mark(element, role)}"))
        self._groups = _group(self._seen)
        if self._detect is not None and sum(len(t.strip()) for _r, t in out) < BLIND_CHARS:
            # 读不到控件的程序（游戏、画布）：在截图上找能点的东西，同样编号，点它就是点那个位置
            for spot, label in self._spots():
                ref = self._spot_ref(spot)
                self._seen[ref] = spot
                out.append((ref, label))
        return out

    def groups(self) -> dict[str, int]:
        """编号 → 第几组：同一条帖子、同一行里的字和按钮是一组。模型才分得清「评论」按钮是谁那条的。"""
        return dict(self._groups)

    def scroll_note(self) -> str:
        """画面上主要的几块可滚动区域滚到了哪：读系统滚动条的位置（macOS 平时把滚动条藏起来，截图里常看不到，
        这里不看图也读得到）。到没到底由程序说，模型不用猜。读不到滚动条的不说。"""
        win = _rect(self._win) if self._win is not None else None
        areas = [(e, r) for e, r in self._away.get("areas") or [] if win and r[2] * r[3] >= SCROLL_SHARE * win[2] * win[3]]
        if not areas:
            return ""
        areas.sort(key=lambda x: -x[1][2] * x[1][3])
        out = []
        for element, rect in areas[:SCROLL_AREAS]:
            where = _scroll_place(element)
            if where is None:
                continue
            if "放得下" in where and (self._away.get("above") or self._away.get("below")):
                # 这一块自己不滚，可里面有内容在画面外（网页里的小滚动框，辅助功能不单独给它滚动条）
                more = "和".join(w for w, k in (("上面", "above"), ("下面", "below")) if self._away.get(k))
                where = f"：外面这层不滚，但里面的内容{more}还有（滚动时对着内容滚，到没到头看画面变不变）"
            ref = "" if self._is_page(element) else next(
                (r for r, e in self._seen.items() if (b := _rect(e)) is not None and _within(b, rect)), "")
            out.append(f"{_area_name(element)}{f'（{ref} 所在那块）' if ref else ''}{where}")
        return ("滚动位置：" + "；".join(out)) if out else ""

    def _is_page(self, area) -> bool:
        page = self._page()
        return page is not None and _scroller_of(page) == area

    def screen_note(self) -> str:
        """当前画面没列全时要告诉模型：不说的话，它会以为没有。"""
        notes = [note] if (note := self.focus_note()) else []
        if self.loading():
            notes.append("网页还在加载，内容可能还没出全")
        tabs = self.list_tabs() if self._web() else []
        if len(tabs) > 1:  # 开着几个标签页：每一步都说，切换时不用先查（browser-use 每一步也带着）
            notes.append("标签页：" + "；".join(f"{i}. {t[:TAB_TITLE_CHARS]}{'（正在看）' if on else ''}"
                                               for i, (t, on) in enumerate(tabs, 1)))
        if where := self.scroll_note():
            notes.append(where)
        away = [w for w, k in (("上面", "above"), ("下面", "below")) if self._away.get(k)]
        if away:
            notes.append(f"只列了画面上看得见的，画面{'和'.join(away)}还有内容：要看就 scroll（要最前、最后的用 edge 一下到头），"
                         "要找什么用 find（找到的会列出来，点它会先滚过去）")
        if self._hidden:
            notes.append(f"还有约 {self._hidden} 项没列出，要找什么用 find")
        if not self._complete:
            notes.append("这个程序控件太多或没响应，没读完，列出的可能不全")
        return "；".join(notes)

    def find(self, text: str = "", pattern: str = "", role: str = "", exact: bool = False, within: str = "") -> int:
        """找控件，像 Playwright 的定位器：按字（包含就算，exact 一字不差）或正则 pattern，
        可只找某一类（role：link / button / textbox / checkbox / radio / menuitem / text），
        可只在某一块里找（within：那一块的编号，或那一块里的一段字，取它所在的那一块）。
        整个窗口找（画面外的也算），找到的每一处都分配编号，下一次排在当前画面最前面。返回找到几处（去掉重复）。"""
        rule = re.compile(pattern) if pattern else None
        roles = FIND_ROLES.get(role) if role else None
        if role and roles is None:
            raise LiveError(f"role 只能是 {'、'.join(FIND_ROLES)}")
        self._wanted = text if not rule and not exact else ""
        if not (rule or normalize(text) or roles):
            self._hits, self._found = [], []
            return 0
        roots = [self._block(within)] if within else self._windows()
        budget = _Budget()
        budget.nodes = FIND_NODES  # 找东西要读全：长网页几千项，读一遍也只要零点几秒
        items: list[tuple] = []
        for root in roots:
            _read_tree(root, budget, items)
        hits, found = [], []
        kept: dict = {}  # 已经算过的控件 → 它的字：嵌在里面、字又一样的（链接里的那段字）不再算一处
        for element, kind, urgent in items:
            if roles is not None and kind not in roles:
                continue
            # 要交回原文（链接、价格行）：按段落的长度读，按钮的 60 字会把链接截断
            shown = _text_of(element, INPUT_CHARS if kind in _INPUTS else TEXT_CHARS)
            if rule:
                ok = bool(rule.search(shown))
            elif text:
                ok = normalize(shown) == normalize(text) if exact else normalize(text) in normalize(shown)
            else:
                ok = bool(shown.strip())
            if not ok:
                continue
            hits.append((element, kind, urgent))
            key = " ".join(shown.split())
            up, inner = element, False
            for _ in range(FIND_NEST):
                up = _attr(up, "AXParent")
                if up is None:
                    break
                if kept.get(up) == key:
                    inner = True
                    break
            if not inner:  # 不同地方同名的（页头和列表里都有「第7集」）照样各算一处
                kept[element] = key
                ref = self._refs.setdefault(element, f"e{len(self._refs) + 1}")
                self._seen[ref] = element
                found.append((ref, key))
        self._hits, self._found = hits[:MAX_ELEMENTS], found
        if not hits:
            self._wanted = ""
        return len(found)

    def _block(self, within: str):
        """within 指的那一块：编号就是那个控件；一段字就取写着它的控件所在的那一块（往外一层）。"""
        if within in self._seen:
            return self._seen[within]
        for element, _role, _ in self._read():
            if normalize(within) and normalize(within) in normalize(_text_of(element)):
                return _attr(element, "AXParent") or element
        raise LiveError(f"没找到「{within}」这一块，within 写它的编号或那一块里的一段字")

    def text_bounds(self, quote: str, reveal: bool = False) -> tuple[Rect, str, list[Rect]] | None:
        """一句话在屏幕上的位置（画面标注用）：（外框, "quote", 每一行的范围）是那几行字本身；
        拿不到一段字的范围就是写着它的整块控件（外框, "box", []）。reveal=True 先把它滚进画面。
        同一句出现好几次（回复里引用了原话，「>」开头）时用原话那一份。找不到、不在画面上是 None。"""
        want = _flat(quote)
        if not want or self._win is None:
            return None
        hits = self._quote_hits(want)
        if hits and not all(quote_span(str(_attr(e, "AXValue") or ""), quote) for *_, e, _t in hits):
            hits = self._quote_hits(want, fresh=True)  # 记下的字对不上了（网页变了）：重读
        if not hits:
            return None
        _quoted, _size, element, text = min(hits, key=lambda h: h[:2])  # 原话优先（引用的那份排后面），再挑最贴近的一块
        if reveal:
            ref = self._refs.setdefault(element, f"e{len(self._refs) + 1}")
            self._seen[ref] = element
            self.reveal(ref)
        rect = _rect(element)
        if rect is None or not _in_view(rect, element):
            return None
        span = quote_span(text, quote)
        lines = _line_rects(element, *span) if span else []
        # 量出来比这句话该有的短得多：不画一个小点，整块框出来
        if sum(r[2] for r in lines) < (span[1] if span else len(want)) * MIN_CHAR_W:
            return rect, "box", []
        x0, y0 = min(r[0] for r in lines), min(r[1] for r in lines)
        x1, y1 = max(r[0] + r[2] for r in lines), max(r[1] + r[3] for r in lines)
        return (x0, y0, x1 - x0, y1 - y0), "quote", lines

    def _quote_hits(self, want: str, fresh: bool = False) -> list[tuple]:
        """写着这句话的控件（只看真正显示字的那块：外层分组的说明里也带着整句，量出来只有一点点）。
        整个窗口的字读一遍要两秒多（长评论页一万多个控件），一批标注里每条都重读太慢：读一次记 TEXT_CACHE 秒。"""
        now = time.monotonic()
        cached = getattr(self, "_texts", None)
        if fresh or cached is None or cached[0] is not self._win or now - cached[1] > TEXT_CACHE:
            budget = _Budget()
            budget.nodes = FIND_NODES
            items: list[tuple] = []
            for root in self._windows():
                _read_tree(root, budget, items)
            texts = [(element, text) for element, _kind, _ in items
                     if isinstance(text := _attr(element, "AXValue"), str) and text.strip()]
            self._texts = cached = (self._win, now, [(e, t, _flat(t), _skeleton(t)[0]) for e, t in texts])
        found = [(e, t) for e, t, flat, _b in cached[2] if want in flat]
        if not found:  # 原样对不上：只比字和数字（标点、全角半角不算），再不行看前半句或后半句在不在（模型改了几个字）
            bones = _skeleton(want)[0]
            half = max(QUOTE_PIECE, len(bones) // 2)
            pieces = [bones] if len(bones) < QUOTE_PIECE * 2 else [bones, bones[:half], bones[-half:]]
            found = [(e, t) for e, t, _f, b in cached[2]
                     if bones and any(p in b for p in pieces) and quote_span(t, want)]
        return [(t.lstrip().startswith((">", "＞")), len(t), e, t) for e, t in found]

    def found_items(self) -> list[tuple[str, str]]:
        """上一次 find 找到的每一处：（编号, 字），按页面顺序、去掉重复。"""
        return list(self._found)

    def page_text(self) -> str:
        """当前网页（不是网页就是窗口）的全部文字，按页面顺序，连着重复的只留一份：给 extract 交给模型挑。"""
        page = self._page() if self._win is not None and self._web() else None
        budget = _Budget()
        budget.nodes = FIND_NODES
        items: list[tuple] = []
        for root in [page] if page is not None else self._windows():
            _read_tree(root, budget, items)
        lines: list[str] = []
        for element, kind, _ in items:
            line = " ".join(_text_of(element, INPUT_CHARS if kind in _INPUTS else TEXT_CHARS).split())
            if line and (not lines or lines[-1] != line):
                lines.append(line)
        return "\n".join(lines)

    def link_url(self, ref: str) -> str:
        """画面上这个链接指向的网址（没有就空）。"""
        element = self._seen.get(ref)
        return "" if element is None or isinstance(element, _Spot) else str(_attr(element, "AXURL") or "")

    def download_links(self) -> list[tuple[str, str]]:
        """画面上能下载的链接（编号, 网址）：指向文件（看后缀）、视频地址，或者链接上写着「下载」。"""
        out = []
        for ref, element in self._seen.items():
            if isinstance(element, _Spot) or _attr(element, "AXRole") != "AXLink":
                continue
            url = str(_attr(element, "AXURL") or "")
            label = " ".join(str(_attr(element, k) or "") for k in ("AXTitle", "AXDescription"))
            if url.startswith(("http://", "https://")) and downloadable(url, label):
                out.append((ref, url))
        return out

    def browser_download(self, url: str) -> None:
        """让助手的浏览器下这个网址（带着网站的登录状态和当前网页作来源页）。"""
        _tell_browser(f"cwbrowser://download?url={urllib.parse.quote(url, safe='')}")

    def found(self) -> list[str]:
        """上一次 find 找到的每一段字（按页面顺序、去掉重复）。"""
        return [t for _, t in self._found]

    def _element(self, ref: str):
        element = self._seen.get(ref)
        if element is None:
            raise LiveError(f"画面上没有 {ref} 了，界面可能变了")
        return element

    def rect(self, ref: str) -> Rect | None:
        return _rect(self._seen[ref]) if ref in self._seen else None

    def click(self, ref: str) -> None:
        """只有确实没按上才换办法。按下去了但画面没变是「不确定」：可能只是程序慢，再点一次可能发两遍、把勾选又关掉。"""
        element = self._element(ref)
        if isinstance(element, _Spot):  # 截图上认出来的：点那个位置（往窗口发真实的点击，不动你的鼠标）
            x, y, w, h = element.rect
            self._click_in_window(x + w / 2, y + h / 2)
            return
        if _attr(element, "AXRole") in _INPUTS:
            AX.AXUIElementSetAttributeValue(element, "AXFocused", True)
            self._input, self._fresh, self._unsure = element, True, None
            return
        rect = _rect(element)
        again = self._unsure == element
        self._unsure = None
        if again and rect is not None:  # 模型看过画面，确认上一下没起作用：有的按钮要程序在前台才响应
            x, y = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
            self._while_front(lambda: self._click_in_window(x, y))
            return
        before = self._looks()
        pressed = _press(element)
        if self._changed(before):
            return
        # 用 iOS 技术做的程序（比如时钟）说按了却没反应，只有它们才接着试
        if pressed == "busy" or (pressed and not self._ios_app()):
            self._unsure = element
            return
        if rect is None:
            if not pressed:
                raise LiveError("这个东西按不下去")
            return
        x, y = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
        self._click_in_window(x, y)  # 往它的窗口发一次真实的点击
        if self._changed(before):
            return
        if self._ios_app():
            self._while_front(lambda: self._click_in_window(x, y))  # 有的按钮要程序在前台才响应：到前台点一下，马上还回去
        else:
            self._unsure = element

    def _ios_app(self) -> bool:
        """这个程序是不是用 iOS 技术做的（链接了 iOSSupport 里的 UIKit）。每个程序查一次。"""
        known = self._now.get("ios")
        if known is None:
            app = self._now.get("app")
            path = str(app.executableURL().path()) if app is not None and app.executableURL() else ""
            got = subprocess.run(["otool", "-L", path], capture_output=True, text=True, timeout=5).stdout if path else ""
            known = self._now["ios"] = "iOSSupport" in got
        return known

    def _post_text(self, text: str) -> None:
        """发一个真的按键（中文也行），只给这个程序。"""
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
            Quartz.CGEventKeyboardSetUnicodeString(event, len(text.encode("utf-16-le")) // 2, text)
            Quartz.CGEventPostToPid(self._pid, event)

    def _windows(self) -> list:
        """这个程序的所有窗口，当前的放最前：点开的东西常常是单独的小窗口。"""
        others = _attr(AX.AXUIElementCreateApplication(self._pid), "AXWindows") or []
        return [self._win, *(w for w in others if w != self._win)]

    def _visible(self) -> list:
        return [item[0] for item in self._read()]

    def _looks(self) -> _Look:
        """窗口现在显示什么：按完比一比，就知道程序是不是真的有反应。"""
        look = _Look(f"{_text_of(e)}{_toggle_mark(e, role)}" for e, role, _ in self._read())
        look.whole = self._complete
        return look

    def _changed(self, before: _Look, look: Callable[[], _Look] | None = None) -> bool:
        """按完程序有没有反应：一变就走，一直没变才等满。收得到通知时，来了一阵变化先等它安静下来再比
        （网页、弹窗还在出来时就比，常比出「没变」或半截画面）；没来通知照样按时比一次（有的变化不发通知）。"""
        heard, after, settled = self._heard_anything(), self._mark, False
        for _ in range(AX_POLLS):
            if not heard:
                time.sleep(AX_POLL)
            elif self._feed.wait(after, AX_POLL, self._region) and not settled:
                settled = True
                self._feed.quiet(self._region)
            after = self._feed.seq
            if differs(before, (look or self._looks)()):
                return True
        return False

    def _view(self) -> _Look:
        """画面上看得见的是什么、在哪：滚动不改网页上的字，只改露出来的是哪一段、在什么位置。"""
        look = _Look(f"{_text_of(e)}@{(_rect(e) or (0, 0))[1]:.0f}" for e, _role, _ in self._read(visible=True))
        look.whole = self._complete
        return look

    def _while_front(self, act) -> None:
        """让程序到前台做一件事，马上把焦点还给用户。这一瞬间你打的字可能进它，所以只在别的办法都不行时用。"""
        app = self._now.get("app")
        if app is None:
            act()
            return
        with _FRONT:
            self._front_now(app, act)

    @staticmethod
    def _front_now(app, act) -> None:
        front = _front_bundle()
        try:
            app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
            time.sleep(0.15)
            act()
            time.sleep(AX_POLL * AX_POLLS)  # 这里要等够再还焦点：还早了程序可能不再响应
        finally:
            back = NSRunningApplication.runningApplicationsWithBundleIdentifier_(front) if front else []
            if back:
                back[0].activateWithOptions_(NSApplicationActivateIgnoringOtherApps)

    def _click_in_window(self, x: float, y: float, button: str = "left", count: int = 1, mods: tuple[str, ...] = ()) -> bool:
        """只发给这个程序的一次点击：不动你的鼠标，也不抢你正在用的窗口。count：第几下（2 = 双击的第二下）。"""
        g = self._gesture_at(x, y)
        if g is None:
            return False
        code, down, up, _ = _BUTTONS[button]
        flags = 0
        for mod in mods:
            flags |= _MODS.get(mod.casefold(), 0)
        g.focus()
        if count == 1:  # 双击的第二下不再垫一下：中间多一次按下就不算双击了
            g.prime((x, y))
        for kind in (down, up):
            g.send(kind, (x, y), state=count, button=code, flags=flags)
            time.sleep(0.05)
        return True

    def _gesture_at(self, x: float, y: float) -> Gesture | None:
        """发给 (x, y) 处这个程序的窗口（弹出的小窗口在主窗口前面）；都不在那里就发给主窗口。"""
        listed = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
        mine = [w for w in listed if w.get("kCGWindowOwnerPID") == self._pid and w.get("kCGWindowLayer") == 0]
        hit = next((w for w in mine if _inside(w["kCGWindowBounds"], x, y)), None)
        if hit is None:
            try:
                hit = self._cg_window()
            except LiveError:
                return None
        b = hit["kCGWindowBounds"]
        return Gesture(self._pid, int(hit["kCGWindowNumber"]), (float(b["X"]), float(b["Y"])))

    def _cg_window(self) -> dict:
        listed = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
        mine = [w for w in listed if w.get("kCGWindowOwnerPID") == self._pid and w.get("kCGWindowLayer") == 0]
        if not mine:
            raise LiveError("找不到这个程序的窗口")
        # 弹出的对话框排在最前面，但它不是主窗口：认错了会以为窗口跑了
        return max(mine, key=lambda w: w["kCGWindowBounds"]["Width"] * w["kCGWindowBounds"]["Height"])

    def app_name(self) -> str:
        return str(self._cg_window()["kCGWindowOwnerName"])

    def _bounds(self) -> Rect:
        """窗口在哪、多大。程序一时不回应（网页刷新时常见）读不到，就用系统窗口列表里记的。"""
        got = _rect(self._win)
        if got is not None:
            return got
        b = self._cg_window()["kCGWindowBounds"]
        return (float(b["X"]), float(b["Y"]), float(b["Width"]), float(b["Height"]))

    def geometry(self) -> WindowGeometry:
        x, y, w, h = self._bounds()
        geo = WindowGeometry(x, y, w, h, scale=1.0, handle=int(self._cg_window()["kCGWindowNumber"]))
        return WindowGeometry(x, y, w, h, scale=_grab(self._capture, geo).shape[1] / w, handle=geo.handle)

    def capture(self) -> np.ndarray:
        x, y, w, h = self._bounds()
        return _grab(self._capture, WindowGeometry(x, y, w, h, scale=1.0, handle=int(self._cg_window()["kCGWindowNumber"])))

    def press_at(self, x: float, y: float) -> None:
        """回放：按这个位置上的东西（输入框就是点进去）。"""
        err, element = AX.AXUIElementCopyElementAtPosition(AX.AXUIElementCreateApplication(self._pid), x, y, None)
        for _ in range(5):
            if err != 0 or element is None:
                break
            role = _attr(element, "AXRole")
            if role in _INPUTS:
                AX.AXUIElementSetAttributeValue(element, "AXFocused", True)
                self._input, self._fresh = element, True
                return
            before = self._looks()
            err = AX.AXUIElementPerformAction(element, "AXPress")
            if err == AX_BUSY:  # 可能已经按了，不能再按
                return
            if err == 0:
                if not self._changed(before) and self._ios_app():  # 和模型操作时一样：只有 iOS 技术的程序才接着试
                    self._click_in_window(x, y)
                    if not self._changed(before):
                        self._while_front(lambda: self._click_in_window(x, y))
                return
            element = _attr(element, "AXParent")
        if self._click_in_window(x, y):
            return
        raise LiveError("这个位置上没有能按的东西，窗口可能变了")

    def _press_key_button(self, ch: str) -> None:
        """没有输入框的程序（计算器）：打字 = 按上面对应的键。"""
        if ch.isspace():  # 算式里的空格不用按
            return
        key = CHAR_KEYS.get(ch) or ch
        wanted = NAMES.get(key, (key,))
        found = _walk(self._win, lambda e: _attr(e, "AXRole") == "AXButton"
                      and (_attr(e, "AXDescription") in wanted or _attr(e, "AXTitle") in wanted))
        if not found:
            raise LiveError(f"这个窗口没有能输入的地方，也没有「{ch}」这个键")
        if AX.AXUIElementPerformAction(found[0], "AXPress") != 0:
            raise LiveError(f"「{ch}」这个键按不下去")

    def read_back(self, text: str) -> str | None:
        """写完对一遍：框里没有这段字就返回框里现在的内容；对得上或读不了返回 None。"""
        if self._input is None:
            return None
        if _secure(self._input):  # 密码框看不到字：只对个数（读不到就不对）
            value = _attr(self._input, "AXValue")
            return None if not isinstance(value, str) or not value or len(value) == len(text) else "•" * len(value)
        deadline = time.monotonic() + READ_BACK_WAIT
        while True:
            value = _attr(self._input, "AXValue")
            if not isinstance(value, str) or normalize(text) in normalize(value):
                return None
            if time.monotonic() > deadline:
                return " ".join(value.split())[:LABEL_CHARS]
            time.sleep(0.05)

    _secret = ""  # 正在写的密码框里写了什么（框里读回来是圆点）
    _caret: int | None = None  # 上一个字写在中间时自己放的光标位置

    def type_char(self, ch: str) -> None:
        self._unsure = None
        if self._input is not None and _attr(self._input, "AXRole") is None:
            self._input = None  # 记着的框已经不在了（网页换了、弹窗关了）：当没点过
        if self._input is None:  # 没点过输入框：窗口里只有一个就用它（网页里只看网页的，浏览器的地址栏不算）
            page = self._page() if self._web() else None
            inputs = _walk(page if page is not None else self._win, lambda e: _attr(e, "AXRole") in _INPUTS)
            if not inputs:
                self._press_key_button(ch)
                return
            if len(inputs) != 1:
                raise LiveError("有几个输入框，先点要输入的那个")
            self._input, self._fresh = inputs[0], True
        if self._ios_app():  # 用 iOS 技术做的程序：直接改框里的字它不知道（搜索不会触发），要发真的按键
            if self._fresh:
                self._fresh = False
                AX.AXUIElementSetAttributeValue(self._input, "AXValue", "")
            self._post_text(ch)
            time.sleep(0.03)
            return
        if _secure(self._input):  # 密码框读回来是圆点：接着写的是自己记着的那段，不是读到的
            self._secret = ("" if self._fresh else self._secret) + ch
            self._fresh = False
            err = AX.AXUIElementSetAttributeValue(self._input, "AXValue", self._secret)
            if err != 0:
                raise LiveError("这个输入框写不进去")
            return
        value = _attr(self._input, "AXValue")
        kept = "" if self._fresh or not isinstance(value, str) else value  # 点进去后第一个字替换旧内容（字典会留着上次查的词）
        self._fresh = False
        picked = _selection(self._input, kept)
        caret = None
        if picked is not None:  # 有选中（比如全选过）：像真键盘一样，新字替换选中的那段
            start, length = picked
            kept, caret = kept[:start] + ch + kept[start + length:], start + len(ch)
        elif self._caret is not None and _selection(self._input, kept, empty=True) == (self._caret, 0):
            start = self._caret  # 上一下替换在中间：光标是自己放的，接着在那里插
            kept, caret = kept[:start] + ch + kept[start:], start + len(ch)
        else:
            kept += ch
        self._caret = None
        err = AX.AXUIElementSetAttributeValue(self._input, "AXValue", kept)
        if err != 0:
            raise LiveError("这个输入框写不进去")
        at = None if caret is None else AX.AXValueCreate(AX.kAXValueCFRangeType, (len(kept[:caret].encode("utf-16-le")) // 2, 0))
        # 写回后光标会跑到末尾：放回新字后面
        if at is not None and caret < len(kept) and AX.AXUIElementSetAttributeValue(
                self._input, "AXSelectedTextRange", at) == 0:
            self._caret = caret

    _tapped: int | None = None  # 连按上一下之后有几个窗口

    def tap(self, key: str) -> None:
        """连按里的一下：模型已经想好了一串，只发键，不等反应，也不算「没按上」。"""
        self._unsure = None
        parsed = key_event(key)
        if parsed is None:
            raise LiveError(f"不认识这个按键：{key}")
        self._same_windows()
        self._post_key(key)
        self._fresh = False
        self._tapped = self._window_count()

    def gone(self) -> bool:
        """程序自己退出了（比如点了保存就关）：再看画面也看不到，不是没按上。"""
        if not self._pid:
            return False
        try:  # 问系统进程还在不在：后台线程里程序列表不会及时更新
            os.kill(self._pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        return False

    def _window_count(self) -> int:
        """窗口和弹窗一共几个：读这个很快，连按时每一下都看得起。"""
        windows = _attr(AX.AXUIElementCreateApplication(self._pid), "AXWindows") or []
        sheets = [c for w in windows for c in _attr(w, "AXChildren") or [] if _attr(c, "AXRole") in _SHEETS]
        return len(windows) + len(sheets)

    def _same_windows(self) -> None:
        """连按途中弹了窗就不按了：后面的键会按到弹窗上。"""
        tapped, self._tapped = self._tapped, None
        if tapped is not None and self._window_count() != tapped:
            raise LiveError("窗口变了（可能弹了窗），这一下没按，看看现在的画面")

    def press_key(self, key: str) -> None:
        self._same_windows()
        again = self._unsure == key.casefold()
        self._unsure = None
        parsed = key_event(key)
        if parsed is None:
            raise LiveError(f"不认识这个按键：{key}")
        code, flags = parsed

        def post() -> None:
            for down in (True, False):  # 只发给这个程序，不进你正在用的窗口
                event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
                Quartz.CGEventSetFlags(event, flags)
                Quartz.CGEventPostToPid(self._pid, event)
                time.sleep(0.02)

        if again:  # 模型看过画面，确认上一下没起作用
            self._while_front(post)
            return
        before = self._looks()
        confirm = self._input is not None and key.casefold() in {"enter", "return", "回车"}
        # 网页里的输入框：「确认」它答应了却什么也不做（搜索不会开始），要发真的回车键
        if confirm and not self._web() and AX.AXUIElementPerformAction(self._input, "AXConfirm") in (0, AX_BUSY):
            if not self._changed(before):  # 程序说确认了不等于真的确认了（有的程序什么也不做就答应）
                self._unsure = key.casefold()
            return
        post()
        self._fresh = False  # 按过键（比如全选）：接着打字由程序自己处理
        if not self._changed(before) and not flags:  # 组合键可能是复制这类看不出变化的，不算数
            if self._ios_app():
                self._while_front(post)
            else:  # 可能只是程序慢：回车再按一次可能发两遍
                self._unsure = key.casefold()

    def _center(self, ref: str | None = None) -> tuple[float, float]:
        rect = self.rect(ref) if ref else None
        rect = rect or _rect(self._win)
        return (rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)

    def _content_point(self) -> tuple[float, float]:
        """内容在哪：上次读到的画面上那些控件的中间（取中位数，标题栏、输入框这类边上的不会把它拉偏）。没有就窗口中间。"""
        win = _rect(self._win) if self._win is not None else None
        centers = [(r[0] + r[2] / 2, r[1] + r[3] / 2) for e in list(self._seen.values())[:CONTENT_POINTS]
                   if (r := _rect(e)) is not None and r[2] > 0 and r[3] > 0 and (win is None or _within(r, win))]
        if not centers:
            return self._center()
        xs, ys = sorted(c[0] for c in centers), sorted(c[1] for c in centers)
        return xs[len(xs) // 2], ys[len(ys) // 2]

    def scroll(self, direction: str, amount: int = 5, ref: str | None = None) -> None:
        """后台窗口不理滚轮，翻页键却能收到：先翻一屏，不行再滚轮；都不行就记下，模型再要才到前台。"""
        dy = {"up": amount, "down": -amount}.get(direction, 0)
        dx = {"left": amount, "right": -amount}.get(direction, 0)

        def wheel() -> None:  # 没说滚哪块：对着内容滚（指针下面是哪块就滚哪块，网页里的小滚动框也是）
            self.scroll_at(*(self._center(ref) if ref else self._content_point()), dy, dx)

        again = self._unsure == f"滚动 {direction}"
        self._unsure = None
        if ref:
            self._focus_on(ref)
        if again:  # 模型看过画面还要滚：可能真的只有到前台才行
            self._while_front(wheel)
            return
        before = self._view()  # 看画面上露出来的变没变：整页的字滚了也不变
        key = PAGE_KEYS.get(direction)
        if key:
            self._post_key(key)
            if self._changed(before, self._view):
                return
        wheel()
        if not self._changed(before, self._view):  # 也可能已经到头了
            self._unsure = f"滚动 {direction}"

    def scroll_to(self, direction: str, where: float, ref: str | None = None) -> bool:
        """滚到整段内容的某个位置（0 开头、1 结尾，像拖滚动条）：模型按顺序估出要的在哪，一下过去。
        direction 只用来分竖着还是横着。设不了滚动条返回 False。"""
        bar = self._bar(direction, ref)
        if bar is None:
            return False
        scroller = _attr(bar, "AXParent")
        view = _rect(scroller) if scroller is not None else None
        return _glide_bar(bar, where, _span_of(scroller), view[3] if view else 0.0, self._flicked)

    def _bar(self, direction: str, ref: str | None):
        """要滚的那块内容的滚动条：给了编号就是它所在的那块，没给就是网页。"""
        element = self._seen.get(ref) if ref else None
        scroller = _scroller_of(element) if element is not None else None
        if scroller is None:
            page = self._page()
            scroller = _scroller_of(page) if page is not None else None
        horizontal = direction in ("left", "right")
        return _attr(scroller, "AXHorizontalScrollBar" if horizontal else "AXVerticalScrollBar") if scroller else None

    def scroll_edge(self, direction: str, ref: str | None = None, moved: Callable[[], None] | None = None) -> bool:
        """一下滚到这个方向的尽头（像 End / Home 键）：最新的在最下面时不用一屏一屏翻。
        滚到底又加载出新内容的（网页常见），接着到底，直到不再变长。返回是不是真到头了。"""
        far = 1.0 if direction in ("down", "right") else 0.0
        bar = self._bar(direction, ref)
        if bar is None:  # 没有能直接设的滚动条：按 End / Home
            key = EDGE_KEYS.get(direction)
            if key is None:
                self.scroll(direction, 50, ref)
                return False
            if ref:
                self._focus_on(ref)
            self._post_key(key)
            if moved:
                moved()
            time.sleep(EDGE_SETTLE)
            return False
        inner = next(iter(_attr(_attr(bar, "AXParent"), "AXChildren") or []), None)
        for _ in range(EDGE_ROUNDS):
            size = _rect(inner) if inner is not None else None
            if AX.AXUIElementSetAttributeValue(bar, "AXValue", far) != 0:
                return False
            if moved:  # 一跳过去就算滚了（出声、光标跟上），再等有没有加载出新内容
                moved()
                moved = None
            time.sleep(EDGE_SETTLE)
            if inner is None or _rect(inner) == size:  # 内容没变长：真到头了（往上翻聊天记录也会在上面加载出更早的）
                return True
        return False  # 一直在加载新内容：没到真正的底

    def _focus_on(self, ref: str) -> None:
        """翻页键只滚焦点所在的那一块：从要滚的内容往外找，第一个接得住焦点的就是它。不用到前台，也不动鼠标。"""
        element = self._element(ref)
        for _ in range(FOCUS_UP):
            if element is None:
                return
            AX.AXUIElementSetMessagingTimeout(element, AX_TIMEOUT)
            if AX.AXUIElementSetAttributeValue(element, "AXFocused", True) == 0 and _attr(element, "AXFocused"):
                return
            element = _attr(element, "AXParent")

    def focus_note(self) -> str:
        """键盘焦点在哪：翻页只滚有焦点的那一块，模型要知道。"""
        focused = _attr(AX.AXUIElementCreateApplication(self._pid), "AXFocusedUIElement")
        if focused is None:
            return ""
        role = _attr(focused, "AXRole")
        name = _text_of(focused).strip()
        if role in _INPUTS:
            return f"键盘焦点在输入框「{name[:20]}」，要翻内容就在 scroll 的 target 写那块内容里的一段字"
        return f"键盘焦点在「{name[:20]}」" if name else ""

    # ---- 业界常用的通用操作：标签页、下拉框、按住键、加载状态 ----

    def _tab_buttons(self) -> list:
        """窗口里的标签页（浏览器、设置窗口的分页都是 AXTabGroup 里的一排）。
        不进网页内容里找：长网页有几千个控件，先读它们，读到上限还轮不到浏览器顶上的那排标签页。"""
        if self._win is None:
            return []
        groups, stack, budget = [], [self._win], _Budget()
        while stack and budget.take():
            element = stack.pop()
            role = _attr(element, "AXRole")
            if role == "AXTabGroup":
                groups.append(element)
                continue
            if role == "AXWebArea" and str(_attr(element, "AXURL") or "").startswith(("http://", "https://")):
                continue
            stack.extend(reversed(_attr(element, "AXChildren") or []))
        return [t for g in groups for t in _attr(g, "AXChildren") or []
                if _attr(t, "AXRole") in ("AXRadioButton", "AXTab")]

    @staticmethod
    def _tab_title(tab) -> str:
        """标签页的名字：不带里面「关闭标签页」这类小按钮的字（有的浏览器把它并进标签页的名字里）。"""
        own = _attr(tab, "AXTitle") or _attr(tab, "AXDescription")
        if not (isinstance(own, str) and own.strip()):
            parts = [_text_of(c) for c in _attr(tab, "AXChildren") or [] if _attr(c, "AXRole") != "AXButton"]
            own = " ".join(x for x in parts if x)
        return _TAB_CLOSE.sub("", str(own)).strip()

    def list_tabs(self) -> list[tuple[str, bool]]:
        """有哪些标签页：（名字, 是不是正在看的）。"""
        return [(self._tab_title(t), _attr(t, "AXValue") in (1, True)) for t in self._tab_buttons()]

    def _tab(self, which: str):
        """按名字（包含就算）或第几个（从 1 数）找标签页；对不上或对上几个都报错，不猜。"""
        tabs = self._tab_buttons()
        if not tabs:
            raise LiveError("这个窗口没有标签页")
        which = which.strip()
        if which.isdigit():
            n = int(which)
            if not 1 <= n <= len(tabs):
                raise LiveError(f"只有 {len(tabs)} 个标签页")
            return tabs[n - 1]
        same = [t for t in tabs if normalize(self._tab_title(t)) == normalize(which)]  # 一字不差的优先
        hits = same or [t for t in tabs if normalize(which) in normalize(self._tab_title(t))]
        if len(hits) != 1:
            raise LiveError(f"没有叫「{which}」的标签页" if not hits else f"有 {len(hits)} 个标签页都对得上「{which}」，写第几个")
        return hits[0]

    def switch_tab(self, which: str) -> None:
        if AX.AXUIElementPerformAction(self._tab(which), "AXPress") not in (0, AX_BUSY):
            raise LiveError("这个标签页切不过去")
        self._input, self._seen = None, {}

    def close_tab(self, which: str = "") -> None:
        """关掉一个标签页（不写就是正在看的）：按它自己的关闭按钮，和人一样。
        不用 cmd+w：发给后台程序的 cmd+w 会被当成「关窗口」，整个窗口都没了（实测）。"""
        tabs = self._tab_buttons()
        tab = self._tab(which) if which.strip() else next((t for t in tabs if _attr(t, "AXValue") in (1, True)), None)
        if tab is None:
            raise LiveError("这个窗口没有标签页")
        close = self._close_button(tab)
        if close is None or AX.AXUIElementPerformAction(close, "AXPress") not in (0, AX_BUSY):
            raise LiveError("这个标签页找不到关闭按钮")
        self._input, self._seen = None, {}

    @staticmethod
    def _close_button(tab):
        """标签页的关闭按钮：在它里面（Safari），或紧挨在它后面（助手自己的浏览器）。"""
        def closes(e) -> bool:
            name = f"{_attr(e, 'AXTitle') or ''}{_attr(e, 'AXDescription') or ''}"
            return _attr(e, "AXRole") == "AXButton" and bool(_TAB_CLOSE.search(name) or "×" in name)
        inside = next((c for c in _attr(tab, "AXChildren") or [] if closes(c)), None)
        if inside is not None:
            return inside
        row = _attr(_attr(tab, "AXParent"), "AXChildren") or []
        at = next((i for i, e in enumerate(row) if e == tab), None)
        after = row[at + 1] if at is not None and at + 1 < len(row) else None
        return after if after is not None and closes(after) else None

    def _menu_items(self) -> list:
        app = AX.AXUIElementCreateApplication(self._pid)
        menus = _walk(app, lambda e: _attr(e, "AXRole") == "AXMenu")
        return [i for mm in menus for i in _attr(mm, "AXChildren") or [] if _attr(i, "AXRole") == "AXMenuItem"
                and isinstance(_attr(i, "AXTitle"), str) and _attr(i, "AXTitle").strip()]

    def _open_dropdown(self, ref: str) -> list:
        element = self._element(ref)
        if _attr(element, "AXRole") not in ("AXPopUpButton", "AXComboBox", "AXMenuButton"):
            raise LiveError("这不是下拉框")
        self.reveal(ref)
        if AX.AXUIElementPerformAction(element, "AXPress") not in (0, AX_BUSY):
            raise LiveError("下拉框点不开")
        deadline = time.monotonic() + DROPDOWN_WAIT
        while time.monotonic() < deadline:
            items = self._menu_items()
            if items:
                return items
            time.sleep(0.05)
        raise LiveError("下拉框点了没展开选项")

    def dropdown_options(self, ref: str) -> list[str]:
        """下拉框里有哪些选项：展开读完再收起来，什么也不选。"""
        items = self._open_dropdown(ref)
        names = [_attr(i, "AXTitle").strip() for i in items]
        self._post_key("Escape")
        return names

    def select_option(self, ref: str, option: str) -> str:
        """下拉框按名字选一项（一字不差优先，其次包含；对上几个就不选）。返回选中的那项。"""
        items = self._open_dropdown(ref)
        names = [_attr(i, "AXTitle").strip() for i in items]
        same = [i for i, n in zip(items, names, strict=True) if normalize(n) == normalize(option)]
        near = same or [i for i, n in zip(items, names, strict=True) if normalize(option) in normalize(n)]
        if len(near) != 1:
            self._post_key("Escape")
            listed = "、".join(names[:20])
            raise LiveError(f"选项里没有「{option}」（有：{listed}）" if not near else f"有几项都对得上「{option}」（{listed}）")
        if AX.AXUIElementPerformAction(near[0], "AXPress") not in (0, AX_BUSY):
            self._post_key("Escape")
            raise LiveError("这一项选不上")
        return _attr(near[0], "AXTitle").strip()

    def hold_key(self, key: str, seconds: float) -> None:
        """按住一个键一会儿再松开（游戏里一直走、长按出菜单）。只发给这个程序。"""
        parsed = key_event(key)
        if parsed is None:
            raise LiveError(f"不认识这个按键：{key}")
        code, flags = parsed
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventPostToPid(self._pid, event)
            if down:
                time.sleep(max(0.05, min(seconds, HOLD_KEY_MAX)))

    def loading(self) -> bool | None:
        """网页是不是还在加载；不是网页就 None。点了链接、新网页还没换上来时，旧网页一直说「加载完了」，
        最早的信号是浏览器工具栏的刷新按钮变成「停止」（实测点下去 0.1 秒就变）：两样都看。"""
        page = self._page() if self._win is not None and self._web() else None
        if page is None:
            return None
        return not _attr(page, "AXLoaded") or self._stop_shown(page)

    def _stop_shown(self, page) -> bool:
        """浏览器工具栏上有「停止」按钮（正在加载时刷新按钮变成它）。只看网页以外的地方（工具栏），网页里的不算。"""
        todo, left = list(_attr(self._win, "AXChildren") or []), STOP_NODES
        while todo and left > 0:  # 广度优先，跳过网页那一整块（进去就是几千个控件）
            e = todo.pop(0)
            left -= 1
            if e == page:
                continue
            label = str(_attr(e, "AXDescription") or _attr(e, "AXTitle") or "").strip()
            if _attr(e, "AXRole") == "AXButton" and label in STOP_LABELS:
                return True
            todo += list(_attr(e, "AXChildren") or [])
        return False

    def _post_key(self, key: str) -> None:
        code, flags = key_event(key)
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventPostToPid(self._pid, event)
            time.sleep(0.02)

    def scroll_at(self, x: float, y: float, dy: int, dx: int = 0) -> None:
        """在 (x, y) 滚滚轮，只发给这个程序：和点、拖一样走按窗口发送（网页内容在后台也收得到）；不行再用公开接口。"""
        g = self._gesture_at(x, y)
        if g is not None:
            g.focus()
            g.wheel((x, y), dy, dx)
            return
        event = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 2, dy, dx)
        Quartz.CGEventSetLocation(event, (x, y))
        Quartz.CGEventPostToPid(self._pid, event)

    def click_at(self, x: float, y: float, button: str = "left", count: int = 1, mods: tuple[str, ...] = ()) -> None:
        for n in range(1, count + 1) if count > 1 else (count,):
            self._click_in_window(x, y, button, n, mods)

    def click_with(self, ref: str, button: str = "left", count: int = 1, hold: float = 0.0,
                   modifiers: tuple[str, ...] = ()) -> None:
        """双击、右键、长按、按住修饰键点。"""
        x, y = self._center(ref)
        if hold:
            self.mouse_event("down", x, y, button)
            time.sleep(min(hold, 10.0))
            self.mouse_event("up", x, y, button)
            return
        element = self._element(ref)
        same = (element, button, count, modifiers)
        again = self._unsure == same
        self._unsure = None
        if again:  # 模型看过画面，确认上一下没起作用
            self._while_front(lambda: self.click_at(x, y, button, count, modifiers))
            return
        before = self._looks()
        if button == "right" and not modifiers and AX.AXUIElementPerformAction(element, "AXShowMenu") in (0, AX_BUSY):
            if not self._changed(before):
                self._unsure = same
            return
        self.click_at(x, y, button, count, modifiers)
        if not self._changed(before):
            if self._ios_app():
                self._while_front(lambda: self.click_at(x, y, button, count, modifiers))
            else:
                self._unsure = same

    def mouse_event(self, kind: str, x: float, y: float, button: str = "left") -> None:
        """按下、拖着走、松开（长按和拖动用）。按下时开始一个手势，拖动和松开沿用它（同一个窗口、同一个编号）。"""
        code, down, up, moved = _BUTTONS[button]
        g = self._held if kind != "down" else None
        if g is None:
            g = self._gesture_at(x, y)
            if g is None:
                raise LiveError("找不到这个程序的窗口")
            if kind == "down":
                g.focus()
                g.prime((x, y), HOLD_PRIMER_GAP)  # 按住类（拖、长按）：等屏幕外那一下的事件先到，不插进拖动中间
        self._held = None if kind == "up" else g
        g.send({"down": down, "up": up, "drag": moved}[kind], (x, y), button=code)

    def hover(self, ref: str) -> None:
        self.hover_at(*self._center(ref))

    def hover_at(self, x: float, y: float) -> None:
        g = self._gesture_at(x, y)
        if g is None:
            return
        g.focus()
        g.move((x, y))

    def drag(self, ref: str, to: str, steps: int = 12) -> None:
        start, end = self._center(ref), self._center(to)
        self.mouse_event("down", *start)
        for i in range(1, steps + 1):
            self.mouse_event("drag", start[0] + (end[0] - start[0]) * i / steps, start[1] + (end[1] - start[1]) * i / steps)
            time.sleep(0.02)
        self.mouse_event("up", *end)

    def clear_field(self) -> None:
        self._fresh = True

    @staticmethod
    def _close_pages(pid: int) -> None:
        """收尾：把这次开的网页都关掉再退出浏览器。不关的话，下次打开它会把上次的网页原样摆出来，
        模型看到的就是上一件事留下的搜索结果（实测它照着旧结果回答过）。"""
        for window in _attr(AX.AXUIElementCreateApplication(pid), "AXWindows") or []:
            button = _attr(window, "AXCloseButton")
            if button is not None:
                AX.AXUIElementPerformAction(button, "AXPress")
        time.sleep(0.3)  # 等窗口真的关上，再退出才不会被记成「退出时还开着」

    def _let_go(self, mine: dict) -> None:
        """放回原处再关掉一个自己开的程序。"""
        self._unwatch(mine["pid"])
        _hidden(mine["app"], False)  # 藏起来的先露出来，才放得回原处
        if mine.get("size"):  # 在虚拟屏上缩过：先放回原来的大小
            AX.AXUIElementSetAttributeValue(mine["win"], "AXSize",
                                            AX.AXValueCreate(AX.kAXValueCGSizeType, NSSize(*mine["size"])))
        if mine["home"]:  # 放回原处，下次打开不会跑到一块已经没了的屏幕上
            AX.AXUIElementSetAttributeValue(mine["win"], "AXPosition",
                                            AX.AXValueCreate(AX.kAXValueCGPointType, NSPoint(*mine["home"])))
        if mine["text_doc"]:  # 这次的草稿不留
            subprocess.run(["osascript", "-e", 'tell application id "com.apple.TextEdit" to quit saving no'],
                           capture_output=True, timeout=5)
        else:
            if mine["bundle"] == SAFARI:  # 自己的浏览器不存网页，不用关
                self._close_pages(mine["pid"])
            _quit([mine["app"]])  # 只关这次自己打开的；不理「退出」就强制退

    def _mine_for(self, target: str) -> dict | None:
        raw = target.strip().removesuffix(".app")
        bundle = _bundle_of(APP_NAMES.get(raw.casefold(), raw))
        return next((m for m in self._opened if bundle and m["bundle"] == bundle), None)

    def holds(self, target: str) -> bool:
        """这个程序是不是这里开的（留在虚拟屏上、藏着的也算）。"""
        return self._mine_for(target) is not None

    def give_up(self, target: str) -> None:
        """别的帮手要用这个程序、这里又没在用：关掉它，让那边自己开（只关这里开的）。"""
        mine = self._mine_for(target)
        if mine is None:
            return
        self._let_go(mine)
        self._opened = [m for m in self._opened if m is not mine]
        if mine is self._now:
            self._now, self._pid, self._win, self._screen_at = {}, 0, None, None
        with _LEDGER_LOCK:
            _ledger_save([x for x in _ledger() if x.get("pid") != int(mine["pid"])])

    def close(self) -> None:
        for mine in self._opened:
            self._let_go(mine)
        self.drop_strays()  # 开了却没出窗口的也关掉
        mine_pids = {int(mine["pid"]) for mine in self._opened}
        with _LEDGER_LOCK:
            _ledger_save([x for x in _ledger() if x.get("pid") not in mine_pids])
        self._opened, self._now, self._pid, self._win = [], {}, 0, None
        self._launched, self._started = set(), {}


_OPS = threading.local()  # 这个线程里正在做的操作种类：同一种套在里面的（点不中换坐标再点）不重复记


def _operation(kind: str, info: Callable[[tuple, dict], dict | None] = lambda a, k: {}):
    """包一个操作方法：一进来就记一条操作（on_op），直播、录像按它一下一声、画一下特效。
    kind 是一类（同一类套在里面的不重复记）；info 可以带 "kind" 细分成 double / press / release / hover，
    返回 None = 这一下不算（拖动途中；长按、拖动由里面的按下、松开记）。"""
    def wrap(fn):
        @functools.wraps(fn)
        def go(self, *a, **k):
            busy = _OPS.__dict__.setdefault("kinds", set())
            extra = info(a, k)
            if kind in busy or extra is None:
                return fn(self, *a, **k)
            busy.add(kind)
            try:
                extra = dict(extra)
                self._op(extra.pop("kind", kind), extra)  # 同一类里细分（双击、按下、松开、悬停）
                return fn(self, *a, **k)
            finally:
                busy.discard(kind)
        return go
    return wrap


_first = lambda a, k, name: a[0] if a else k.get(name, "")  # noqa: E731
_arg = lambda a, k, i, name, default: a[i] if len(a) > i else k.get(name, default)  # noqa: E731


def _clicked(button: str, count: int) -> dict:
    return {"kind": "double" if int(count or 1) >= 2 else "click", "button": str(button or "left")}


def _mouse(a: tuple, k: dict) -> dict | None:
    what = _first(a, k, "kind")
    if what == "drag":  # 按着挪：报光标到了哪（不出声），直播窗靠它从长按换成拖动
        return {"kind": "move", "x": float(_arg(a, k, 1, "x", 0.0)), "y": float(_arg(a, k, 2, "y", 0.0))}
    return {"kind": "press" if what == "down" else "release", "button": str(_arg(a, k, 3, "button", "left"))}


def _wheel(dy: int, dx: int) -> dict:
    """滚了多少（往下、往右是正，和执行时的「滚动 ↓ N」一样；滚轮事件里往上是正）。"""
    return {"dy": -int(dy), "dx": -int(dx)}


def _toward(direction: str, amount: int) -> dict:
    """按方向滚了 amount 格（scroll 自己的说法：down / up / left / right）。"""
    return {"dy": {"down": amount, "up": -amount}.get(direction, 0), "dx": {"right": amount, "left": -amount}.get(direction, 0)}


for _name, _kind, _info in (
    ("click", "click", lambda a, k: {"button": "left"}),
    ("click_with", "click", lambda a, k: None if float(_arg(a, k, 3, "hold", 0.0) or 0)
     else _clicked(_arg(a, k, 1, "button", "left"), _arg(a, k, 2, "count", 1))),
    ("click_at", "click", lambda a, k: _clicked(_arg(a, k, 2, "button", "left"), _arg(a, k, 3, "count", 1))),
    ("press_at", "click", lambda a, k: {"button": "left"}), ("select_option", "click", lambda a, k: {"button": "left"}),
    ("drag", "click", lambda a, k: None),
    ("mouse_event", "click", _mouse),
    ("hover", "hover", lambda a, k: {"kind": "hover"}), ("hover_at", "hover", lambda a, k: {"kind": "hover"}),
    ("type_char", "type", lambda a, k: {"text": str(_first(a, k, "ch"))}),
    ("tap", "key", lambda a, k: {"label": str(_first(a, k, "key"))}),
    ("press_key", "key", lambda a, k: {"label": str(_first(a, k, "key"))}),
    ("hold_key", "key", lambda a, k: {"label": str(_first(a, k, "key"))}),
    ("scroll", "scroll", lambda a, k: _toward(_first(a, k, "direction"), int(_arg(a, k, 1, "amount", 5)))),
    ("scroll_at", "scroll", lambda a, k: _wheel(int(_arg(a, k, 2, "dy", 0)), int(_arg(a, k, 3, "dx", 0)))),
    ("scroll_edge", "scroll", lambda a, k: _toward(_first(a, k, "direction"), 5)),
):
    setattr(MacApp, _name, _operation(_kind, _info)(getattr(MacApp, _name)))


class MacCalculator:
    """计算器。已经开着的不碰（那是你自己在用的），只操作这次自己打开的。"""

    def __init__(self, capture) -> None:
        self._capture = capture  # ScreenIO.capture：截窗口自己的画面
        self._pid = 0
        self._win = None
        self._home: tuple[float, float] | None = None

    @staticmethod
    def _running() -> list[int]:
        out = subprocess.run(["pgrep", "-x", "Calculator"], capture_output=True, text=True).stdout
        return [int(p) for p in out.split()]

    def open(self) -> None:
        if not AX.AXIsProcessTrusted():
            raise LiveError("没有辅助功能权限，操作不了计算器",
                            "到 系统设置 › 隐私与安全性 › 辅助功能 里打开终端的权限，然后重启工作室。")
        if self._running():
            raise LiveError("计算器已经开着了", "这可能是你自己在用的，我不碰它。先关掉计算器，再试一次。")
        subprocess.run(["open", "-g", "-a", "Calculator"], capture_output=True)
        deadline = time.monotonic() + OPEN_WAIT
        while time.monotonic() < deadline:
            pids = self._running()
            if pids:
                self._pid = pids[0]
                windows = _attr(AX.AXUIElementCreateApplication(self._pid), "AXWindows")
                if windows:
                    self._win = windows[0]
                    return
            time.sleep(0.05)
        raise LiveError("计算器没有打开", "确认「计算器」这个应用还在，再试一次。")

    def move_to(self, x: float, y: float) -> Rect:
        home = _rect(self._win)
        if home:
            self._home = (home[0], home[1])
        value = AX.AXValueCreate(AX.kAXValueCGPointType, NSPoint(x, y))
        if AX.AXUIElementSetAttributeValue(self._win, "AXPosition", value) != 0:
            raise LiveError("计算器的窗口搬不过去", "再试一次。")
        time.sleep(0.3)
        rect = _rect(self._win)
        if rect is None or abs(rect[0] - x) > 2:  # 只看它真的到了没有
            raise LiveError("计算器没有到虚拟屏上", "再试一次。")
        return rect

    def _button(self, name: str):
        wanted = NAMES[name]
        buttons = _walk(self._win, lambda e: _attr(e, "AXRole") == "AXButton"
                        and (_attr(e, "AXDescription") in wanted or _attr(e, "AXTitle") in wanted))
        if not buttons:
            raise LiveError(f"在计算器上没找到按钮「{name}」", "可能是系统版本改了叫法。")
        return buttons[0]

    def _cg_window(self) -> dict:
        for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID):
            if w.get("kCGWindowOwnerPID") == self._pid and w.get("kCGWindowLayer") == 0:
                return w
        raise LiveError("找不到计算器的窗口", "再试一次。")

    def app_name(self) -> str:
        return str(self._cg_window()["kCGWindowOwnerName"])

    def _bounds(self) -> Rect:
        """窗口在哪、多大。程序一时不回应（网页刷新时常见）读不到，就用系统窗口列表里记的。"""
        got = _rect(self._win)
        if got is not None:
            return got
        b = self._cg_window()["kCGWindowBounds"]
        return (float(b["X"]), float(b["Y"]), float(b["Width"]), float(b["Height"]))

    def geometry(self) -> WindowGeometry:
        x, y, w, h = self._bounds()
        geo = WindowGeometry(x, y, w, h, scale=1.0, handle=int(self._cg_window()["kCGWindowNumber"]))
        return WindowGeometry(x, y, w, h, scale=_grab(self._capture, geo).shape[1] / w, handle=geo.handle)

    def capture(self) -> np.ndarray:
        x, y, w, h = self._bounds()
        return _grab(self._capture, WindowGeometry(x, y, w, h, scale=1.0, handle=int(self._cg_window()["kCGWindowNumber"])))

    def press_at(self, x: float, y: float) -> None:
        err, element = AX.AXUIElementCopyElementAtPosition(AX.AXUIElementCreateApplication(self._pid), x, y, None)
        for _ in range(4):  # 点到的可能是按钮里面的文字，往上找到按钮
            if err != 0 or element is None:
                break
            if _attr(element, "AXRole") == "AXButton":
                if AX.AXUIElementPerformAction(element, "AXPress") != 0:
                    raise LiveError("这个按钮按不下去", "再试一次。")
                return
            element = _attr(element, "AXParent")
        raise LiveError("这个位置上没有能按的按钮", "窗口可能变了，打开流程看看。")

    def type_char(self, ch: str) -> None:
        """打字 = 按计算器上对应的键：不发键盘事件，不抢焦点，你的键盘不受影响。"""
        key = CHAR_KEYS.get(ch) or (ch if ch.isdigit() else None)
        if key is None:
            raise LiveError(f"计算器上没有「{ch}」这个键", "算式里只能有数字、小数点和加减乘除。")
        self.press(key)

    def locate(self, name: str) -> Rect:
        return _rect(self._button(name)) or (0.0, 0.0, 0.0, 0.0)

    def press(self, name: str) -> None:
        if AX.AXUIElementPerformAction(self._button(name), "AXPress") != 0:
            raise LiveError(f"按钮「{name}」按不下去", "再试一次。")

    def read(self) -> tuple[str, Rect | None]:
        texts = _walk(self._win, lambda e: _attr(e, "AXRole") == "AXStaticText" and _attr(e, "AXValue"))
        if not texts:
            return "", None
        last = texts[-1]  # 上面一行是算式，最后一行是结果
        shown = "".join(c for c in str(_attr(last, "AXValue")) if c.isdigit() or c in ".-")
        return shown, _rect(last)

    def close(self) -> None:
        if not self._pid:
            return
        if self._home and self._win is not None:  # 先放回原处，下次打开不会跑到一块已经没了的屏幕上
            AX.AXUIElementSetAttributeValue(self._win, "AXPosition",
                                            AX.AXValueCreate(AX.kAXValueCGPointType, NSPoint(*self._home)))
        subprocess.run(["osascript", "-e", 'tell application "Calculator" to quit'],
                       capture_output=True, timeout=5)
        self._pid, self._win = 0, None
