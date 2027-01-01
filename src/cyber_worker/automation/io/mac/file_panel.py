"""系统的选文件窗口（file chooser，NSOpenPanel）：按完整路径选一个本机文件，只用辅助功能，不按键。

沙盒程序（微信、文本编辑……）的选文件窗口由系统另一个进程画、挂在宿主程序的窗口里：
发给宿主程序的按键（Cmd+Shift+G「前往文件夹」、敲「/」）在它不在前台时都到不了（实测）；控件却能从宿主程序读到、按到。
所以照文件路径一层层走：侧边栏选起点（离文件最近的一个位置）→ 每层文件夹执行「打开」（AXOpen，同双击）→
文件执行「打开」，窗口关掉就是选上了。AXOpen 的返回码不可信（成功也报 -25205），每一步看画面有没有变来判断。
"""

from __future__ import annotations

import os
import plistlib
import time
from collections.abc import Callable, Container, Iterator
from contextlib import suppress
from functools import cache, partial
from pathlib import Path

from AppKit import NSFileManager
from CoreFoundation import CFEqual

from cyber_worker.automation.io.mac import ax, page_upload, web
from cyber_worker.automation.live import LiveError

SYSTEM_FOLDERS = Path("/System/Library/CoreServices/SystemFolderLocalizations")
PANEL_IDS = ("open-panel",)   # 打开文件窗口的 AXIdentifier
STEP_WAIT = 3.0               # 打开一层以后等它出现下一层（或窗口关掉）最多这么久
POLL = 0.1
SETTLE = 1.0                  # 侧边栏换了起点以后等右边换内容最多这么久
MAX_DEPTH = 16                # 找控件往下最多几层
HIDDEN = "路径里有隐藏的文件夹（名字以「.」开头），选文件的窗口里看不到"


def display_name(path: str) -> str:
    """文件 / 文件夹在选文件窗口里显示的名字（隐藏了扩展名的、本地化的文件夹名都照系统的来）。"""
    return str(NSFileManager.defaultManager().displayNameAtPath_(path) or os.path.basename(path))


@cache
def _folder_words() -> dict[str, frozenset[str]]:
    """系统文件夹的英文名 → 各种语言里的叫法。选文件窗口跟着那个程序的语言走，和我们自己的语言常常不一样。"""
    words: dict[str, set[str]] = {}
    for f in SYSTEM_FOLDERS.glob("*.lproj/*.strings"):
        with suppress(OSError, ValueError):
            for name, shown in plistlib.loads(f.read_bytes()).items():
                words.setdefault(name, set()).add(str(shown))
    return {k: frozenset(v) for k, v in words.items()}


def names_for(path: str) -> frozenset[str]:
    """这个文件 / 文件夹在窗口里可能显示成的名字。带 .localized 标记的才是系统翻译过名字的文件夹。"""
    base = os.path.basename(path)
    mine = {display_name(path)}
    if os.path.exists(os.path.join(path, ".localized")):
        mine |= {base, *_folder_words().get(base, ())}
    return frozenset(mine)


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


def items(panel, side) -> Iterator:
    """右边文件区里能「打开」的每一项（分栏、列表、图标显示都算），从最后出现的往回给：
    分栏显示时越往右越靠后，刚打开的那一栏最先给到，不用把前面几栏都读一遍。"""
    def visit(element, depth: int) -> Iterator:
        if side is not None and _same(element, side):
            return
        if depth < MAX_DEPTH:
            for child in reversed(ax.attr(element, "AXChildren") or []):
                yield from visit(child, depth + 1)
        if ax.attr(element, "AXRole") in ("AXGroup", "AXRow", "AXCell") and "AXOpen" in _actions(element):
            yield element

    return visit(panel, 0)


def opened_folders(panel, side) -> list[str]:
    """分栏显示时，从侧边栏的位置往下已经打开了哪几层（每一栏里选中的那一项）。"""
    out: list[str] = []

    def visit(element, depth: int) -> None:
        if side is not None and _same(element, side):
            return
        if ax.attr(element, "AXRole") == "AXList":
            out.extend(name_of(e) for e in (ax.attr(element, "AXSelectedChildren") or [])[:1])
        elif depth < MAX_DEPTH:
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


def _same_path(opened: list[str], names: list[frozenset[str]]) -> bool:
    return len(opened) == len(names) and all(a in b for a, b in zip(opened, names, strict=True))


