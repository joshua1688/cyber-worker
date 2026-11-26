"""macOS 的直播：私有 CGVirtualDisplay 建虚拟屏，ScreenCaptureKit 抓画面，AX 操作计算器。

不用 CGDisplayCreateImage / CGWindowListCreateImage：实测它们会突然变成一次卡 5～30 秒（主屏也一样）。

CGVirtualDisplay 没有官方文档，系统升级可能失效，所以出错都变成 LiveError，让页面说清楚。
操作计算器只读控件树、按控件：不动鼠标键盘，不抢前台，也不改它的任何设定。
"""

from __future__ import annotations

import functools
import subprocess
import threading
import time
from collections.abc import Callable

import numpy as np
import objc
import Quartz
from Foundation import NSPoint

# 旧的导入路径照用：这些名字已经搬走
from cyber_worker.flow.agent.tools.screen import TOGGLE_OFF, TOGGLE_ON  # noqa: F401
from cyber_worker.flow.io.base import WindowGeometry
from cyber_worker.flow.io.mac import ax
from cyber_worker.flow.io.mac.app_browser import (  # noqa: F401
    _TAB_CLOSE,
    DROPDOWN_WAIT,
    BrowserMixin,
)
from cyber_worker.flow.io.mac.app_changes import (  # noqa: F401
    AX_POLL,
    AX_POLLS,
    CHANGE_MIN,
    CHANGE_REGIONS,
    READ_SHARE,
    STOP_LABELS,
    STOP_NODES,
    WHOLE_SHARE,
    ChangesMixin,
)
from cyber_worker.flow.io.mac.app_input import (  # noqa: F401
    _BUTTONS,
    _FRONT,
    CHAR_KEYS,
    CONTENT_POINTS,
    FOCUS_UP,
    HOLD_KEY_MAX,
    NAMES,
    READ_BACK_WAIT,
    InputMixin,
)
from cyber_worker.flow.io.mac.app_read import (  # noqa: F401
    _INPUTS,
    ADDRESS_LABEL,
    FIND_NEST,
    FIND_NODES,
    FIND_ROLES,
    INPUT_CHARS,
    LABEL_CHARS,
    MAX_ELEMENTS,
    MIN_CHAR_W,
    SCROLL_AREAS,
    SCROLL_SHARE,
    SPOT_MIN,
    SPOTS_MAX,
    TAB_TITLE_CHARS,
    TEXT_CACHE,
    TEXT_CHARS,
    ReadMixin,
)
from cyber_worker.flow.io.mac.app_scroll import (  # noqa: F401
    EDGE_KEYS,
    EDGE_ROUNDS,
    EDGE_SETTLE,
    FLICK_TICKS,
    PAGE_KEYS,
    ScrollMixin,
)
from cyber_worker.flow.io.mac.app_windows import (  # noqa: F401
    _LEDGER_LOCK,
    ACTIVE_TRIES,
    APP_NAMES,
    CONTENT_FOLD,
    CONTENT_MARGIN,
    GOTO_WAIT,
    LOAD_WAIT,
    MOVE_SLOP,
    MOVE_TRIES,
    NEVER_OPEN,
    OPEN_WAIT,
    RELAUNCH_AFTER,
    URL_SAFE,
    WindowsMixin,
)
from cyber_worker.flow.io.mac.ax import (  # noqa: F401
    _DIALOGS,
    _ROLES,
    _SHEETS,
    _TOGGLES,
    AX_BUSY,
    AX_TIMEOUT,
    GROUP_MAX,
    GROUP_UP,
    LINE_CHARS,
    MAX_DEPTH,
    WALK_NODES,
    WALK_SECONDS,
    _apart,
    _attr,
    _Budget,
    _element_at,
    _group,
    _group_by_layout,
    _holds_children,
    _inside,
    _line_rects,
    _Look,
    _overlap,
    _press,
    _range_rect,
    _read_tree,
    _rect,
    _secure,
    _selection,
    _Spot,
    _text_of,
    _toggle_mark,
    _utf16_index,
    _walk,
    _within,
    differs,
)
from cyber_worker.flow.io.mac.display import (  # noqa: F401
    _SERIALS,
    _SERIALS_LOCK,
    BASE,
    BGRA,
    FIRST_FRAME_WAIT,
    FRESH_WAIT,
    GONE_WAIT,
    JPEG_QUALITY,
    MAX_LONG,
    SERIAL,
    SHARE_FPS,
    STREAM_FPS,
    STREAM_SCALE,
    MacVirtualDisplay,
    _dirty_rects,
    _Frames,
    _WindowShare,
    capture_on,
    display_origins,
    display_size,
    keep_arrangement,
    main_screen_size,
    restore_arrangement,
    system_cursor,
)
from cyber_worker.flow.io.mac.programs import (  # noqa: F401
    _APP_DIRS,
    LEDGER,
    QUIT_WAIT,
    _bundle_by_chinese_name,
    _bundle_of,
    _chinese_names,
    _ended,
    _front_bundle,
    _hidden,
    _launch,
    _ledger,
    _ledger_save,
    _quit,
    _screen_locked,
    keep_ledger,
    sweep_leftovers,
)
from cyber_worker.flow.io.mac.scrolling import (  # noqa: F401
    _AREA_NAMES,
    FLICK,
    FLICK_SEC,
    FLICKS_MAX,
    GLANCE_MAX,
    GLANCE_MIN,
    GLIDE_FPS,
    REVEAL_WAIT,
    SETTLE_MAX,
    SETTLE_MIN,
    UP_TO_SCROLLER,
    _area_name,
    _ease,
    _ease_out,
    _glide_bar,
    _in_view,
    _moved,
    _scroll_place,
    _scroller_of,
    _scrollers_of,
    _set_bar,
    _span_of,
    flick_plan,
)
from cyber_worker.flow.io.mac.system import (  # noqa: F401
    _KEYS,
    _LETTERS,
    _MODS,
    _grab,
    key_event,
    read_clipboard,
    write_clipboard,
)
from cyber_worker.flow.io.mac.watch import (  # noqa: F401
    _AX_KIND,
    _AX_LOOP,
    _AX_LOOP_LOCK,
    WATCHED,
    AXWatch,
    _ax_loop,
    _merge_boxes,
    change_note,
)
from cyber_worker.flow.io.mac.web import (  # noqa: F401
    _DOWNLOAD_WORD,
    _MEDIA_QUERY,
    CONTENT_NODES,
    GURL_NO_REPLY,
    GURL_TIMEOUT,
    OWN_BROWSER,
    OWN_BROWSER_NAME,
    QUOTE_PART,
    QUOTE_PIECE,
    SAFARI,
    _browser_app,
    _content_start,
    _flat,
    _four,
    _skeleton,
    _tell_browser,
    _web_page,
    browser,
    downloadable,
    host_of,
    open_url_in,
    quote_span,
    use_browser,
)
from cyber_worker.flow.live import LiveError, Rect
from cyber_worker.flow.vision.change import (
    Change,  # noqa: F401
    ChangeFeed,
)

