"""MacApp 的一部分（mixin）：借来的窗口跟着程序的变化走。

程序自己会换窗口：点了「打开另一个小程序」冒出新窗口，有的程序关掉旧窗口重建一个（大小、位置都变了，常常回到用户的主屏幕）。
每次看画面前对一遍：借的那个没了就认回同标题的；新冒出来的也搬进直播窗、接着用它，还的时候放回它出现的地方。
认不出来就停下说清楚，不在用户的屏幕上动手。"""

from __future__ import annotations

import time
from typing import Any

from CoreFoundation import CFEqual

from cyber_worker.automation.agent.base import WindowGone
from cyber_worker.automation.io.mac import ax, programs

WINDOWS_WAIT = 5.0  # 窗口就在屏幕上、系统一时没给出来：最多等这么久（秒）
FOLLOW_MIN = (200.0, 150.0)  # 比这小的窗口（提示条、悬浮小块）不算新窗口，不搬
POPOVER_SHARE = 0.8  # 弹出的卡片最多占原来窗口这么大
NEW_EDGE = 40.0  # 换出来的新窗口比虚拟屏还大时，离边留多少
WINDOW_GONE = "借来的窗口不在了（可能被关掉了）。现在画面上没有能操作的窗口：用 ask_user 告诉用户，问要不要重新借"


def same_window(a, b) -> bool:
    """同一个窗口：AX 每次取回来的是新对象，要按内容比（CFEqual）。"""
    if a is b:
        return True
    try:
        return a is not None and b is not None and bool(CFEqual(a, b))
    except (TypeError, ValueError):  # 不是 AX 对象
        return False


def big_enough(win) -> bool:
    frame = ax.frame_of(win)
    return frame is not None and frame[2] >= FOLLOW_MIN[0] and frame[3] >= FOLLOW_MIN[1]


def pops_over(frame, parent) -> bool:
    """弹出的卡片、菜单（popover）：就开在原来那个窗口上面，比它小。这种一搬动、一失去焦点就自己关掉。"""
    if frame is None or parent is None or frame[2] * frame[3] >= parent[2] * parent[3] * POPOVER_SHARE:
        return False
    x, y = frame[0] + frame[2] / 2, frame[1] + frame[3] / 2
    return parent[0] <= x <= parent[0] + parent[2] and parent[1] <= y <= parent[1] + parent[3]


def windows_of(apps) -> list:
    """这些程序开着的窗口：（程序, 窗口, 标题）。"""
    return [(a, w, str(ax.attr(w, "AXTitle") or "")) for a in apps
            for w in ax.attr(ax.AX.AXUIElementCreateApplication(int(a.processIdentifier())), "AXWindows") or []
            if ax.attr(w, "AXRole") == "AXWindow"]


def windows_ready(apps) -> list:
    """程序开着的窗口。屏幕上明明显示着、辅助功能却一个都没报（程序正忙、屏幕正在重新排的那一下）：等它报出来。"""
    until = time.monotonic() + WINDOWS_WAIT
    while not (found := windows_of(apps)) and time.monotonic() < until \
            and programs.on_screen([int(a.processIdentifier()) for a in apps]):
        time.sleep(0.2)
    return found


