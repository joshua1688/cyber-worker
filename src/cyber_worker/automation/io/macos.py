"""macOS：screencapture 截图、osascript 定位窗口，鼠标键盘走 pynput。

需要在「系统设置 → 隐私与安全性」中给终端（或 Python）授予：屏幕录制、辅助功能、输入监控。
"""

from __future__ import annotations

import re
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterable
from pathlib import Path

import numpy as np

from cyber_worker.automation import permissions
from cyber_worker.automation.io.base import CalibrationError, WindowGeometry, WindowInfo, pick_window
from cyber_worker.automation.io.pynput_input import PynputInput
from cyber_worker.automation.schema import Window
from cyber_worker.automation.screenshot.storage import read_image

# 进程名和标题直接拼进 AppleScript，只允许安全字符，防止脚本注入
_APP_NAME = re.compile(r"^[\w .\-]+$")
_TITLE = re.compile(r'^[^"\\]+$')


# osascript 的错误码（提示文字随系统语言变，只能认码）
_NO_PERMISSION = {"-1743", "-25211"}  # 没给「辅助功能」/「自动化」权限
_NOT_FOUND = {"-600", "-1719", "-1728", "-10810"}  # 程序没开、没有这个窗口


def _osascript(workflow: str, what: str | None = None) -> str:
    """跑一段 AppleScript。失败时抛 CalibrationError，说清楚怎么办；what 是要找的窗口（给人看的说法）。"""
    result = subprocess.run(["osascript", "-e", workflow], capture_output=True, text=True, timeout=10)
    if result.returncode != 0:
        err = result.stderr.strip()
        m = re.search(r"\((-?\d+)\)\s*$", err)
        code = m.group(1) if m else None
        if code in _NO_PERMISSION:
            raise CalibrationError(f"没有控制窗口的权限：{permissions.how_to_open(permissions.CONTROL)}")
        if code in _NOT_FOUND and what:
            raise CalibrationError(f"找不到 {what} 的窗口，请先打开它")
        raise CalibrationError(f"操作窗口时出错（{err or '没有输出'}）：把要操作的程序打开，再试一次")
    return result.stdout.strip()


def _what(window: Window) -> str:
    return f"{window.app}（标题含「{window.title}」）" if window.title else window.app


def _windows_of(window: Window) -> list[tuple[int, str, float, float]]:
    """这个程序的窗口：(序号, 标题, 宽, 高)，最前面的在前（AppleScript 里 window 1 就是最前面的）。"""
    out = _osascript(
        f'tell application "System Events" to tell process "{window.app}"\n'
        '  set out to ""\n'
        '  set i to 0\n'
        '  repeat with w in windows\n'
        '    set i to i + 1\n'
        '    try\n'
        '      set {ww, hh} to size of w\n'
        '      set out to out & i & tab & (name of w) & tab & ww & tab & hh & linefeed\n'
        '    end try\n'
        '  end repeat\n'
        '  return out\n'
        'end tell',
        _what(window),
    )
    return parse_windows(out)


def parse_windows(out: str) -> list[tuple[int, str, float, float]]:
    found = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 4:
            title = parts[1] if parts[1] != "missing value" else ""
            found.append((int(parts[0]), title, float(parts[2]), float(parts[3])))
    return found


def _target(window: Window, avoid: Iterable[str]) -> str:
    """AppleScript 里指这个窗口的写法。记了标题按标题找（最前面那个）；没记标题时同一个程序可能开着好几个窗口，
    只拿最前面的会拿错（聊天窗口在最前时，主窗口被当成聊天窗口、还被缩成主窗口的尺寸）：
    和 Windows 一样避开工作流里其他窗口的标题，挑尺寸最接近录制时的（pick_window）。"""
    if window.title:
        return f'(first window whose name contains "{window.title}")'
    index = pick_window(_windows_of(window), (window.width, window.height), avoid)
    return f"window {index or 1}"


# 修饰键的标志位（CGEventFlags）。系统里对调了 Ctrl / Command 时，这里读到的是对调后的键，和监听到的一致
_FLAG_BITS = {"ctrl": 1 << 18, "shift": 1 << 17, "alt": 1 << 19, "cmd": 1 << 20}


