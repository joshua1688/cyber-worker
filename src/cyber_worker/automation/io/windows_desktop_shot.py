"""截用户桌面（Windows）：和 io/mac/desktop_shot 同样的三个函数，都回（PNG, 名字, 要补的一句）。"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

import cv2
import numpy as np

from cyber_worker.automation.io.base import CalibrationError, WindowGeometry, WindowInfo
from cyber_worker.automation.io.windows import WinScreenIO, find_window, geometry_of, list_windows, user32
from cyber_worker.automation.live import LiveError
from cyber_worker.automation.recorder import is_studio_title
from cyber_worker.engine.shown import to_model


def _png(img: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", img[:, :, :3])
    if not ok:
        raise LiveError("截图存不了")
    return buf.tobytes()


def user_displays() -> list[tuple[int, int, int, int]]:
    """每块屏（物理像素：左、上、宽、高），鼠标在的那块排第一，其余从左到右。"""
    out: list[tuple[int, int, int, int]] = []

    @ctypes.WINFUNCTYPE(  # type: ignore[attr-defined]
        wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    def each(_monitor, _dc, rect, _data):
        r = rect.contents
        out.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True

    user32.EnumDisplayMonitors(None, None, each, 0)
    at = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(at))
    return sorted(out, key=lambda r: (not (r[0] <= at.x < r[0] + r[2] and r[1] <= at.y < r[1] + r[3]), r[0]))


def screen(number: int = 0) -> tuple[bytes, str, str]:
    """number：第几块屏（从左数，1 起）；0 = 鼠标在的那块。"""
    rects = user_displays()
    if not rects or number > len(rects):
        raise LiveError(f"只接了 {len(rects)} 块屏，没有第 {number} 块")
    x, y, w, h = sorted(rects)[number - 1] if number > 0 else rects[0]
    img = WinScreenIO().capture(WindowGeometry(x, y, w, h, scale=1.0))
    more = f"。接了 {len(rects)} 块屏，截的是{f'从左数第 {number} 块' if number else '鼠标在的那块'}" if len(rects) > 1 else ""
    return _png(img), "全屏", more


def _shoot(info: WindowInfo) -> tuple[bytes, str, str]:
    hwnd = find_window(info.app, info.title or None)
    if not hwnd:
        raise LiveError(f"「{info.app}」的窗口找不到了" + to_model("告诉用户把它打开再说一次"))
    try:
        img = WinScreenIO().capture(geometry_of(hwnd))
    except CalibrationError as e:
        raise LiveError(str(e)) from e
    return _png(img), f"{info.app}「{info.title}」" if info.title else info.app, ""


def window(program: str, title: str = "") -> tuple[bytes, str, str]:
    raw, want = program.strip().removesuffix(".exe").casefold(), title.strip().casefold()
    found = [w for w in list_windows() if not is_studio_title(w.title) and not w.minimized
             and (raw in w.app.casefold() or raw in w.title.casefold()) and want in w.title.casefold()]
    if not found:
        raise LiveError(f"「{program}」没有开着的窗口，截不了" + to_model("照实告诉用户"))
    return _shoot(found[0])


def front() -> tuple[bytes, str, str]:
    for w in list_windows():  # 最上层的在前
        if not w.minimized and not is_studio_title(w.title):
            return _shoot(w)
    raise LiveError("没看到开着的窗口" + to_model("问用户要截哪个程序"))
