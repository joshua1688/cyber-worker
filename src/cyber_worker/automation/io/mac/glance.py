"""看一眼用户开着的窗口：在原地截这个窗口自己的像素（被别的窗口挡着也截得到），不搬、不动、不点。
和借窗口（borrow）不同：借是搬进直播窗去操作，看一眼只是读，窗口留在用户那边。"""
from __future__ import annotations

import os
import subprocess
import tempfile

import Quartz

from cyber_worker.automation.io.android.adb import devices_named
from cyber_worker.automation.io.mac import programs
from cyber_worker.automation.live import LiveError
from cyber_worker.automation.recorder import is_studio_title
from cyber_worker.engine.shown import to_model

MIN_SIDE = 120  # 比这小的窗口不算（工具条、菜单栏上的小块）
SHOT_TIMEOUT = 10
BLANK_STD = 2.0  # 灰度标准差小于这个：一整片一个颜色


def _pids(target: str) -> tuple[list[int], str]:
    """这个程序开着的进程号和它显示的名字；手机 / 平板认投屏软件。"""
    raw = target.strip().removesuffix(".app")
    apps = programs.running_named(raw)
    if not apps:
        apps = [a for a in programs.running_apps()
                if raw.casefold() in programs.shown_name(a).casefold()]
    name = programs.shown_name(apps[0]) if apps else raw
    if programs.is_mobile(raw) or name == programs.MOBILE:
        hits = devices_named(raw)
        name = hits[0][1] if len(hits) == 1 else name
    return [int(a.processIdentifier()) for a in apps], name


def find_windows(target: str, window: str = "") -> tuple[list[tuple[int, str]], str]:
    """可能是要看的那些窗口，最像的在前：[(窗口号, 标题)] 和程序名。眼前的、标题对得上的、大的排前面。"""
    pids, name = _pids(target)
    if not pids:
        raise LiveError(f"「{target}」没有开着，看不了" + to_model("照实告诉用户"))
    # 全部窗口（别的桌面上的也算：截窗口自己的像素，不在眼前也截得到），眼前的排前面
    infos = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionAll | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID) or []
    infos = sorted(infos, key=lambda w: not w.get("kCGWindowIsOnscreen"))
    found = []
    for w in infos:  # 从前往后排
        b = w.get("kCGWindowBounds") or {}
        if int(w.get("kCGWindowOwnerPID", 0)) in pids and int(w.get("kCGWindowLayer", 1)) == 0 \
                and b.get("Width", 0) >= MIN_SIDE and b.get("Height", 0) >= MIN_SIDE:
            title = str(w.get("kCGWindowName") or "")
            if not is_studio_title(title):
                found.append((int(w["kCGWindowNumber"]), title, bool(w.get("kCGWindowIsOnscreen")),
                              b.get("Width", 0) * b.get("Height", 0)))
    if not found:
        raise LiveError(f"{name}开着，但没有看得见的窗口（可能最小化了）" + to_model("告诉用户先把它打开"))
    want = window.strip().casefold()
    hits = [f for f in found if want in f[1].casefold()] if want else found
    if not hits:
        titles = "、".join(f"「{f[1] or '没有标题'}」" for f in found)
        raise LiveError(f"{name}没有标题带「{window}」的窗口，开着的有：{titles}")
    hits.sort(key=lambda f: (not f[2], not f[1], -f[3]))  # 眼前的、有标题的、大的先试
    return [(f[0], f[1]) for f in hits], name


def look(target: str, window: str = "") -> tuple[bytes, str, str]:
    """截下要看的那个窗口：(PNG, 程序名, 标题)。截出来一整片一个颜色的（空的帮手窗口）跳过，试下一个。"""
    wins, name = find_windows(target, window)
    error: LiveError | None = None
    for wid, title in wins:
        try:
            data = capture(wid)
        except LiveError as e:
            error = e
            continue
        if not blank(data):
            return data, name, title
    raise error or LiveError(f"{name}的窗口截出来是空的（可能最小化了）" + to_model("告诉用户把它打开再说一次"))


def blank(data: bytes) -> bool:
    """一整片差不多一个颜色：空窗口，没有内容。"""
    import cv2
    import numpy as np
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
    return img is None or float(img.std()) < BLANK_STD


def capture(wid: int) -> bytes:
    """截这个窗口自己的像素（PNG），不截阴影。"""
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        subprocess.run(["screencapture", "-x", "-o", f"-l{wid}", path], check=True, timeout=SHOT_TIMEOUT,
                       capture_output=True)
        with open(path, "rb") as f:
            data = f.read()
    except (OSError, subprocess.SubprocessError) as e:
        raise LiveError("截不到这个窗口（可能最小化了，或者没有屏幕录制权限）" + to_model("告诉用户把它打开再说一次")) from e
    finally:
        os.unlink(path)
    if not data:
        raise LiveError("截不到这个窗口（可能最小化了，或者没有屏幕录制权限）" + to_model("告诉用户把它打开再说一次"))
    return data
