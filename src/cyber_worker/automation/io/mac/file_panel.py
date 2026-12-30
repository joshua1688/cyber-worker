"""系统的选文件窗口（file chooser，NSOpenPanel）：按完整路径选一个本机文件，只用辅助功能，不按键。

沙盒程序（微信、文本编辑……）的选文件窗口由系统另一个进程画、挂在宿主程序的窗口里：
发给宿主程序的按键（Cmd+Shift+G「前往文件夹」、敲「/」）在它不在前台时都到不了（实测）；控件却能从宿主程序读到、按到。
所以照文件路径一层层走：侧边栏选起点（离文件最近的一个位置）→ 每层文件夹执行「打开」（AXOpen，同双击）→
文件执行「打开」，窗口关掉就是选上了。AXOpen 的返回码不可信（成功也报 -25205），每一步看画面有没有变来判断。
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable

from AppKit import NSFileManager
from CoreFoundation import CFEqual

from cyber_worker.automation.io.mac import ax
from cyber_worker.automation.live import LiveError

PANEL_IDS = ("open-panel",)   # 打开文件窗口的 AXIdentifier
STEP_WAIT = 3.0               # 打开一层以后等它出现下一层（或窗口关掉）最多这么久
POLL = 0.1
SETTLE = 1.0                  # 侧边栏换了起点以后等右边换内容最多这么久
MAX_DEPTH = 16                # 找控件往下最多几层
HIDDEN = "路径里有隐藏的文件夹（名字以「.」开头），选文件的窗口里看不到"


def display_name(path: str) -> str:
    """文件 / 文件夹在选文件窗口里显示的名字（隐藏了扩展名的、本地化的文件夹名都照系统的来）。"""
    return str(NSFileManager.defaultManager().displayNameAtPath_(path) or os.path.basename(path))


def _walk(element, depth: int = 0):
    yield element
    if depth < MAX_DEPTH:
        for child in ax.attr(element, "AXChildren") or []:
            yield from _walk(child, depth + 1)


def name_of(element) -> str:
    """一行 / 一格显示的名字：它自己或里面第一段字。"""
    for e in _walk(element, MAX_DEPTH - 4):
        if ax.attr(e, "AXRole") in ("AXStaticText", "AXTextField") and ax.attr(e, "AXValue"):
            return str(ax.attr(e, "AXValue"))
    return str(ax.attr(element, "AXTitle") or "")


def find_panel(app_el):
    """宿主程序里开着的选文件窗口（独立窗口或挂在窗口上的 sheet）；没有 → None。"""
    for win in ax.attr(app_el, "AXWindows") or []:
        if ax.attr(win, "AXIdentifier") in PANEL_IDS:
            return win
        for child in ax.attr(win, "AXChildren") or []:
            if ax.attr(child, "AXRole") == "AXSheet" and ax.attr(child, "AXIdentifier") in PANEL_IDS:
                return child
    return None


def sidebar(panel):
    """左边的侧边栏（第一个 AXOutline）。"""
    return next((e for e in _walk(panel) if ax.attr(e, "AXRole") == "AXOutline"), None)


def items(panel, side) -> list:
    """右边文件区里能「打开」的每一项（分栏、列表、图标显示都算），按出现的先后：分栏显示时越往右越靠后。"""
    out: list = []

    def visit(element, depth: int) -> None:
        if side is not None and _same(element, side):
            return
        if ax.attr(element, "AXRole") in ("AXGroup", "AXRow", "AXCell") and "AXOpen" in _actions(element):
            out.append(element)
        if depth < MAX_DEPTH:
            for child in ax.attr(element, "AXChildren") or []:
                visit(child, depth + 1)

    visit(panel, 0)
    return out


def _actions(element) -> tuple:
    err, names = ax.AX.AXUIElementCopyActionNames(element, None)
    return tuple(names or ()) if err == 0 else ()


def _same(a, b) -> bool:
    """同一个控件：辅助功能每次取回来的是新对象，按内容比。"""
    try:
        return a is b or bool(CFEqual(a, b))
    except (TypeError, ValueError):
        return False


def shown(panel, side) -> list[str]:
    """文件区现在显示的名字（判断打开一层以后有没有换）。"""
    return [name_of(e) for e in items(panel, side)]


def _open(element) -> None:
    ax.AX.AXUIElementPerformAction(element, "AXOpen")  # 返回码不可信，看结果


def _select(row) -> None:
    ax.AX.AXUIElementSetAttributeValue(row, "AXSelected", True)


def start_of(path: str, rows: dict[str, object]) -> tuple[object, list[str]] | None:
    """侧边栏里离文件最近的起点：(那一行, 还要往下走的各层名字)；一个都对不上 → None。"""
    parts = path.rstrip("/").split("/")[1:]
    for n in range(len(parts) - 1, -1, -1):  # 不含文件本身：起点是它所在的文件夹或更上面
        prefix = "/" + "/".join(parts[:n])
        row = rows.get(display_name(prefix))
        if row is not None:
            return row, [display_name("/" + "/".join(parts[:i + 1])) for i in range(n, len(parts))]
    return None


def _changed(app_el, panel, side, before: list[str]) -> Callable[[], bool]:
    """打开一层以后：文件区换了内容，或窗口已经关掉。"""
    return lambda: find_panel(app_el) is None or shown(panel, side) != before


def _wait(check: Callable[[], bool], wait: float, sleep: Callable[[float], None]) -> bool:
    end = time.monotonic() + wait
    while True:
        if check():
            return True
        if time.monotonic() >= end:
            return False
        sleep(POLL)


def choose(app_el, path: str, *, wait: float = STEP_WAIT, sleep: Callable[[float], None] = time.sleep) -> str:
    """在 app_el 开着的选文件窗口里选上 path（完整路径）。成功返回一句结果；做不到抛 LiveError，说清楚卡在哪。"""
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.exists(path):
        raise LiveError(f"本机没有这个文件：{path}")
    if any(p.startswith(".") for p in path.split("/") if p):
        raise LiveError(HIDDEN)
    panel = find_panel(app_el)
    if panel is None:
        raise LiveError("现在没有开着的选文件窗口：先点程序里添加图片 / 视频 / 附件的按钮，让选文件的窗口弹出来")
    side = sidebar(panel)
    rows = {name_of(r): r for r in (ax.attr(side, "AXRows") or [])} if side is not None else {}
    start = start_of(path, rows)
    if start is None:
        raise LiveError("选文件窗口的侧边栏里找不到能走到这个文件的位置（磁盘、个人文件夹都没有）")
    row, names = start
    before = shown(panel, side)
    _select(row)
    _wait(lambda: shown(panel, side) != before, SETTLE, sleep)  # 起点本来就选着时不会变：等一会儿照样往下走
    for i, name in enumerate(names):
        def hit(name=name):
            found = [e for e in items(panel, side) if name_of(e) == name]
            return found[-1] if found else None  # 分栏显示时同名的取最右边那一栏

        if not _wait(lambda: hit() is not None, wait, sleep):
            where = " › ".join(names[:i]) or "起点"
            raise LiveError(f"选文件窗口里走到「{where}」以后没看到「{name}」")
        before, target = shown(panel, side), hit()
        if target is None:
            raise LiveError(f"「{name}」刚才还在，转眼不见了：再看一下选文件的窗口")
        _open(target)
        if i < len(names) - 1:  # 文件夹：等右边换成它里面的东西，免得点到前一栏里同名的
            _wait(_changed(app_el, panel, side, before), wait, sleep)
            continue
        if not _wait(lambda: find_panel(app_el) is None, wait, sleep):
            raise LiveError(f"「{name}」打开了，但选文件的窗口没有关掉：可能这个程序不收这种文件")
        return f"选好了文件「{display_name(path)}」，选文件的窗口已经关掉"
    raise LiveError("路径是空的")


PANEL_NOTE = ("现在开着系统的选文件窗口：要选本机的文件用 choose_file（给完整路径），"
              "不要点里面的输入框打路径（那是搜索框）、不要按 Cmd+Shift+G")


class FilePanelMixin:
    """MacApp 的一部分（mixin）：这个程序弹出的选文件窗口。"""
    _pid: int

    def _app_element(self):
        return ax.AX.AXUIElementCreateApplication(self._pid) if self._pid else None

    def panel_open(self) -> bool:
        el = self._app_element()
        return el is not None and find_panel(el) is not None

    def choose_file(self, path: str) -> str:
        el = self._app_element()
        if el is None:
            raise LiveError("还没有在用的程序，没有选文件的窗口")
        return choose(el, path)