class BorrowedMixin:
    """借来的窗口：认回重建的、把新冒出来的搬进直播窗。"""

    _now: dict
    _opened: list[dict]
    _screen_at: tuple[float, float] | None
    _pid: int
    _win: Any

    def _use(self, mine: dict) -> None:
        raise NotImplementedError

    def move_to(self, x: float, y: float) -> tuple[float, float, float, float]:
        raise NotImplementedError

    def _follow_replaced(self) -> None:
        """自己开的程序：正在用的窗口没了、程序另开了一个（登录窗口换成主窗口），认最大的那个，搬到直播窗正中。
        旧窗口还在（只是一时没回应）、新窗口还没出来：不动，下次看画面再对。"""
        mine = self._now
        if self._win is None or not mine.get("app") or ax.attr(self._win, "AXRole") is not None:
            return
        found = windows_ready([mine["app"]])
        if any(same_window(f[1], self._win) for f in found):
            return
        sized = [(frame, f[1]) for f in found if big_enough(f[1]) and (frame := ax.frame_of(f[1])) is not None]
        if not sized:
            return
        frame, win = max(sized, key=lambda x: x[0][2] * x[0][3])
        at, screen = self._screen_at, getattr(self, "dress_screen", None)
        mine.update(win=win, home=None, size=None)
        self._use(mine)
        if screen:  # 新窗口大小不一样：按它自己的大小居中
            at = (screen[0] + max(NEW_EDGE, (screen[2] - frame[2]) / 2), screen[1] + max(NEW_EDGE, (screen[3] - frame[3]) / 2))
        if at:
            self.move_to(*at)

    def _follow_borrowed(self) -> None:
        mine = self._now
        apps = mine.get("apps") or [mine["app"]]
        ours = [m for m in self._opened if m.get("borrowed") and (m.get("apps") or [m["app"]]) is apps]
        known = [*mine.get("others", ()), *(m["win"] for m in ours)]
        until = time.monotonic() + WINDOWS_WAIT
        while True:
            found = windows_ready(apps)
            fresh = [f for f in found
                     if not any(same_window(f[1], k) for k in known) and big_enough(f[1])]
            listed = any(same_window(f[1], mine["win"]) for f in found)
            if (listed or fresh or ax.attr(mine["win"], "AXRole") is not None or time.monotonic() >= until
                    or not programs.on_screen([int(a.processIdentifier()) for a in apps])):
                break
            time.sleep(0.2)  # 只报出了提示条这类小窗，借的那个还显示着：程序正忙，等它报出来
        at = self._screen_at
        if not listed and ax.attr(mine["win"], "AXRole") is None:  # 借的那个窗口没了：程序重建了一个，或者被关了
            self._opened = [m for m in self._opened if not m.get("popover") or m is mine]
            back = next((m for m in reversed(ours) if m is not mine and any(same_window(f[1], m["win"]) for f in found)), None)
            if back is not None and not fresh:  # 弹出的卡片、另开的小窗口收起来了：回到还开着的那个窗口
                self._opened = [m for m in self._opened if m is not mine]
                self._use(back)
                return
            same = [f for f in fresh if f[2] == mine.get("title")]
            if not (same or fresh):
                self._opened = [m for m in self._opened if m is not mine]
                self._now, self._pid, self._win, self._screen_at = {}, 0, None, None
                raise WindowGone(WINDOW_GONE)
            app, win, title = (same or fresh)[0]
            fresh = [f for f in fresh if f[1] is not win]
            mine.update(app=app, pid=int(app.processIdentifier()), win=win, title=title, home=None, size=None)
            self._use(mine)
            if at:
                self.move_to(*at)
        parent = ax.frame_of(mine["win"])
        for app, win, title in fresh:  # 刚点出来的新窗口：接着在它上面做
            popover = pops_over(ax.frame_of(win), parent)
            new = {**mine, "app": app, "pid": int(app.processIdentifier()), "win": win, "title": title,
                   "home": None, "size": None, "at": None, "popover": popover}
            self._opened.append(new)
            self._use(new)
            if at and not popover:
                self.move_to(*at)  # 第一次搬时记下它出现的地方，还的时候放回去


OUR_VENDOR = 0xC0DE  # 自己建的虚拟屏（display.py 里设的厂商号）


def real_screens() -> list[tuple[float, float, float, float]]:
    """用户真正的屏幕（不算自己建的虚拟屏）：全局坐标（点）。"""
    import Quartz
    err, ids, n = Quartz.CGGetActiveDisplayList(16, None, None)
    out = []
    for i in (ids or [])[:n] if not err else []:
        if Quartz.CGDisplayVendorNumber(i) == OUR_VENDOR:
            continue
        b = Quartz.CGDisplayBounds(i)
        out.append((b.origin.x, b.origin.y, b.size.width, b.size.height))
    return out


def home_turned(home: tuple[float, float] | None, size: tuple[float, float], now: tuple[float, float, float, float] | None,
                ) -> tuple[tuple[float, float] | None, tuple[float, float]]:
    """借走以后设备转了方向（借时横着、还时竖着）：原来的位置和大小也绕中心转 90 度，不然会按旧方向挤成一小条。"""
    if now is None or (now[2] > now[3]) == (size[0] > size[1]):
        return home, size
    w, h = size
    return ((home[0] + (w - h) / 2, home[1] + (h - w) / 2) if home else None), (h, w)


def home_on_screen(home: tuple[float, float] | None, size: tuple[float, float] | None,
                   screens: list[tuple[float, float, float, float]]) -> tuple[float, float] | None:
    """窗口放回哪：原来的位置在用户的屏幕上就照旧；不在（借的时候它就停在虚拟屏上：上次没放回、工作室重启过），
    放到主屏幕中间，不能还到一块看不见的屏上。没有屏幕信息时照旧。"""
    if not screens:
        return home
    if home is not None and any(x <= home[0] + 20 < x + w and y <= home[1] + 10 < y + h for x, y, w, h in screens):
        return home
    x, y, w, h = screens[0]
    ww, wh = size or (min(w, 800.0), min(h, 600.0))
    return (x + max(0.0, (w - ww) / 2), y + max(0.0, (h - wh) / 2))
