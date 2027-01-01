"""截用户桌面（macOS）：一整块屏、某个程序的窗口、眼前最前面的窗口。都回（PNG, 名字, 要补的一句）。"""
from __future__ import annotations

import os
import subprocess
import tempfile

import Quartz

from cyber_worker.automation import permissions
from cyber_worker.automation.io.mac import glance
from cyber_worker.automation.io.mac.display import VENDOR
from cyber_worker.automation.live import LiveError
from cyber_worker.automation.recorder import is_studio_title
from cyber_worker.engine.shown import to_model

NO_PERMISSION = "截不到屏幕（可能没有屏幕录制权限）"


def user_displays() -> list[tuple[float, float, float, float]]:
    """用户自己的屏（助手的虚拟屏不算），鼠标在的那块排第一，其余从左到右。"""
    out = []
    at = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    for d in Quartz.CGGetActiveDisplayList(32, None, None)[1]:
        if Quartz.CGDisplayVendorNumber(d) == VENDOR:
            continue
        b = Quartz.CGDisplayBounds(d)
        out.append((b.origin.x, b.origin.y, b.size.width, b.size.height))
    return sorted(out, key=lambda r: (not (r[0] <= at.x < r[0] + r[2] and r[1] <= at.y < r[1] + r[3]), r[0]))


def screen(number: int = 0) -> tuple[bytes, str, str]:
    """number：第几块屏（从左数，1 起）；0 = 鼠标在的那块。"""
    rects = user_displays()
    if not rects:
        raise LiveError(NO_PERMISSION)
    if number > len(rects):
        raise LiveError(f"只接了 {len(rects)} 块屏，没有第 {number} 块")
    x, y, w, h = sorted(rects)[number - 1] if number > 0 else rects[0]
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        subprocess.run(["screencapture", "-x", f"-R{x:.0f},{y:.0f},{w:.0f},{h:.0f}", path], check=True,
                       timeout=glance.SHOT_TIMEOUT, capture_output=True)
        with open(path, "rb") as f:
            data = f.read()
    except (OSError, subprocess.SubprocessError) as e:
        raise LiveError(NO_PERMISSION + to_model("告诉用户" + permissions.how_to_open(permissions.SCREEN))) from e
    finally:
        os.unlink(path)
    if not data:
        raise LiveError(NO_PERMISSION + to_model("告诉用户" + permissions.how_to_open(permissions.SCREEN)))
    more = f"。接了 {len(rects)} 块屏，截的是{f'从左数第 {number} 块' if number else '鼠标在的那块'}" if len(rects) > 1 else ""
    return data, "全屏", more


def window(program: str, title: str = "") -> tuple[bytes, str, str]:
    data, name, shown = glance.look(program, title)
    return data, f"{name}「{shown}」" if shown else name, ""


def front() -> tuple[bytes, str, str]:
    """用户眼前最前面的窗口：跳过工作室自己的（用户正对着它说话）和助手虚拟屏上的。"""
    rects = user_displays()
    infos = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID) or []
    for w in infos:  # 从前往后排
        b = w.get("kCGWindowBounds") or {}
        title, width, height = str(w.get("kCGWindowName") or ""), b.get("Width", 0), b.get("Height", 0)
        cx, cy = b.get("X", 0) + width / 2, b.get("Y", 0) + height / 2
        if int(w.get("kCGWindowLayer", 1)) != 0 or min(width, height) < glance.MIN_SIDE or is_studio_title(title) \
                or not any(x <= cx < x + rw and y <= cy < y + rh for x, y, rw, rh in rects):
            continue
        data = glance.capture(int(w["kCGWindowNumber"]))
        if not glance.blank(data):
            name = str(w.get("kCGWindowOwnerName") or "")
            return data, f"{name}「{title}」" if title else name, ""
    raise LiveError("没看到开着的窗口" + to_model("问用户要截哪个程序"))