def _open(element) -> None:
    ax.AX.AXUIElementPerformAction(element, "AXOpen")  # 返回码不可信，看结果


def _select(row) -> None:
    ax.AX.AXUIElementSetAttributeValue(row, "AXSelected", True)


def start_of(path: str, rows: dict[str, object]) -> tuple[object, list[frozenset[str]]] | None:
    """侧边栏里离文件最近的起点：(那一行, 还要往下走的各层可能叫什么)；一个都对不上 → None。"""
    parts = path.rstrip("/").split("/")[1:]
    for n in range(len(parts) - 1, -1, -1):  # 不含文件本身：起点是它所在的文件夹或更上面
        prefix = "/" + "/".join(parts[:n])
        row = next((rows[x] for x in names_for(prefix) if x in rows), None)
        if row is not None:
            return row, [names_for("/" + "/".join(parts[:i + 1])) for i in range(n, len(parts))]
    return None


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
    known: dict[object, str] = {}  # 读过的项 → 名字

    def find(name: frozenset[str], old: Container = ()):
        """最靠后（最右一栏）的那个叫这个名字的；old 里的是打开这一层以前就有的，不算。"""
        for e in items(panel, side):
            if e in old:
                continue
            if e not in known:
                known[e] = name_of(e)
            if known[e] in name:
                return e
        return None

    def there(name: frozenset[str], old: Container = ()) -> bool:
        return find(name, old) is not None

    at = 0
    if ax.attr(row, "AXSelected") and _same_path(opened_folders(panel, side), names[:-1]):
        at = len(names) - 1  # 上次就停在这个文件夹：直接选文件
    else:
        before = set(items(panel, side))
        _select(row)
        _wait(partial(there, names[0], before), SETTLE, sleep)  # 起点本来就选着时不会变：等一会儿照样往下走
    old: set = set()
    for i, name in enumerate(names[at:], at):
        label = path.split("/")[i - len(names)]
        # 先只认刚打开的那一栏里的，免得点到前一栏里同名的；一直没有新的（列表显示会重用行），再认画面上有的
        if not (_wait(partial(there, name, old), SETTLE if old else wait, sleep) or _wait(partial(there, name), wait, sleep)):
            where = " › ".join(path.split("/")[-len(names):][:i]) or "起点"
            raise LiveError(f"选文件窗口里走到「{where}」以后没看到「{label}」")
        target = find(name, old) or find(name)
        if target is None:
            raise LiveError(f"「{label}」刚才还在，转眼不见了：再看一下选文件的窗口")
        last = i == len(names) - 1
        old = set() if last else set(items(panel, side))
        _open(target)
        if last and not _wait(lambda: find_panel(app_el) is None, wait, sleep):
            raise LiveError(f"「{label}」打开了，但选文件的窗口没有关掉：可能这个程序不收这种文件")
        if last:
            return f"选好了文件「{display_name(path)}」，选文件的窗口已经关掉"
    raise LiveError("路径是空的")


PANEL_NOTE = ("现在开着系统的选文件窗口：要选本机的文件用 choose_file（给完整路径），"
              "不要点里面的输入框打路径（那是搜索框）、不要按 Cmd+Shift+G")


class FilePanelMixin:
    """MacApp 的一部分（mixin）：这个程序弹出的选文件窗口。"""
    _pid: int
    _now: dict

    def _upload_folder(self) -> Path | None:
        """自己的浏览器：和它传话的文件夹。别的程序是 None。"""
        _, app = web.browser()
        ours = app is not None and self._pid and getattr(self, "_now", {}).get("bundle") == web.OWN_BROWSER
        return page_upload.folder_of(app, self._pid) if ours and app is not None else None

    def page_wants_file(self) -> bool:
        """自己的浏览器里，网页正在等一个文件（不弹窗口）。"""
        folder = self._upload_folder()
        return folder is not None and bool(page_upload.request_id(folder))

    def _app_element(self):
        return ax.AX.AXUIElementCreateApplication(self._pid) if self._pid else None

    def panel_open(self) -> bool:
        if self.page_wants_file():
            return True
        el = self._app_element()
        return el is not None and find_panel(el) is not None

    def choose_file(self, path: str) -> str:
        folder = self._upload_folder()
        if folder is not None and page_upload.request_id(folder):
            return page_upload.give(folder, path)
        el = self._app_element()
        if el is None:
            raise LiveError("还没有在用的程序，没有选文件的窗口")
        return choose(el, path)
