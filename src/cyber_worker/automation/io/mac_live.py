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
from contextlib import suppress
from typing import Any

import numpy as np
import objc
import Quartz
from Foundation import NSPoint

# 旧的导入路径照用：这些名字已经搬走
from cyber_worker.automation import permissions
from cyber_worker.automation.agent.tools.screen import TOGGLE_OFF, TOGGLE_ON  # noqa: F401
from cyber_worker.automation.io.android import touch as device_touch
from cyber_worker.automation.io.base import WindowGeometry
from cyber_worker.automation.io.mac import ax
from cyber_worker.automation.io.mac.app_borrowed import BorrowedMixin
from cyber_worker.automation.io.mac.app_browser import (  # noqa: F401
    DROPDOWN_WAIT,
    TAB_CLOSE,
    BrowserMixin,
)
from cyber_worker.automation.io.mac.app_changes import (  # noqa: F401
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
from cyber_worker.automation.io.mac.app_device_tree import DeviceTreeMixin
from cyber_worker.automation.io.mac.app_input import (  # noqa: F401
    BUTTONS,
    CHAR_KEYS,
    CONTENT_POINTS,
    FOCUS_UP,
    FRONT,
    HOLD_KEY_MAX,
    NAMES,
    READ_BACK_WAIT,
    InputMixin,
)
from cyber_worker.automation.io.mac.app_read import (  # noqa: F401
    ADDRESS_LABEL,
    FIND_NEST,
    FIND_NODES,
    FIND_ROLES,
    INPUT_CHARS,
    INPUTS,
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
from cyber_worker.automation.io.mac.app_scroll import (  # noqa: F401
    EDGE_KEYS,
    EDGE_ROUNDS,
    EDGE_SETTLE,
    FLICK_TICKS,
    PAGE_KEYS,
    ScrollMixin,
)
from cyber_worker.automation.io.mac.app_text import TextEntryMixin
from cyber_worker.automation.io.mac.app_touch import TouchMixin
from cyber_worker.automation.io.mac.app_windows import (  # noqa: F401
    ACTIVE_TRIES,
    APP_NAMES,
    CONTENT_FOLD,
    CONTENT_MARGIN,
    GOTO_WAIT,
    LEDGER_LOCK,
    LOAD_WAIT,
    MOVE_SLOP,
    MOVE_TRIES,
    OPEN_WAIT,
    RELAUNCH_AFTER,
    URL_SAFE,
    WindowsMixin,
)
from cyber_worker.automation.io.mac.ax import (  # noqa: F401
    AX_BUSY,
    AX_TIMEOUT,
    DIALOGS,
    GROUP_MAX,
    GROUP_UP,
    LINE_CHARS,
    MAX_DEPTH,
    ROLES,
    SHEETS,
    TOGGLES,
    WALK_NODES,
    WALK_SECONDS,
    Budget,
    Look,
    Spot,
    apart,
    attr,
    ax_press,
    differs,
    element_at,
    frame_of,
    group,
    group_by_layout,
    holds_children,
    inside,
    intersect,
    line_rects,
    range_rect,
    read_tree,
    rect_within,
    secure,
    selection,
    text_of,
    toggle_mark,
    utf16_index,
    walk,
)
from cyber_worker.automation.io.mac.console import ConsoleMixin
from cyber_worker.automation.io.mac.display import (  # noqa: F401
    BASE,
    BGRA,
    FIRST_FRAME_WAIT,
    FRESH_WAIT,
    GONE_WAIT,
    JPEG_QUALITY,
    MAX_LONG,
    SERIAL,
    SERIALS,
    SERIALS_LOCK,
    SHARE_FPS,
    STREAM_FPS,
    STREAM_SCALE,
    Frames,
    MacVirtualDisplay,
    WindowShare,
    capture_on,
    dirty_rects,
    display_origins,
    display_size,
    keep_arrangement,
    main_screen_size,
    restore_arrangement,
    system_cursor,
)
from cyber_worker.automation.io.mac.file_panel import FilePanelMixin
from cyber_worker.automation.io.mac.listed import Listed
from cyber_worker.automation.io.mac.page_table import PageTables
from cyber_worker.automation.io.mac.programs import (  # noqa: F401
    APP_DIRS,
    LEDGER,
    QUIT_WAIT,
    bundle_by_chinese_name,
    bundle_of,
    chinese_names,
    ended,
    front_bundle,
    hidden,
    keep_ledger,
    launch,
    ledger,
    ledger_save,
    quit,
    screen_locked,
    sweep_leftovers,
)
from cyber_worker.automation.io.mac.scrolling import (  # noqa: F401
    AREA_NAMES,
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
    area_name,
    ease_in_out,
    ease_out,
    flick_plan,
    glide_bar,
    in_view,
    moved,
    scroll_place,
    scroller_of,
    scrollers_of,
    set_bar,
    span_of,
)
from cyber_worker.automation.io.mac.system import (  # noqa: F401
    KEYS,
    LETTERS,
    MODS,
    grab,
    key_event,
    read_clipboard,
    write_clipboard,
    write_clipboard_files,
    write_clipboard_image,
)
from cyber_worker.automation.io.mac.watch import (  # noqa: F401
    AX_KIND,
    AX_LOOP,
    AX_LOOP_LOCK,
    WATCHED,
    AXWatch,
    ax_loop,
    change_note,
    merge_boxes,
)
from cyber_worker.automation.io.mac.web import (  # noqa: F401
    CONTENT_NODES,
    DOWNLOAD_WORD,
    GURL_NO_REPLY,
    GURL_TIMEOUT,
    MEDIA_QUERY,
    OWN_BROWSER,
    OWN_BROWSER_NAME,
    QUOTE_PART,
    QUOTE_PIECE,
    SAFARI,
    browser,
    browser_app,
    collapse_spaces,
    content_start,
    downloadable,
    four,
    host_of,
    open_url_in,
    quote_span,
    skeleton,
    tell_browser,
    use_browser,
    web_page,
)
from cyber_worker.automation.live import LiveCancelled, LiveError, Rect
from cyber_worker.automation.vision.change import (
    Change,  # noqa: F401
    ChangeFeed,
)

objc.registerMetaDataForSelector(b"CGVirtualDisplayMode", b"initWithWidth:height:refreshRate:",
                                 {"arguments": {2: {"type": b"I"}, 3: {"type": b"I"}, 4: {"type": b"d"}}})
objc.registerMetaDataForSelector(b"CGVirtualDisplayDescriptor", b"setSizeInMillimeters:",
                                 {"arguments": {2: {"type": b"{CGSize=dd}"}}})


QUOTE_HEAD = 16  # 关键句跨了好几个控件（网页里一段话被链接切开）：按开头这几个字找到第一块


class MacApp(BrowserMixin, ScrollMixin, ChangesMixin, ReadMixin, InputMixin,
                 WindowsMixin, BorrowedMixin, FilePanelMixin, DeviceTreeMixin, TouchMixin, TextEntryMixin, ConsoleMixin):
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
        self._all = False  # 输入框里全选了（下一个字替换整框，删除键清空）
        self._text_doc = False
        self._toggle_names: dict[object, str] = {}  # 打分表格里的框 → 「行 · 列」：表头滚出画面后还叫得出
        self._sliders: dict[object, str] = {}  # 滑块 → 第一次看到时 / 自己设好后的数
        self._draft = ""  # 正在往日期框、滑块里写的字：写全了一次设好
        self._listed = Listed(lambda e: text_of(e, LABEL_CHARS))
        self._refs: dict[object, str] = {}  # 控件 → 编号：同一个控件一直是同一个编号，编号也不会给别的控件
        self._unsure = None  # 上一下发出去了但画面没变；模型看过画面还要再来，才换到前台做
        self._held = None  # 按下还没松开的手势（长按、拖动）
        self._hidden = 0
        self._groups: dict[str, int] = {}
        self._tables = PageTables()
        self._table_found: list = []
        self._table_rows: list[list[str]] = []  # 画面上最大的那张表
        self._complete = True
        self._wanted = ""  # find 要找的字：找到的排在最前面
        self._hits: list = []  # find 找到的控件（画面外的也算）
        self._found: list[tuple[str, str]] = []  # find 找到的（编号, 字）：去掉重复，按页面顺序
        self._away: dict = {}  # 上次读画面时，画面上面 / 下面有没有看不见的内容


    _jumped = ""  # 跳过正文的是哪个网址：同一个网页只跳一次，你或模型自己滚过的不拉回去


    on_op: Callable[[str, dict], None] | None = None  # 每做一个真实操作叫一次（LiveRunner 接上）：直播、录像按它出声
    # 点、滚、拖之前叫一次（LiveRunner 接上）：(要去的那块, 是否游过去)。光标先游到那里再按；
    # False = 只记下光标到了这儿（拖完松手）
    before_op: Callable[[Rect, bool], None] | None = None


    scanning = False  # 正在一处挨一处地停（看图表上弹出来的数）：光标直接跟着走，不每处游一段


    _secret = ""  # 正在写的密码框里写了什么（框里读回来是圆点）
    _caret: int | None = None  # 上一个字写在中间时自己放的光标位置


    _tapped: int | None = None  # 连按上一下之后有几个窗口


    # ---- 业界常用的通用操作：标签页、下拉框、按住键、加载状态 ----


_OPS = threading.local()  # 这个线程里正在做的操作种类：同一种套在里面的（点不中换坐标再点）不重复记


def _reach(app, where: Callable, a: tuple, k: dict) -> None:
    """动手前让光标先到要去的地方（看得见的手）：哪个工具点、滚、拖都一样。光标只是给人看的，算不出位置照样做。"""
    got = None
    with suppress(Exception):
        got = where(app, a, k)
    if got is None:
        return
    rect, glide = got if isinstance(got[1], bool) else (got, not getattr(app, "scanning", False))
    try:
        app.before_op(rect, glide)
    except LiveCancelled:  # 等光标时叫停了：这一下不做
        raise
    except Exception:  # noqa: BLE001,S110
        pass


def _operation(kind: str, info: Callable[[tuple, dict], dict | None] = lambda a, k: {},
               where: Callable[[Any, tuple, dict], Any] | None = None):
    """包一个操作方法：一进来就记一条操作（on_op），直播、录像按它一下一声、画一下特效。
    kind 是一类（同一类套在里面的不重复记）；info 可以带 "kind" 细分成 double / press / release / hover，
    返回 None = 这一下不算（拖动途中；长按、拖动由里面的按下、松开记）。
    where(app, args, kwargs) 说这一下在屏幕上哪块（Rect，或 (Rect, 是否游过去)）：有就先叫 before_op 让光标过去。"""
    def wrap(fn):
        @functools.wraps(fn)
        def go(self, *a, **k):
            now = getattr(self, "_now", None) or {}
            touching = bool(now.get("borrowed") and self.touch())
            instead = None  # 触屏窗口上换成发给设备的做法（打字、按键）
            if touching:
                instead = self.touch_gate(fn.__name__, kind, a, k)
            call = instead or (lambda: fn(self, *a, **k))
            busy = _OPS.__dict__.setdefault("kinds", set())
            if kind not in busy and where is not None and self.before_op is not None:
                _reach(self, where, a, k)
            extra = info(a, k)
            if kind in busy or extra is None:
                return call()
            busy.add(kind)
            try:
                extra = dict(extra)
                if touching:  # 触屏：画手指，不画鼠标的波纹；一步一步按着挪的带上位置
                    extra["touch"] = True
                    if "label" in extra:
                        extra["label"] = device_touch.key_name(extra["label"])
                    if extra.get("kind") in ("press", "release"):
                        extra.update(x=float(_arg(a, k, 1, "x", 0.0)), y=float(_arg(a, k, 2, "y", 0.0)))
                self._op(extra.pop("kind", kind), extra)  # 同一类里细分（双击、按下、松开、悬停）
                return call()
            finally:
                busy.discard(kind)
                self._landing = None  # 这一下做完了：下次再点重新挑落点
        return go
    return wrap


_first = lambda a, k, name: a[0] if a else k.get(name, "")  # noqa: E731
_arg = lambda a, k, i, name, default: a[i] if len(a) > i else k.get(name, default)  # noqa: E731


def _clicked(button: str, count: int) -> dict:
    n = int(count or 1)
    return {"kind": "double" if n >= 2 else "click", "button": str(button or "left"), **({"count": n} if n >= 2 else {})}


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


POINT = 8.0  # 按坐标的一下当成这么大的一小块（点）


def _dot(x: float, y: float) -> Rect:
    return (float(x) - POINT / 2, float(y) - POINT / 2, POINT, POINT)


def _at_xy(app, a: tuple, k: dict) -> Rect:
    return _dot(_arg(a, k, 0, "x", 0.0), _arg(a, k, 1, "y", 0.0))


def _at_ref(app, a: tuple, k: dict) -> Rect:
    return _dot(*app.landing(str(_first(a, k, "ref"))))  # 真要按的那一点，不是控件正中间


def _at_part(app, a: tuple, k: dict) -> Rect:
    return _dot(*app.landing(str(_first(a, k, "ref")), str(_arg(a, k, 1, "part", ""))))


def _at_press(app, a: tuple, k: dict):
    """按下：游过去；松开：光标就在这儿了（拖完），不再游；拖着走的途中不管（页面跟着 move 走）。"""
    what = _first(a, k, "kind")
    if what == "drag":
        return None
    rect = _dot(_arg(a, k, 1, "x", 0.0), _arg(a, k, 2, "y", 0.0))
    return rect, what == "down"


FINGER_TO_CONTENT = {"up": "down", "down": "up", "left": "right", "right": "left"}  # 手指往上划 = 内容往下走


def _at_finger(app, a: tuple, k: dict) -> Rect:
    return _dot(*app.finger_point(str(_first(a, k, "direction")), _arg(a, k, 1, "start", None)))


def _at_gesture(app, a: tuple, k: dict) -> Rect:
    return _dot(*_arg(a, k, 1, "at", (0.0, 0.0)))


def _at_scroll(app, a: tuple, k: dict) -> Rect | None:
    """滚哪块：给了编号对着它，没给对着内容（和滚轮落点一样）。触屏上画的是手指，光标不用先过去。"""
    if app.touch():
        return None
    return _dot(*app.scroll_point(_arg(a, k, 2, "ref", None)))


def _at_edge(app, a: tuple, k: dict) -> Rect:
    return _dot(*app.scroll_point(_arg(a, k, 1, "ref", None)))


for _name, _kind, _info, _where in (
    ("click", "click", lambda a, k: {"button": "left"}, _at_ref),
    ("click_part", "click", lambda a, k: {"button": "left"}, _at_part),
    ("click_with", "click", lambda a, k: None if float(_arg(a, k, 3, "hold", 0.0) or 0)
     else _clicked(_arg(a, k, 1, "button", "left"), _arg(a, k, 2, "count", 1)), _at_ref),
    ("click_at", "click", lambda a, k: _clicked(_arg(a, k, 2, "button", "left"), _arg(a, k, 3, "count", 1)), _at_xy),
    ("press_at", "click", lambda a, k: {"button": "left"}, _at_xy),
    ("select_option", "click", lambda a, k: {"button": "left"}, _at_ref),
    ("drag", "click", lambda a, k: None, _at_ref),
    ("mouse_event", "click", _mouse, _at_press),
    ("hover", "hover", lambda a, k: {"kind": "hover"}, _at_ref),
    ("hover_at", "hover", lambda a, k: {"kind": "hover"}, _at_xy),
    ("type_char", "type", lambda a, k: {"text": str(_first(a, k, "ch"))}, None),
    ("insert_text", "type", lambda a, k: {"text": str(_first(a, k, "text"))}, None),
    ("tap", "key", lambda a, k: {"label": str(_first(a, k, "key"))}, None),
    ("press_key", "key", lambda a, k: {"label": str(_first(a, k, "key"))}, None),
    ("hold_key", "key", lambda a, k: {"label": str(_first(a, k, "key"))}, None),
    ("scroll", "scroll", lambda a, k: _toward(_first(a, k, "direction"), int(_arg(a, k, 1, "amount", 5))), _at_scroll),
    ("scroll_by", "scroll", lambda a, k: None, _at_scroll),  # 它自己记操作（按划的那几下）：这里只让光标先过去
    ("scroll_at", "scroll", lambda a, k: _wheel(int(_arg(a, k, 2, "dy", 0)), int(_arg(a, k, 3, "dx", 0))), _at_xy),
    ("finger_swipe", "scroll", lambda a, k: _toward(FINGER_TO_CONTENT.get(str(_first(a, k, "direction")), ""), 5), _at_finger),
    ("touch_gesture", "click", lambda a, k: {"button": "left"}, _at_gesture),
    ("scroll_edge", "scroll", lambda a, k: _toward(_first(a, k, "direction"), 5), _at_edge),
):
    setattr(MacApp, _name, _operation(_kind, _info, _where)(getattr(MacApp, _name)))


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
            raise LiveError("没有键鼠控制权限，操作不了计算器",
                            permissions.how_to_open(permissions.CONTROL) + "。")
        if self._running():
            raise LiveError("计算器已经开着了", "这可能是你自己在用的，我不碰它。先关掉计算器，再试一次。")
        subprocess.run(["open", "-g", "-a", "Calculator"], capture_output=True)
        deadline = time.monotonic() + OPEN_WAIT
        while time.monotonic() < deadline:
            pids = self._running()
            if pids:
                self._pid = pids[0]
                windows = ax.attr(ax.AX.AXUIElementCreateApplication(self._pid), "AXWindows")
                if windows:
                    self._win = windows[0]
                    return
            time.sleep(0.05)
        raise LiveError("计算器没有打开", "确认「计算器」这个应用还在，再试一次。")

    def move_to(self, x: float, y: float) -> Rect:
        home = ax.frame_of(self._win)
        if home:
            self._home = (home[0], home[1])
        value = ax.AX.AXValueCreate(ax.AX.kAXValueCGPointType, NSPoint(x, y))
        if ax.AX.AXUIElementSetAttributeValue(self._win, "AXPosition", value) != 0:
            raise LiveError("计算器的窗口搬不过去", "再试一次。")
        time.sleep(0.3)
        rect = ax.frame_of(self._win)
        if rect is None or abs(rect[0] - x) > 2:  # 只看它真的到了没有
            raise LiveError("计算器没有到虚拟屏上", "再试一次。")
        return rect

    def _button(self, name: str):
        wanted = NAMES[name]
        buttons = walk(self._win, lambda e: ax.attr(e, "AXRole") == "AXButton"
                        and (ax.attr(e, "AXDescription") in wanted or ax.attr(e, "AXTitle") in wanted))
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
        got = ax.frame_of(self._win)
        if got is not None:
            return got
        b = self._cg_window()["kCGWindowBounds"]
        return (float(b["X"]), float(b["Y"]), float(b["Width"]), float(b["Height"]))

    def geometry(self) -> WindowGeometry:
        x, y, w, h = self._bounds()
        geo = WindowGeometry(x, y, w, h, scale=1.0, handle=int(self._cg_window()["kCGWindowNumber"]))
        return WindowGeometry(x, y, w, h, scale=grab(self._capture, geo).shape[1] / w, handle=geo.handle)

    def capture(self) -> np.ndarray:
        x, y, w, h = self._bounds()
        return grab(self._capture, WindowGeometry(x, y, w, h, scale=1.0, handle=int(self._cg_window()["kCGWindowNumber"])))

    def press_at(self, x: float, y: float) -> None:
        err, element = ax.AX.AXUIElementCopyElementAtPosition(ax.AX.AXUIElementCreateApplication(self._pid), x, y, None)
        for _ in range(4):  # 点到的可能是按钮里面的文字，往上找到按钮
            if err != 0 or element is None:
                break
            if ax.attr(element, "AXRole") == "AXButton":
                if ax.AX.AXUIElementPerformAction(element, "AXPress") != 0:
                    raise LiveError("这个按钮按不下去", "再试一次。")
                return
            element = ax.attr(element, "AXParent")
        raise LiveError("这个位置上没有能按的按钮", "窗口可能变了，打开工作流看看。")

    def type_char(self, ch: str) -> None:
        """打字 = 按计算器上对应的键：不发键盘事件，不抢焦点，你的键盘不受影响。"""
        key = CHAR_KEYS.get(ch) or (ch if ch.isdigit() else None)
        if key is None:
            raise LiveError(f"计算器上没有「{ch}」这个键", "算式里只能有数字、小数点和加减乘除。")
        self.press(key)

    def locate(self, name: str) -> Rect:
        return ax.frame_of(self._button(name)) or (0.0, 0.0, 0.0, 0.0)

    def press(self, name: str) -> None:
        if ax.AX.AXUIElementPerformAction(self._button(name), "AXPress") != 0:
            raise LiveError(f"按钮「{name}」按不下去", "再试一次。")

    def read(self) -> tuple[str, Rect | None]:
        texts = walk(self._win, lambda e: ax.attr(e, "AXRole") == "AXStaticText" and ax.attr(e, "AXValue"))
        if not texts:
            return "", None
        last = texts[-1]  # 上面一行是算式，最后一行是结果
        shown = "".join(c for c in str(ax.attr(last, "AXValue")) if c.isdigit() or c in ".-")
        return shown, ax.frame_of(last)

    def close(self) -> None:
        if not self._pid:
            return
        if self._home and self._win is not None:  # 先放回原处，下次打开不会跑到一块已经没了的屏幕上
            ax.AX.AXUIElementSetAttributeValue(self._win, "AXPosition",
                                            ax.AX.AXValueCreate(ax.AX.kAXValueCGPointType, NSPoint(*self._home)))
        subprocess.run(["osascript", "-e", 'tell application "Calculator" to quit'],
                       capture_output=True, timeout=5)
        self._pid, self._win = 0, None