objc.registerMetaDataForSelector(b"CGVirtualDisplayMode", b"initWithWidth:height:refreshRate:",
                                 {"arguments": {2: {"type": b"I"}, 3: {"type": b"I"}, 4: {"type": b"d"}}})
objc.registerMetaDataForSelector(b"CGVirtualDisplayDescriptor", b"setSizeInMillimeters:",
                                 {"arguments": {2: {"type": b"{CGSize=dd}"}}})


QUOTE_HEAD = 16  # 关键句跨了好几个控件（网页里一段话被链接切开）：按开头这几个字找到第一块


class MacApp(BrowserMixin, ScrollMixin, ChangesMixin, ReadMixin, InputMixin,
                 WindowsMixin):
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


    _jumped = ""  # 跳过正文的是哪个网址：同一个网页只跳一次，你或模型自己滚过的不拉回去


    on_op: Callable[[str, dict], None] | None = None  # 每做一个真实操作叫一次（LiveRunner 接上）：直播、录像按它出声


    _secret = ""  # 正在写的密码框里写了什么（框里读回来是圆点）
    _caret: int | None = None  # 上一个字写在中间时自己放的光标位置


    _tapped: int | None = None  # 连按上一下之后有几个窗口


    # ---- 业界常用的通用操作：标签页、下拉框、按住键、加载状态 ----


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
        if not ax.AX.AXIsProcessTrusted():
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
                windows = ax._attr(ax.AX.AXUIElementCreateApplication(self._pid), "AXWindows")
                if windows:
                    self._win = windows[0]
                    return
            time.sleep(0.05)
        raise LiveError("计算器没有打开", "确认「计算器」这个应用还在，再试一次。")

    def move_to(self, x: float, y: float) -> Rect:
        home = ax._rect(self._win)
        if home:
            self._home = (home[0], home[1])
        value = ax.AX.AXValueCreate(ax.AX.kAXValueCGPointType, NSPoint(x, y))
        if ax.AX.AXUIElementSetAttributeValue(self._win, "AXPosition", value) != 0:
            raise LiveError("计算器的窗口搬不过去", "再试一次。")
        time.sleep(0.3)
        rect = ax._rect(self._win)
        if rect is None or abs(rect[0] - x) > 2:  # 只看它真的到了没有
            raise LiveError("计算器没有到虚拟屏上", "再试一次。")
        return rect

    def _button(self, name: str):
        wanted = NAMES[name]
        buttons = _walk(self._win, lambda e: ax._attr(e, "AXRole") == "AXButton"
                        and (ax._attr(e, "AXDescription") in wanted or ax._attr(e, "AXTitle") in wanted))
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
        got = ax._rect(self._win)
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
        err, element = ax.AX.AXUIElementCopyElementAtPosition(ax.AX.AXUIElementCreateApplication(self._pid), x, y, None)
        for _ in range(4):  # 点到的可能是按钮里面的文字，往上找到按钮
            if err != 0 or element is None:
                break
            if ax._attr(element, "AXRole") == "AXButton":
                if ax.AX.AXUIElementPerformAction(element, "AXPress") != 0:
                    raise LiveError("这个按钮按不下去", "再试一次。")
                return
            element = ax._attr(element, "AXParent")
        raise LiveError("这个位置上没有能按的按钮", "窗口可能变了，打开流程看看。")

    def type_char(self, ch: str) -> None:
        """打字 = 按计算器上对应的键：不发键盘事件，不抢焦点，你的键盘不受影响。"""
        key = CHAR_KEYS.get(ch) or (ch if ch.isdigit() else None)
        if key is None:
            raise LiveError(f"计算器上没有「{ch}」这个键", "算式里只能有数字、小数点和加减乘除。")
        self.press(key)

    def locate(self, name: str) -> Rect:
        return ax._rect(self._button(name)) or (0.0, 0.0, 0.0, 0.0)

    def press(self, name: str) -> None:
        if ax.AX.AXUIElementPerformAction(self._button(name), "AXPress") != 0:
            raise LiveError(f"按钮「{name}」按不下去", "再试一次。")

    def read(self) -> tuple[str, Rect | None]:
        texts = _walk(self._win, lambda e: ax._attr(e, "AXRole") == "AXStaticText" and ax._attr(e, "AXValue"))
        if not texts:
            return "", None
        last = texts[-1]  # 上面一行是算式，最后一行是结果
        shown = "".join(c for c in str(ax._attr(last, "AXValue")) if c.isdigit() or c in ".-")
        return shown, ax._rect(last)

    def close(self) -> None:
        if not self._pid:
            return
        if self._home and self._win is not None:  # 先放回原处，下次打开不会跑到一块已经没了的屏幕上
            ax.AX.AXUIElementSetAttributeValue(self._win, "AXPosition",
                                            ax.AX.AXValueCreate(ax.AX.kAXValueCGPointType, NSPoint(*self._home)))
        subprocess.run(["osascript", "-e", 'tell application "Calculator" to quit'],
                       capture_output=True, timeout=5)
        self._pid, self._win = 0, None
