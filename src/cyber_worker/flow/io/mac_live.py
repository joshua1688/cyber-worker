"""macOS 的直播：私有 CGVirtualDisplay 建虚拟屏，ScreenCaptureKit 抓画面，AX 操作计算器。

不用 CGDisplayCreateImage / CGWindowListCreateImage：实测它们会突然变成一次卡 5～30 秒（主屏也一样）。

CGVirtualDisplay 没有官方文档，系统升级可能失效，所以出错都变成 LiveError，让页面说清楚。
操作计算器只读控件树、按控件：不动鼠标键盘，不抢前台，也不改它的任何设定。
"""

from __future__ import annotations

import base64
import gc
import json
import os
import plistlib
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path

import CoreMedia
import cv2
import HIServices as AX
import numpy as np
import objc
import Quartz
import ScreenCaptureKit as SC
from AppKit import NSApplicationActivateIgnoringOtherApps, NSRunningApplication
from Foundation import NSObject, NSPoint, NSSize

from cyber_worker.flow.frame_share import FrameWriter
from cyber_worker.flow.io.base import WindowGeometry
from cyber_worker.flow.io.mac_post import Gesture
from cyber_worker.flow.live import NOT_FOUND, TOGGLE_OFF, TOGGLE_ON, LiveError, Rect
from cyber_worker.flow.locator.text import normalize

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


class _Frames(NSObject):
    """抓屏服务的回调：每来一帧压成 JPEG，只留最新的。出错也不能抛回系统线程。"""

    def init(self):
        self = objc.super(_Frames, self).init()
        self.latest = None
        self.at = 0.0  # 最新这一帧什么时候到的
        self.tap = None  # 另有人要原样的画面（游戏智能体）：每帧交给它一份，见 MacVirtualDisplay.share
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
        self._stream = SC.SCStream.alloc().initWithFilter_configuration_delegate_(
            SC.SCContentFilter.alloc().initWithDisplay_excludingWindows_(screens[0], []), config, None)
        added, error = self._stream.addStreamOutput_type_sampleHandlerQueue_error_(
            self._frames, SC.SCStreamOutputTypeScreen, None, None)
        if not added:
            raise LiveError("抓屏服务启动失败", f"系统返回：{error}")
        self._stream.startCaptureWithCompletionHandler_(lambda _error: None)
        if not self._frames.first.wait(FIRST_FRAME_WAIT):  # 等真的有画面，免得开头的操作看不到
            raise LiveError("等了很久也没有收到虚拟屏的画面", "确认屏幕录制权限开着，再试一次。")

    def frame(self) -> bytes | None:
        return self._frames.latest if self._frames is not None else None

    def frame_at(self) -> float:
        return self._frames.at if self._frames is not None else 0.0

    def crop(self, x: float, y: float, w: float, h: float) -> np.ndarray | None:
        """从直播用的画面流里把屏幕上这一块裁出来（全局坐标，点）。没有画面、不在这块屏上就返回 None。"""
        data = self.frame()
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


def _attr(element, name):
    err, value = AX.AXUIElementCopyAttributeValue(element, name, None)
    return value if err == 0 else None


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


def _read_tree(element, budget, out, urgent=False, depth=0) -> None:
    """按屏幕顺序收集能给模型看的控件：（控件, 角色, 是不是在弹窗里）。"""
    if depth > MAX_DEPTH or not budget.take():
        return
    AX.AXUIElementSetMessagingTimeout(element, AX_TIMEOUT)
    role = _attr(element, "AXRole")
    urgent = urgent or role in _SHEETS or (role == "AXWindow" and _attr(element, "AXSubrole") in _DIALOGS)
    if role in _ROLES:
        out.append((element, role, urgent))
    if role == "AXMenuItem" and not _attr(element, "AXSelected"):  # 没展开的子菜单：屏幕上没有
        return
    if role == "AXColumn":  # 表格按行列过一遍了，按列再列一遍是重复的，表一大就把别的内容挤出去
        return
    for child in _attr(element, "AXChildren") or []:
        _read_tree(child, budget, out, urgent, depth + 1)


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
    pos, size = _attr(element, "AXPosition"), _attr(element, "AXSize")
    if pos is None or size is None:
        return None
    ok1, p = AX.AXValueGetValue(pos, AX.kAXValueCGPointType, None)
    ok2, s = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)
    return (p.x, p.y, s.width, s.height) if ok1 and ok2 else None


# 程序由用户这句话决定，电脑上有的都能开（_bundle_of 按显示名找）。这里只放平时的叫法；碰了会出大事的程序不开
APP_NAMES = {"记事本": "TextEdit", "字典": "Dictionary", "词典": "Dictionary", "电报": "Telegram", "tg": "Telegram",
             "谷歌浏览器": "Google Chrome", "chrome": "Google Chrome", "浏览器": "Google Chrome"}
