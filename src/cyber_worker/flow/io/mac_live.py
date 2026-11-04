"""macOS 的直播：私有 CGVirtualDisplay 建虚拟屏，ScreenCaptureKit 抓画面，AX 操作计算器。

不用 CGDisplayCreateImage / CGWindowListCreateImage：实测它们会突然变成一次卡 5～30 秒（主屏也一样）。

CGVirtualDisplay 没有官方文档，系统升级可能失效，所以出错都变成 LiveError，让页面说清楚。
操作计算器只读控件树、按控件：不动鼠标键盘，不抢前台，也不改它的任何设定。
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import threading
import time

import CoreMedia
import cv2
import HIServices as AX
import numpy as np
import objc
import Quartz
import ScreenCaptureKit as SC
from AppKit import NSRunningApplication
from Foundation import NSObject, NSPoint

from cyber_worker.flow.io.base import WindowGeometry
from cyber_worker.flow.live import LiveError, Rect

WIDTH, HEIGHT = 1920, 1080
STREAM_WIDTH, STREAM_HEIGHT = 1280, 720  # 网页上的直播窗没这么大，缩一下省流量
STREAM_FPS = 25
FIRST_FRAME_WAIT = 15.0  # 抓屏服务第一次启动可能要好几秒
BGRA = 1111970369  # kCVPixelFormatType_32BGRA
JPEG_QUALITY = 75
OPEN_WAIT = 8.0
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
                ok, jpeg = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
            finally:
                Quartz.CVPixelBufferUnlockBaseAddress(pixels, 1)
            if ok:
                self.latest = jpeg.tobytes()
                self.first.set()
        except Exception:  # noqa: BLE001, S110 —— 丢一帧没关系
            pass


class MacVirtualDisplay:
    def __init__(self) -> None:
        self._display = None
        self._id = 0
        self._stream = None
        self._frames = None

    def start(self) -> Rect:
        if not Quartz.CGPreflightScreenCaptureAccess():
            raise LiveError("没有屏幕录制权限，看不到虚拟屏的画面",
                            "到 系统设置 › 隐私与安全性 › 屏幕录制 里打开终端的权限，然后重启工作室。")
        try:
            d = objc.lookUpClass("CGVirtualDisplayDescriptor").alloc().init()
            d.setName_("赛博打工人")
            d.setMaxPixelsWide_(WIDTH)
            d.setMaxPixelsHigh_(HEIGHT)
            d.setSizeInMillimeters_((WIDTH * 0.25, HEIGHT * 0.25))
            d.setVendorID_(0xC0DE)
            d.setProductID_(1)
            d.setSerialNum_(SERIAL)
            display = objc.lookUpClass("CGVirtualDisplay").alloc().initWithDescriptor_(d)
            settings = objc.lookUpClass("CGVirtualDisplaySettings").alloc().init()
            settings.setHiDPI_(0)
            settings.setModes_([objc.lookUpClass("CGVirtualDisplayMode").alloc()
                                .initWithWidth_height_refreshRate_(WIDTH, HEIGHT, 60)])
            if display is None or not display.applySettings_(settings) or not display.displayID():
                raise RuntimeError("系统没有建出虚拟屏")
        except Exception as e:
            raise LiveError("这个系统版本建不了虚拟屏", f"系统返回：{e}") from e
        self._display, self._id = display, int(display.displayID())
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:  # 系统要一会儿才把它排进显示器列表
            if self._id in Quartz.CGGetActiveDisplayList(32, None, None)[1]:
                break
            time.sleep(0.05)
        else:
            self.stop()
            raise LiveError("虚拟屏建好了，但系统没有启用它", "再试一次；还不行就重启工作室。")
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
        config.setWidth_(STREAM_WIDTH)
        config.setHeight_(STREAM_HEIGHT)
        config.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, STREAM_FPS))
        config.setPixelFormat_(BGRA)
        config.setShowsCursor_(False)  # 真实鼠标不属于这块屏；Agent 的光标由页面画
        config.setQueueDepth_(3)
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

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stopped = threading.Event()
            stream.stopCaptureWithCompletionHandler_(lambda _error: stopped.set())
            stopped.wait(3)
        self._id = 0
        self._display = None  # 放掉引用，虚拟屏就没了；进程崩溃时也一样


def _attr(element, name):
    err, value = AX.AXUIElementCopyAttributeValue(element, name, None)
    return value if err == 0 else None


def _walk(element, want, depth=0, out=None):
    out = [] if out is None else out
    if depth > 25:
        return out
    if want(element):
        out.append(element)
    for child in _attr(element, "AXChildren") or []:
        _walk(child, want, depth + 1, out)
    return out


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
          "AXStaticText": "", "AXTextField": "输入框", "AXTextArea": "输入框", "AXSearchField": "输入框", "AXComboBox": "输入框"}
_INPUTS = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
_KEYS = {"enter": 36, "return": 36, "回车": 36, "tab": 48, "escape": 53, "esc": 53}
MAX_ELEMENTS = 80  # 只给模型看这么多，够用又省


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
    return got.stdout.strip() if got.returncode == 0 else ""


def _text_of(element) -> str:
    for name in ("AXValue", "AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp"):
        value = _attr(element, name)
        if isinstance(value, str) and value.strip():
            return value.strip()[:60]
    return ""


class MacApp:
    """模型操作的程序（辅助功能）：读控件、按控件、给输入框写字，不动鼠标键盘，也不改程序的设定。"""

    def __init__(self, capture) -> None:
        self._capture = capture  # ScreenIO.capture：截窗口自己的画面
        self._opened: list[dict] = []  # 这次任务自己开的程序，收尾时只关这些
        self._now: dict = {}
        self._pid = 0
        self._win = None
        self._seen: dict[str, object] = {}
        self._input = None
        self._text_doc = False

    def open(self, target: str) -> None:
        if "://" in target or target.startswith("www."):
            raise LiveError("这一版还不能打开网页，只能操作电脑上的程序")
        if not AX.AXIsProcessTrusted():
            raise LiveError("没有辅助功能权限", "到 系统设置 › 隐私与安全性 › 辅助功能 里打开终端的权限，然后重启工作室。")
        raw = target.strip().removesuffix(".app")
        bundle = _bundle_of(APP_NAMES.get(raw.casefold(), raw))
        if not bundle:
            raise LiveError(f"这台电脑上没找到「{target}」这个程序")
        if bundle in NEVER_OPEN:
            raise LiveError(f"「{target}」不能交给助手操作，碰错了后果太大")
        for mine in self._opened:  # 这次任务自己开过的，切回去就行
            if mine["bundle"] == bundle:
                self._use(mine)
                return
        if NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle):
            raise LiveError(f"{target}已经开着了，可能是用户自己在用的，我不碰它")
        subprocess.run(["open", "-g", "-b", bundle], capture_output=True)
        deadline = time.monotonic() + OPEN_WAIT
        nudged = False
        while time.monotonic() < deadline:
            if not nudged and time.monotonic() > deadline - OPEN_WAIT / 2:  # 有的程序启动后不开窗口，再说一次「打开」它才开
                nudged = True
                subprocess.run(["open", "-g", "-b", bundle], capture_output=True)
            apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
            if apps:
                self._pid, self._text_doc = int(apps[0].processIdentifier()), bundle == "com.apple.TextEdit"
                if self._text_doc and not self._document():  # 第一次打开可能只弹「打开文件」，要一个空白文档
                    subprocess.run(["osascript", "-e", 'tell application id "com.apple.TextEdit" to make new document'],
                                   capture_output=True, timeout=5)
                self._win = self._document()
                if self._win is not None:
                    self._use({"bundle": bundle, "app": apps[0], "pid": self._pid, "win": self._win,
                               "text_doc": self._text_doc, "home": None})
                    self._opened.append(self._now)
                    return
            time.sleep(0.1)
        raise LiveError(f"{target}打开了，但没有出现窗口")

    def _use(self, mine: dict) -> None:
        self._now, self._pid, self._win, self._text_doc = mine, mine["pid"], mine["win"], mine["text_doc"]
        self._input, self._seen = None, {}

    def _document(self):
        windows = _attr(AX.AXUIElementCreateApplication(self._pid), "AXWindows") or []
        if self._text_doc:
            return next((w for w in windows if _walk(w, lambda e: _attr(e, "AXRole") == "AXTextArea")), None)
        return windows[0] if windows else None

    def move_to(self, x: float, y: float) -> Rect:
        home = _rect(self._win)
        if home and self._now.get("home") is None:
            self._now["home"] = (home[0], home[1])
        AX.AXUIElementSetAttributeValue(self._win, "AXPosition", AX.AXValueCreate(AX.kAXValueCGPointType, NSPoint(x, y)))
        time.sleep(0.3)
        rect = _rect(self._win)
        if rect is None or abs(rect[0] - x) > 2:
            raise LiveError("窗口搬不到虚拟屏上")
        return rect

    def elements(self) -> list[tuple[str, str]]:
        self._seen = {}
        out = []
        for e in _walk(self._win, lambda e: _attr(e, "AXRole") in _ROLES):
            role, text = _attr(e, "AXRole"), _text_of(e)
            if not text and role not in _INPUTS:
                continue
            ref = f"e{len(out) + 1}"
            self._seen[ref] = e
            if role in _INPUTS:  # 点中输入框界面不会变：写明白，不然模型以为没点上
                text = f"{_ROLES[role]}{'（已选中）' if e == self._input else ''}：{text}"
            out.append((ref, text))
            if len(out) >= MAX_ELEMENTS:
                break
        return out

    def _element(self, ref: str):
        element = self._seen.get(ref)
        if element is None:
            raise LiveError(f"画面上没有 {ref} 了，界面可能变了")
        return element

    def rect(self, ref: str) -> Rect | None:
        return _rect(self._seen[ref]) if ref in self._seen else None

    def click(self, ref: str) -> None:
        element = self._element(ref)
        if _attr(element, "AXRole") in _INPUTS:
            AX.AXUIElementSetAttributeValue(element, "AXFocused", True)
            self._input = element
            return
        for _ in range(3):  # 点到的可能是按钮里的字，往上找能按的
            if AX.AXUIElementPerformAction(element, "AXPress") == 0:
                return
            element = _attr(element, "AXParent")
            if element is None:
                break
        raise LiveError("这个东西按不下去")

    def _cg_window(self) -> dict:
        for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID):
            if w.get("kCGWindowOwnerPID") == self._pid and w.get("kCGWindowLayer") == 0:
                return w
        raise LiveError("找不到这个程序的窗口")

    def app_name(self) -> str:
        return str(self._cg_window()["kCGWindowOwnerName"])

    def geometry(self) -> WindowGeometry:
        x, y, w, h = _rect(self._win)
        geo = WindowGeometry(x, y, w, h, scale=1.0, handle=int(self._cg_window()["kCGWindowNumber"]))
        return WindowGeometry(x, y, w, h, scale=self._capture(geo).shape[1] / w, handle=geo.handle)

    def capture(self) -> np.ndarray:
        x, y, w, h = _rect(self._win)
        return self._capture(WindowGeometry(x, y, w, h, scale=1.0, handle=int(self._cg_window()["kCGWindowNumber"])))

    def press_at(self, x: float, y: float) -> None:
        """回放：按这个位置上的东西（输入框就是点进去）。"""
        err, element = AX.AXUIElementCopyElementAtPosition(AX.AXUIElementCreateApplication(self._pid), x, y, None)
        for _ in range(5):
            if err != 0 or element is None:
                break
            role = _attr(element, "AXRole")
            if role in _INPUTS:
                AX.AXUIElementSetAttributeValue(element, "AXFocused", True)
                self._input = element
                return
            if AX.AXUIElementPerformAction(element, "AXPress") == 0:
                return
            element = _attr(element, "AXParent")
        raise LiveError("这个位置上没有能按的东西，窗口可能变了")

    def _press_key_button(self, ch: str) -> None:
        """没有输入框的程序（计算器）：打字 = 按上面对应的键。"""
        key = CHAR_KEYS.get(ch) or ch
        wanted = NAMES.get(key, (key,))
        found = _walk(self._win, lambda e: _attr(e, "AXRole") == "AXButton"
                      and (_attr(e, "AXDescription") in wanted or _attr(e, "AXTitle") in wanted))
        if not found:
            raise LiveError(f"这个窗口没有能输入的地方，也没有「{ch}」这个键")
        if AX.AXUIElementPerformAction(found[0], "AXPress") != 0:
            raise LiveError(f"「{ch}」这个键按不下去")

    def type_char(self, ch: str) -> None:
        if self._input is None:  # 没点过输入框：窗口里只有一个就用它
            inputs = _walk(self._win, lambda e: _attr(e, "AXRole") in _INPUTS)
            if not inputs:
                self._press_key_button(ch)
                return
            if len(inputs) != 1:
                raise LiveError("有几个输入框，先点要输入的那个")
            self._input = inputs[0]
        value = _attr(self._input, "AXValue")
        err = AX.AXUIElementSetAttributeValue(self._input, "AXValue", f"{value if isinstance(value, str) else ''}{ch}")
        if err != 0:
            raise LiveError("这个输入框写不进去")

    def press_key(self, key: str) -> None:
        confirm = self._input is not None and key.casefold() in {"enter", "return", "回车"}
        if confirm and AX.AXUIElementPerformAction(self._input, "AXConfirm") == 0:
            return
        code = _KEYS.get(key.casefold())
        if code is None:
            raise LiveError(f"这一版还不会按 {key}")
        for down in (True, False):  # 只发给这个程序，不进你正在用的窗口
            Quartz.CGEventPostToPid(self._pid, Quartz.CGEventCreateKeyboardEvent(None, code, down))

    def scroll(self, direction: str) -> None:
        raise LiveError("这一版还不会滚动")

    def close(self) -> None:
        for mine in self._opened:
            if mine["home"]:  # 放回原处，下次打开不会跑到一块已经没了的屏幕上
                AX.AXUIElementSetAttributeValue(mine["win"], "AXPosition",
                                                AX.AXValueCreate(AX.kAXValueCGPointType, NSPoint(*mine["home"])))
            if mine["text_doc"]:  # 这次的草稿不留
                subprocess.run(["osascript", "-e", 'tell application id "com.apple.TextEdit" to quit saving no'],
                               capture_output=True, timeout=5)
            else:
                mine["app"].terminate()  # 只关这次自己打开的
        self._opened, self._now, self._pid, self._win = [], {}, 0, None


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

    def geometry(self) -> WindowGeometry:
        x, y, w, h = _rect(self._win)
        geo = WindowGeometry(x, y, w, h, scale=1.0, handle=int(self._cg_window()["kCGWindowNumber"]))
        return WindowGeometry(x, y, w, h, scale=self._capture(geo).shape[1] / w, handle=geo.handle)

    def capture(self) -> np.ndarray:
        x, y, w, h = _rect(self._win)
        return self._capture(WindowGeometry(x, y, w, h, scale=1.0, handle=int(self._cg_window()["kCGWindowNumber"])))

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