def held_from_flags(flags: int) -> set[str]:
    """此刻按着的修饰键。用快捷键（⌥R）开始录制时 Option 还按着，监听没看到它按下：
    不问一下，自动重复的 R 会被录成「输入 ®」。"""
    return {name for name, bit in _FLAG_BITS.items() if flags & bit}


_names: dict[int, str] = {}


def window_number(infos, app: str | None, geo: WindowGeometry) -> int:
    """在 Quartz 的窗口列表里找 geo 这个窗口的编号（截它自己的画面用）：普通层级、位置大小对得上
    （差 1 点以内），给了 app 就还要是这个程序的；露在屏幕上的优先。找不到返回 0。"""
    best = 0
    for w in infos:
        b = w.get("kCGWindowBounds") or {}
        if w.get("kCGWindowLayer", 1) != 0 or not all(
                abs(b.get(k, -9) - v) <= 1 for k, v in (("X", geo.x), ("Y", geo.y), ("Width", geo.width),
                                                        ("Height", geo.height))):
            continue
        owner = w.get("kCGWindowOwnerName") or ""
        if app and app.lower() not in {_process_name(w.get("kCGWindowOwnerPID"), owner).lower(), owner.lower()}:
            continue
        if w.get("kCGWindowIsOnscreen"):
            return int(w["kCGWindowNumber"])
        best = best or int(w["kCGWindowNumber"])
    return best


def usable_shot(img: np.ndarray | None, geo: WindowGeometry) -> bool:
    """按窗口截到的图能不能用：宽高比和窗口一样（差 2% 以内），也不是一片黑。"""
    if img is None or not img.size or geo.width <= 0 or geo.height <= 0:
        return False
    h, w = img.shape[:2]
    return abs(w / h - geo.width / geo.height) <= 0.02 * geo.width / geo.height and int(img.max()) > 10


def _process_name(pid: int | None, shown: str) -> str:
    """屏幕窗口列表给的是本地化的程序名（中文系统上 TextEdit 叫「文本编辑」、Finder 叫「访达」），
    而新建工作流、找窗口用的是 System Events 的进程名（TextEdit）。对不上的话录制时每个事件都被当成
    「别的程序」丢掉，一步都录不到。按进程号换成可执行文件名，和 System Events 的一致（实测 TextEdit、
    Finder、Terminal、预览、系统设置都对得上）。"""
    if pid is None:
        return shown
    if pid not in _names:
        from AppKit import NSRunningApplication

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        url = app.executableURL() if app is not None else None
        _names[pid] = str(url.lastPathComponent()) if url is not None else shown
    return _names[pid]


def _check_names(window: Window) -> None:
    if not _APP_NAME.match(window.app):
        raise CalibrationError(f"程序名「{window.app}」里有特殊字符，没法控制它的窗口")
    if window.title and not _TITLE.match(window.title):
        raise CalibrationError(f"窗口标题「{window.title}」里有引号或反斜杠，没法按标题找它："
                               "在「工作流设置」里把窗口标题里的这些字符删掉")


def ime_from_defaults(text: str) -> bool:
    """`defaults read com.apple.HIToolbox AppleSelectedInputSources` 的输出 → 当前是不是输入法（不是英文键盘）。

    能看出用的是 ABC 这类键盘布局，还是豆包 / 搜狗 / 系统拼音这类输入法；看不出输入法内部按 Shift 切的中英文
    （实测豆包切英文，系统里记的还是拼音），所以开着输入法一律当成在打拼音。"""
    kinds = re.findall(r'InputSourceKind = "?([^";]+)"?;', text)
    return any(k == "Input Mode" or (k.endswith("Input Method") and not k.startswith("Non")) for k in kinds)