NEVER_OPEN = {"com.apple.Terminal", "com.googlecode.iterm2", "com.apple.systempreferences", "com.apple.keychainaccess",
              "com.apple.finder", "com.apple.ScriptEditor2"}
_ROLES = {"AXButton": "", "AXLink": "", "AXCheckBox": "", "AXRadioButton": "", "AXPopUpButton": "", "AXMenuButton": "",
          "AXMenuItem": "",
          "AXStaticText": "", "AXTextField": "输入框", "AXTextArea": "输入框", "AXSearchField": "输入框", "AXComboBox": "输入框"}
_INPUTS = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
BROWSER, BROWSER_NAME = "com.apple.Safari", "Safari"  # 打开网址用它：它的网页内容读得到控件（Chrome 不改启动设定读不到）
GOTO_WAIT = 6.0  # 打开网址后最多等这么久看网页开始变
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


class MacApp:
    """模型操作的程序（辅助功能）：读控件、按控件、给输入框写字，不动鼠标键盘，也不改程序的设定。"""

    def __init__(self, capture) -> None:
        self._capture = capture  # ScreenIO.capture：截窗口自己的画面
        self._opened: list[dict] = []  # 这次任务自己开的程序，收尾时只关这些
        self._launched: set[str] = set()  # 这次任务自己启动过的程序（包括窗口没出来的）
        self._started: dict[str, set[int]] = {}  # 自己启动的程序 → 见过的进程号：没接上窗口的按进程号关，不碰你开的
        self._now: dict = {}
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

    def open(self, target: str) -> None:
        if "://" in target or target.startswith("www."):
            self._goto(target if "://" in target else f"https://{target}")
            return
        if not AX.AXIsProcessTrusted():
            raise LiveError("没有辅助功能权限", "到 系统设置 › 隐私与安全性 › 辅助功能 里打开终端的权限，然后重启工作室。")
        raw = target.strip().removesuffix(".app")
        bundle = _bundle_of(APP_NAMES.get(raw.casefold(), raw))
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
        if not mine_already and NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle):
            raise LiveError(f"{target}已经开着了，可能是用户自己在用的，我不碰它")
        self._launched.add(bundle)
        subprocess.run(["open", "-g", "-b", bundle], capture_output=True)
        started = time.monotonic()
        deadline = started + OPEN_WAIT
        relaunched = False
        while time.monotonic() < deadline:
            apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
            if not relaunched and time.monotonic() - started > RELAUNCH_AFTER:
                # 后台启动偶尔起来一个没窗口的（系统日志：没有可恢复的窗口），之后再说「打开」、reopen 都不理；
                # 是这次自己开的，关掉在后台再开一次就有了（实测 0.05 秒出窗口，不抢焦点）
                relaunched = True
                if apps and not self._has_window(int(apps[0].processIdentifier()), bundle):
                    for a in apps:
                        a.terminate()
                    gone = time.monotonic() + QUIT_WAIT
                    while NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle) and time.monotonic() < gone:
                        time.sleep(0.1)
                    for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle):  # 退得慢：强制退，
                        a.forceTerminate()  # 不然「打开」会交给正在退的那个，被吞掉（实测）
                    time.sleep(0.3)
                subprocess.run(["open", "-g", "-b", bundle], capture_output=True)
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
        mine = next((m for m in self._opened if m["bundle"] == BROWSER), None)
        if mine is None:
            self.open(BROWSER_NAME)
        elif mine is not self._now:
            self._use(mine)
        before = self._looks()
        url = urllib.parse.quote(url, safe=URL_SAFE)  # 搜索词里的中文、空格要转码，不然系统不当它是网址
        done = subprocess.run(["open", "-g", "-b", BROWSER, url], capture_output=True, text=True)
        if done.returncode != 0:
            raise LiveError(f"这个网址打不开：{(done.stderr or '').strip()[:80] or url}")
        deadline = time.monotonic() + GOTO_WAIT
        while time.monotonic() < deadline and not self._changed(before):  # 新标签页出来、网页开始加载
            pass
        self._input, self._unsure = None, None

    def _web(self) -> bool:
        return self._now.get("bundle") == BROWSER

    def _use(self, mine: dict) -> None:
        self._screen_at = None
        self._now, self._pid, self._win, self._text_doc = mine, mine["pid"], mine["win"], mine["text_doc"]
        self._input, self._seen = None, {}
        self._unsure, self._wanted = None, ""
        self._only(mine)

    def _only(self, mine: dict) -> None:
        """虚拟屏上只露出正在用的程序：这次（或留着的屏上上一件事）开过的别的程序先藏起来，不关，切回去再露出来。
        不藏的话新开的窗口叠在旧窗口上（计算器盖在贪吃蛇上）。藏、露都不会把程序换到前台。"""
        for other in self._opened:
            if other is not mine and not _ended(other["app"]):
                other["app"].hide()
        mine["app"].unhide()  # 不先问藏没藏：isHidden 在工作室进程里不更新（没有主线程的消息循环）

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

    def _read(self) -> list[tuple]:
        budget = _Budget()
        out: list[tuple] = []
        for window in self._windows():
            _read_tree(window, budget, out)
        self._complete = not budget.cut
        return out

    def _matches(self, element, role: str) -> bool:
        return normalize(self._wanted) in normalize(_text_of(element, INPUT_CHARS if role in _INPUTS else LABEL_CHARS))

    def elements(self) -> list[tuple[str, str]]:
        """给模型看的控件。放不下时：正在输入的和 find 找到的最优先，然后弹窗里的、能操作的、普通文字；显示时还按屏幕顺序。"""
        if self._win is None or self._gone():  # 没有在用的程序（或刚被关掉）：画面是空的，要用就重新打开
            return []
        self._keep_on_screen()
        found = self._read()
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
        return out

    def groups(self) -> dict[str, int]:
        """编号 → 第几组：同一条帖子、同一行里的字和按钮是一组。模型才分得清「评论」按钮是谁那条的。"""
        return dict(self._groups)

    def screen_note(self) -> str:
        """当前画面没列全时要告诉模型：不说的话，它会以为没有。"""
        notes = [note] if (note := self.focus_note()) else []
        if self._hidden:
            notes.append(f"还有约 {self._hidden} 项没列出，要找什么用 find")
        if not self._complete:
            notes.append("这个程序控件太多或没响应，没读完，列出的可能不全")
        return "；".join(notes)

    def find(self, text: str) -> int:
        """按字找控件（不模糊）：找到的下一次排在当前画面最前面。返回找到几个。"""
        self._wanted = text
        count = sum(self._matches(element, role) for element, role, _ in self._read()) if normalize(text) else 0
        if not count:
            self._wanted = ""
        return count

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

    def _changed(self, before: _Look) -> bool:
        for _ in range(AX_POLLS):
            time.sleep(AX_POLL)
            if differs(before, self._looks()):
                return True
        return False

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
        deadline = time.monotonic() + READ_BACK_WAIT
        while True:
            value = _attr(self._input, "AXValue")
            if not isinstance(value, str) or normalize(text) in normalize(value):
                return None
            if time.monotonic() > deadline:
                return " ".join(value.split())[:LABEL_CHARS]
            time.sleep(0.05)

    def type_char(self, ch: str) -> None:
        self._unsure = None
        if self._input is None:  # 没点过输入框：窗口里只有一个就用它
            inputs = _walk(self._win, lambda e: _attr(e, "AXRole") in _INPUTS)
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
        value = _attr(self._input, "AXValue")
        kept = "" if self._fresh or not isinstance(value, str) else value  # 点进去后第一个字替换旧内容（字典会留着上次查的词）
        self._fresh = False
        err = AX.AXUIElementSetAttributeValue(self._input, "AXValue", f"{kept}{ch}")
        if err != 0:
            raise LiveError("这个输入框写不进去")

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

    def scroll(self, direction: str, amount: int = 5, ref: str | None = None) -> None:
        """后台窗口不理滚轮，翻页键却能收到：先翻一屏，不行再滚轮；都不行就记下，模型再要才到前台。"""
        dy = {"up": amount, "down": -amount}.get(direction, 0)
        dx = {"left": amount, "right": -amount}.get(direction, 0)

        def wheel() -> None:
            self.scroll_at(*self._center(ref), dy, dx)

        again = self._unsure == f"滚动 {direction}"
        self._unsure = None
        if ref:
            self._focus_on(ref)
        if again:  # 模型看过画面还要滚：可能真的只有到前台才行
            self._while_front(wheel)
            return
        before = self._looks()
        key = PAGE_KEYS.get(direction)
        if key:
            self._post_key(key)
            if self._changed(before):
                return
        wheel()
        if not self._changed(before):  # 也可能已经到头了
            self._unsure = f"滚动 {direction}"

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

    def _post_key(self, key: str) -> None:
        code, flags = key_event(key)
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventPostToPid(self._pid, event)
            time.sleep(0.02)

    def scroll_at(self, x: float, y: float, dy: int, dx: int = 0) -> None:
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
                g.prime((x, y))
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
        mine["app"].unhide()  # 藏起来的先露出来，才放得回原处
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
            if mine["bundle"] == BROWSER:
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
