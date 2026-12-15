"""MacApp 的一部分（mixin）：借来的窗口跟着程序的变化走。

程序自己会换窗口：点了「打开另一个小程序」冒出新窗口，有的程序关掉旧窗口重建一个（大小、位置都变了，常常回到用户的主屏幕）。
每次看画面前对一遍：借的那个没了就认回同标题的；新冒出来的也搬进直播窗、接着用它，还的时候放回它出现的地方。
认不出来就停下说清楚，不在用户的屏幕上动手。"""

from __future__ import annotations

from typing import Any

from CoreFoundation import CFEqual

from cyber_worker.flow.io.mac import ax
from cyber_worker.flow.live import LiveError

FOLLOW_MIN = (200.0, 150.0)  # 比这小的窗口（提示条、悬浮小块）不算新窗口，不搬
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


def windows_of(apps) -> list:
    """这些程序开着的窗口：（程序, 窗口, 标题）。"""
    return [(a, w, str(ax.attr(w, "AXTitle") or "")) for a in apps
            for w in ax.attr(ax.AX.AXUIElementCreateApplication(int(a.processIdentifier())), "AXWindows") or []
            if ax.attr(w, "AXRole") == "AXWindow"]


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

    def _follow_borrowed(self) -> None:
        mine = self._now
        apps = mine.get("apps") or [mine["app"]]
        ours = [m for m in self._opened if m.get("borrowed") and (m.get("apps") or [m["app"]]) is apps]
        known = [*mine.get("others", ()), *(m["win"] for m in ours)]
        fresh = [f for f in windows_of(apps)
                 if not any(same_window(f[1], k) for k in known) and big_enough(f[1])]
        at = self._screen_at
        if ax.attr(mine["win"], "AXRole") is None:  # 借的那个窗口没了：程序重建了一个，或者被关了
            same = [f for f in fresh if f[2] == mine.get("title")]
            if not (same or fresh):
                self._opened = [m for m in self._opened if m is not mine]
                self._now, self._pid, self._win, self._screen_at = {}, 0, None, None
                raise LiveError(WINDOW_GONE)
            app, win, title = (same or fresh)[0]
            fresh = [f for f in fresh if f[1] is not win]
            mine.update(app=app, pid=int(app.processIdentifier()), win=win, title=title, home=None, size=None)
            self._use(mine)
            if at:
                self.move_to(*at)
        for app, win, title in fresh:  # 刚点出来的新窗口：接着在它上面做
            new = {**mine, "app": app, "pid": int(app.processIdentifier()), "win": win, "title": title,
                   "home": None, "size": None, "at": None}
            self._opened.append(new)
            self._use(new)
            if at:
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