class _ImeWatch:
    """当前输入法。在程序里直接问系统（TIS）只会拿到程序启动时的那个，之后切换看不到；
    所以读系统偏好里记的当前输入法（一次十几毫秒）。按键回调里不能等：拿缓存的，过期了在后台读新的。"""

    STALE = 0.3

    def __init__(self, read=None) -> None:
        self._read = read or self._defaults
        self._value: bool | None = None
        self._at = 0.0
        self._busy = False
        self._lock = threading.Lock()

    @staticmethod
    def _defaults() -> bool:
        out = subprocess.run(["defaults", "read", "com.apple.HIToolbox", "AppleSelectedInputSources"],
                             capture_output=True, text=True, timeout=2).stdout
        return ime_from_defaults(out)

    def _refresh(self) -> None:
        try:
            value = self._read()
        except Exception:  # noqa: BLE001 —— 读不出来就当没开，别让录制出错
            value = False
        with self._lock:
            self._value, self._at, self._busy = value, time.monotonic(), False

    def active(self) -> bool:
        with self._lock:
            first = self._value is None
            stale = time.monotonic() - self._at > self.STALE
            start = stale and not self._busy and not first
            if start:
                self._busy = True
        if first:  # 头一回：等它读完，第一个字就要判断对
            self._refresh()
        elif start:
            threading.Thread(target=self._refresh, daemon=True).start()
        return bool(self._value)


PASTE_GAP = 0.1  # 秒；人打字的中位间隔是 0.12 秒，大多数字不用等；比这更快会把下一个字粘两遍


class _Clipboard:
    """打字借用剪贴板：第一次借时把原来的内容（文字、图片、文件……每一种格式）存下来，
    打完停一会儿（RESTORE_AFTER）再放回去。不能每个字打完就还：目标程序收到 ⌘V 后才去读剪贴板，
    还早了它读到的就是你原来的内容。"""

    RESTORE_AFTER = 0.8

    def __init__(self, pasteboard=None) -> None:
        self._pb = pasteboard
        self._saved: list[dict] | None = None
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()

    def _board(self):
        if self._pb is None:
            from AppKit import NSPasteboard

            self._pb = NSPasteboard.generalPasteboard()
        return self._pb

    def put(self, text: str) -> None:
        from AppKit import NSPasteboardTypeString

        with self._lock:
            pb = self._board()
            if self._saved is None:
                self._saved = [{t: item.dataForType_(t) for t in item.types()} for item in (pb.pasteboardItems() or [])]
            if self._timer:
                self._timer.cancel()
            pb.clearContents()
            pb.setString_forType_(text, NSPasteboardTypeString)
            self._timer = threading.Timer(self.RESTORE_AFTER, self.restore)
            self._timer.daemon = True
            self._timer.start()

    def restore(self) -> None:
        from AppKit import NSPasteboardItem

        with self._lock:
            if self._saved is None:
                return
            pb = self._board()
            pb.clearContents()
            items = []
            for kinds in self._saved:
                item = NSPasteboardItem.alloc().init()
                for t, data in kinds.items():
                    if data is not None:
                        item.setData_forType_(data, t)
                items.append(item)
            if items:
                pb.writeObjects_(items)
            self._saved, self._timer = None, None


