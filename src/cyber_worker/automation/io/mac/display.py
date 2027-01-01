"""虚拟屏：开一块看不见的屏、抓它的画面流、分给游戏智能体，加屏时保持原来的显示器排列。"""

from __future__ import annotations

import base64
import gc
import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress

import CoreMedia
import cv2
import numpy as np
import objc
import Quartz
import ScreenCaptureKit as SC
from Foundation import NSObject

from cyber_worker.automation import permissions
from cyber_worker.automation.frame_board import FrameBoard
from cyber_worker.automation.frame_share import FrameWriter
from cyber_worker.automation.io import sc_streams
from cyber_worker.automation.live import LiveError, Rect
from cyber_worker.automation.vision.change import Change, ChangeFeed, PixelChanges

BASE = 1920, 1080  # 虚拟屏「看起来」多大：比例跟你的屏幕走，大小不跟分辨率涨（4K 屏也一样大，只是更清楚）


MAX_LONG = 2560  # 带鱼屏最宽到这里


STREAM_SCALE = 1  # 原样传：缩小后全屏放大，字会糊（只在本机传，不缩也不费事）


STREAM_FPS = 25


SHARE_FPS = 60  # 画面分给游戏智能体时：它按 60 帧调的，蛇 0.15 秒一格，帧少了来不及转弯（直播照样只压 25 帧）


FIRST_FRAME_WAIT = 15.0  # 抓屏服务第一次启动可能要好几秒


BGRA = 1111970369  # kCVPixelFormatType_32BGRA


JPEG_QUALITY = 90  # 75 时文字边缘起毛，全屏看得出来


SERIAL = 0x43574C56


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


def dirty_rects(sample) -> list | None:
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


class Frames(NSObject):
    """抓屏服务的回调：每来一帧压成 JPEG，只留最新的。出错也不能抛回系统线程。"""

    def init(self):
        self = objc.super(Frames, self).init()
        self.latest = None
        self.at = 0.0  # 最新这一帧什么时候到的
        self.tap = None  # 另有人要原样的画面（游戏智能体）：每帧交给它一份，见 MacVirtualDisplay.share
        self.changes = None  # 每帧找画面哪里变了（变化检测），见 MacVirtualDisplay._pixel_changes
        self.board = None  # 最新一帧也贴一份给别的进程看（设备外壳转方向时用），见 automation/frame_board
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
                        self.changes(bgr, dirty_rects(sample))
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
                if self.board is not None:
                    self.board.post(self.latest)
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


class WindowShare:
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


SERIALS: set[int] = set()  # 开着的虚拟屏用了哪些序号：几个帮手同时干活时各一块，序号不能重


SERIALS_LOCK = threading.Lock()


VENDOR = 0xC0DE  # 虚拟屏的厂商号：截用户桌面时按它把助手自己的屏排除掉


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
        with SERIALS_LOCK:
            if not self._serial:
                self._serial = next(SERIAL + i for i in range(64) if SERIAL + i not in SERIALS)
                SERIALS.add(self._serial)
            return self._serial

    @staticmethod
    def _make_display(width: int, height: int, serial: int = SERIAL):
        """建一块虚拟屏；系统没建出来就抛错（由 start 重试）。"""
        d = objc.lookUpClass("CGVirtualDisplayDescriptor").alloc().init()
        d.setName_("赛博打工人")
        d.setMaxPixelsWide_(width)
        d.setMaxPixelsHigh_(height)
        d.setSizeInMillimeters_((width * 0.25, height * 0.25))
        d.setVendorID_(VENDOR)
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
                            permissions.how_to_open(permissions.SCREEN) + "。")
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
                            permissions.how_to_open(permissions.SCREEN) + "。")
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
        self._frames = Frames.alloc().init()
        self._frames.changes = self._pixel_changes()
        with suppress(OSError):  # 贴不了只是外壳转方向时没有旧画面
            self._frames.board = FrameBoard(self._id)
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
        """把这个窗口的画面原样分给别的进程：返回共享内存的名字（automation/frame_share.FrameReader 读）。"""
        self.unshare()
        writer = FrameWriter(int(rect[2]) + 64, int(rect[3]) + 64)  # 留点余量：窗口稍微变大也放得下
        self._share = WindowShare(writer, self._bounds, rect)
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
        if self._frames is not None and self._frames.board is not None:
            board, self._frames.board = self._frames.board, None
            board.close()
        gone = self._id
        others = {d: xy for d, xy in display_origins().items() if d != gone} if gone else {}
        self._id = 0
        self._display = None  # 放掉引用，虚拟屏就没了；进程崩溃时也一样
        with SERIALS_LOCK:
            SERIALS.discard(self._serial)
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