class MacScreenIO(PynputInput):
    input_factor = 1.0  # macOS 上 pynput 坐标就是点

    def __init__(self, *, settle: float = 0.4) -> None:
        super().__init__()
        self._settle = settle
        self._ime = _ImeWatch()
        self._clipboard = _Clipboard()
        self._pasted_at = 0.0

    def list_windows(self) -> list[WindowInfo]:
        out = _osascript(
            'tell application "System Events"\n'
            '  set out to ""\n'
            '  repeat with p in (every process whose background only is false)\n'
            '    set pname to name of p\n'
            '    repeat with w in (every window of p)\n'
            '      try\n'
            '        set {ww, hh} to size of w\n'
            '        set out to out & pname & tab & (name of w) & tab & ww & tab & hh & linefeed\n'
            '      end try\n'
            '    end repeat\n'
            '  end repeat\n'
            '  return out\n'
            'end tell'
        )
        windows = []
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) != 4:
                continue
            app, title, w, h = parts[0], parts[1], int(float(parts[2])), int(float(parts[3]))
            if w >= 200 and h >= 150 and _APP_NAME.match(app):
                windows.append(WindowInfo(app=app, title=title if title != "missing value" else "",
                                          width=w, height=h))
        return windows

    def window_at(self, x: float, y: float) -> WindowInfo | None:
        # macOS 上点击会把那个窗口带到最前，直接取最前的窗口
        time.sleep(0.4)
        out = _osascript(
            'tell application "System Events"\n'
            '  set p to first process whose frontmost is true\n'
            '  set w to front window of p\n'
            '  set {ww, hh} to size of w\n'
            '  return (name of p) & tab & (name of w) & tab & ww & tab & hh\n'
            'end tell'
        )
        parts = out.split("\t")
        if len(parts) != 4 or not _APP_NAME.match(parts[0]):
            return None
        title = parts[1] if parts[1] != "missing value" else ""
        return WindowInfo(app=parts[0], title=title, width=int(float(parts[2])), height=int(float(parts[3])))

    # 录制时判断「点到 / 打字到了哪个窗口」：Quartz 的窗口列表按从前到后排好，查起来快，不用 osascript
    def _onscreen(self):
        import Quartz

        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
            if w.get("kCGWindowLayer", 1) != 0:  # 只要普通窗口（菜单栏、Dock 等层级不为 0）
                continue
            b = w.get("kCGWindowBounds") or {}
            app = _process_name(w.get("kCGWindowOwnerPID"), w.get("kCGWindowOwnerName") or "")
            if not _APP_NAME.match(app) or b.get("Width", 0) < 200 or b.get("Height", 0) < 150:
                continue
            yield app, w.get("kCGWindowName") or "", b, int(w.get("kCGWindowNumber") or 0)

    def _scale(self) -> float:
        from AppKit import NSScreen

        return float(NSScreen.mainScreen().backingScaleFactor())

    def _pack(self, app, title, b, number):
        info = WindowInfo(app=app, title=title, width=int(b["Width"]), height=int(b["Height"]))
        return info, WindowGeometry(b["X"], b["Y"], b["Width"], b["Height"], scale=self._scale(), handle=number)

    def window_geometry_at(self, x: float, y: float):
        for app, title, b, number in self._onscreen():
            if b["X"] <= x < b["X"] + b["Width"] and b["Y"] <= y < b["Y"] + b["Height"]:
                return self._pack(app, title, b, number)
        return None

    def foreground(self):
        for app, title, b, number in self._onscreen():  # 最前面的普通窗口
            return self._pack(app, title, b, number)
        return None

    def ime_active(self) -> bool:
        return self._ime.active()

    def held_modifiers(self) -> set[str]:
        import Quartz

        return held_from_flags(Quartz.CGEventSourceFlagsState(Quartz.kCGEventSourceStateHIDSystemState))

    def app_icon(self, app: str, title: str | None = None) -> bytes | None:
        import AppKit

        ws = AppKit.NSWorkspace.sharedWorkspace()
        path = ws.fullPathForApplication_(app)
        if not path:
            return None
        data = ws.iconForFile_(path).TIFFRepresentation()
        if data == ws.iconForFileType_("app").TIFFRepresentation():
            return None  # 只是系统给的默认图标
        rep = AppKit.NSBitmapImageRep.imageRepWithData_(data)
        png = rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {})
        return bytes(png) if png else None

    def chime(self, kind: str) -> None:
        from cyber_worker.automation.io.chime import NOTES, chime_file

        if kind in NOTES:  # 和 Windows 播同一段合成的提示音
            subprocess.Popen(["afplay", str(chime_file(kind))],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def locate_window(self, window: Window, avoid: Iterable[str] = ()) -> WindowGeometry:
        _check_names(window)
        target = _target(window, avoid)
        out = _osascript(  # 不 activate、不 AXRaise、不改尺寸；找不到时 _osascript 抛 CalibrationError
            f'tell application "System Events" to tell process "{window.app}"\n'
            f"  get (position of {target}) & (size of {target})\n"
            f"end tell",
            _what(window),
        )
        x, y, w, h = (float(v) for v in out.split(","))
        return self._located(window, x, y, w, h)

    def _located(self, window: Window, x: float, y: float, w: float, h: float) -> WindowGeometry:
        """找到的位置大小 → 带窗口编号的 WindowGeometry（截图倍率按实际截到的算）。"""
        geo = WindowGeometry(x, y, w, h, scale=1.0)
        geo = WindowGeometry(x, y, w, h, scale=1.0, handle=self._window_number(window.app, geo))
        shot = self.capture(geo)
        return WindowGeometry(x, y, w, h, scale=shot.shape[1] / w, handle=geo.handle)

    def _window_number(self, app: str | None, geo: WindowGeometry) -> int:
        import Quartz

        opts = Quartz.kCGWindowListOptionAll | Quartz.kCGWindowListExcludeDesktopElements
        return window_number(Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or [], app, geo)

    def calibrate(self, window: Window, avoid: Iterable[str] = ()) -> WindowGeometry:
        _check_names(window)
        _osascript(f'tell application "{window.app}" to activate', _what(window))
        time.sleep(self._settle)
        target = _target(window, avoid)
        out = _osascript(
            f'tell application "System Events" to tell process "{window.app}"\n'
            f"  set w to {target}\n"
            f'  perform action "AXRaise" of w\n'
            f"  set size of w to {{{window.width}, {window.height}}}\n"
            f"  get (position of w) & (size of w)\n"
            f"end tell",
            _what(window),
        )
        x, y, w, h = (float(v) for v in out.split(","))
        if (w, h) != (window.width, window.height):
            raise CalibrationError(
                f"窗口大小调不到录制时的 {window.width}×{window.height}（现在是 {w:.0f}×{h:.0f}）："
                "把窗口从全屏 / 最大化还原成普通窗口，再试一次"
            )
        time.sleep(self._settle)
        return self._located(window, x, y, w, h)

    def type_char(self, ch: str) -> None:
        """一个字一个字粘贴（⌘V），绕过输入法。Mac 上模拟按键会先进输入法：开着豆包时实测
        「hello 你好, OK!」打成了「hello，」，退格成了字符、回车被拿去上屏，而每一步都报成功；
        直接发 Unicode 字符的按键事件也全被输入法吞了。换行、Tab 还是真按键（在 QQ 里回车就是发送）。"""
        if ch in "\n\r\t":
            super().type_char(ch)
            return
        # 目标程序处理 ⌘V 时才去读剪贴板：上一个字还没读走就换成下一个，会把下一个字粘两遍
        # （实测打错再改时「hello」成了「heloo」）。两次粘贴之间至少隔 PASTE_GAP
        wait = PASTE_GAP - (time.monotonic() - self._pasted_at)
        if wait > 0:
            time.sleep(wait)
        self._clipboard.put(ch)
        self.press_combo("cmd+v")
        self._pasted_at = time.monotonic()

    def scroll(self, dy: int, dx: int = 0) -> None:
        # 直接发「行」单位的滚轮事件，和录制时监听到的单位一致；
        # 投递到 session 层，与监听所在的层相同，系统「自然滚动」的方向处理才会一致
        import Quartz

        ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 2, -dy, -dx)
        Quartz.CGEventPost(Quartz.kCGSessionEventTap, ev)

    def capture(self, geo: WindowGeometry) -> np.ndarray:
        """截窗口自己的画面（-l 窗口编号）：被别的窗口盖着也截得到它，不会截成盖在上面的东西
        （截屏幕上那块时，录完停下那一刻浏览器盖在 QQ 上，试读读出来的全是 studio 页面上的字）。
        不知道编号、截出来不对（大小对不上、一片黑）才退回截屏幕上那块。"""
        number = geo.handle or self._window_number(None, geo)
        if number:
            img = self._screencapture("-o", f"-l{number}")
            if usable_shot(img, geo):
                return img
        return self._screencapture(f"-R{geo.x:.0f},{geo.y:.0f},{geo.width:.0f},{geo.height:.0f}", check=True)

    def _screencapture(self, *args: str, check: bool = False) -> np.ndarray | None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "shot.png"
            done = subprocess.run(["screencapture", "-x", "-t", "png", *args, str(path)], check=check, timeout=10,
                                  stderr=subprocess.DEVNULL)  # 截不到时它往终端打一行报错：有退路，不用打出来
            return read_image(path) if done.returncode == 0 and path.exists() else None
