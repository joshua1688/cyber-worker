"""Windows：程序自带的图标（PNG）。

先后：程序打开着 → 它是应用包（商店 / MSIX 应用）就用包里的 logo，否则取 exe 里的图标；
没打开 → 按「App Paths」注册表和 PATH 找到 exe 再取。
新式应用的窗口属于 ApplicationFrameHost.exe，要顺着标题找到窗口里真正的应用进程，
不能拿 ApplicationFrameHost 自己的图标。

挑 logo、像素转 PNG 这两段不碰 Win32，其他系统上也能测；Win32 调用只在函数里加载。
"""

from __future__ import annotations

import ctypes
import importlib
import io
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from PIL import Image

ICON_PX = 256
FRAME_HOST = "applicationframehost.exe"
CORE_WINDOW = "Windows.UI.Core.CoreWindow"
LOGO_ATTRS = ("Square44x44Logo", "Square150x150Logo", "Logo")  # 44 是任务栏 / 开始菜单用的应用图标
_SCALE = re.compile(r"\.scale-(\d+)$", re.I)
_TARGET = re.compile(r"\.targetsize-(\d+)(_altform-(?:lightunplated|unplated))?$", re.I)


def exe_name(app: str) -> str:
    return app if app.lower().endswith(".exe") else app + ".exe"


# ---------- 不碰 Win32 的部分 ----------

def manifest_logo(xml: str, exe: str | None = None) -> str | None:
    """AppxManifest.xml → 应用图标的相对路径（如 Assets\\AppList.png）。
    一个包里有几个应用时，取 Executable 对得上 exe 的那个，否则第一个。"""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    apps = [e for e in root.iter() if e.tag.rsplit("}", 1)[-1] == "Application"]
    if exe:
        same = [a for a in apps if os.path.basename(a.get("Executable", "")).lower() == exe.lower()]
        apps = same or apps
    for app in apps:
        for el in app.iter():
            if el.tag.rsplit("}", 1)[-1] != "VisualElements":
                continue
            for attr in LOGO_ATTRS:
                if el.get(attr):
                    return el.get(attr)
    for el in root.iter():  # 没有应用的包（极少）：包自己的 Logo
        if el.tag.rsplit("}", 1)[-1] == "Logo" and el.text:
            return el.text.strip()
    return None


def pick_logo(folder: Path, rel: str) -> Path | None:
    """清单里写的是不带尺寸的名字，磁盘上是一组变体（.targetsize-256_altform-unplated.png、.scale-200.png…）。
    挑最大的；同样大小时不带底色的（unplated）优先；高对比度主题的不要。"""
    rel_path = Path(rel.replace("\\", "/"))
    where = folder / rel_path.parent
    stem, suffix = rel_path.stem.lower(), rel_path.suffix.lower()
    if not where.is_dir():
        return None
    best: tuple[tuple[int, int], Path] | None = None
    for f in where.iterdir():
        name = f.name.lower()
        if not name.endswith(suffix) or not name.startswith(stem) or "contrast-" in name:
            continue
        rest = name[len(stem):-len(suffix)] if suffix else name[len(stem):]
        if rest == "":
            score = (0, 0)
        elif m := _TARGET.search(rest):
            size = int(m.group(1))
            form = m.group(2) or ""
            score = (size, 2 if form.lower().endswith("_altform-unplated") else 1 if form else 0)
        elif m := _SCALE.search(rest):
            score = (44 * int(m.group(1)) // 100, 0)  # scale-200 的 44 图标是 88 像素
        else:
            continue
        if best is None or score > best[0]:
            best = (score, f)
    return best[1] if best else None


def bgra_png(bgra: bytes, width: int, height: int, mask: bytes | None = None) -> bytes:
    """图标位图（自上而下、每像素 BGRA）→ PNG。老图标没有透明通道时用掩码：掩码黑 = 不透明。"""
    img = Image.frombuffer("RGBA", (width, height), bgra, "raw", "BGRA", 0, 1)
    if img.getchannel("A").getextrema()[1] == 0 and mask is not None:
        keep = Image.frombuffer("RGBA", (width, height), mask, "raw", "BGRA", 0, 1).convert("L")
        img.putalpha(keep.point(lambda v: 255 if v < 128 else 0))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


# ---------- Win32 ----------

def app_icon(app: str, title: str | None = None) -> bytes | None:
    """程序名（QQ、notepad、ApplicationFrameHost）→ PNG；找不到、只有系统默认图标都返回 None。"""
    exe = exe_name(app).lower()
    if exe == FRAME_HOST:
        pid = _hosted_pid(title) if title else None
        return _package_icon(pid) if pid else None
    running = _running(exe)
    for pid, _ in running:
        icon = _package_icon(pid)
        if icon:
            return icon
    path = running[0][1] if running else _installed(exe)
    return _exe_icon(path) if path else None


def _dll(name: str):
    return getattr(ctypes, "WinDLL")(name, use_last_error=True)  # noqa: B009 —— 别的系统上 ctypes 没有它，类型检查会报


def _wintypes():
    from ctypes import wintypes

    return wintypes


def _user32():
    w = _wintypes()
    u = _dll("user32")
    u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
    u.GetWindowTextLengthW.argtypes = [w.HWND]
    u.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
    u.IsWindowVisible.argtypes = [w.HWND]
    u.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
    u.PrivateExtractIconsW.argtypes = [w.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       ctypes.POINTER(w.HICON), ctypes.c_void_p, w.UINT, w.UINT]
    u.PrivateExtractIconsW.restype = w.UINT
    u.DestroyIcon.argtypes = [w.HICON]
    u.GetIconInfo.argtypes = [w.HICON, ctypes.c_void_p]
    u.GetDC.argtypes = [w.HWND]
    u.GetDC.restype = w.HDC
    u.ReleaseDC.argtypes = [w.HWND, w.HDC]
    return u


def _gdi32():
    w = _wintypes()
    g = _dll("gdi32")
    g.GetObjectW.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p]
    g.GetDIBits.argtypes = [w.HDC, w.HBITMAP, w.UINT, w.UINT, ctypes.c_void_p, ctypes.c_void_p, w.UINT]
    g.DeleteObject.argtypes = [w.HANDLE]
    return g


def _process_path(pid: int) -> str:
    w = _wintypes()
    kernel32 = _dll("kernel32")
    kernel32.OpenProcess.restype = w.HANDLE
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = w.DWORD(len(buf))
        ok = kernel32.QueryFullProcessImageNameW(w.HANDLE(h), 0, buf, ctypes.byref(size))
        return buf.value if ok else ""
    finally:
        kernel32.CloseHandle(w.HANDLE(h))


def _running(exe: str) -> list[tuple[int, str]]:
    """这个 exe 正在跑的进程（pid, 完整路径）。"""
    w = _wintypes()
    pids = (w.DWORD * 4096)()
    needed = w.DWORD()
    if not _dll("kernel32").K32EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(needed)):
        return []
    out = []
    for pid in pids[: needed.value // ctypes.sizeof(w.DWORD)]:
        path = _process_path(pid) if pid else ""
        if path and os.path.basename(path).lower() == exe:
            out.append((int(pid), path))
    return out


def _installed(exe: str) -> str | None:
    """没打开的程序：App Paths 注册表（安装程序登记的位置），再 PATH。"""
    winreg: Any = importlib.import_module("winreg")  # 只有 Windows 有

    key = rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{exe}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            path = winreg.QueryValue(hive, key).strip('"')
        except OSError:
            continue
        if path and os.path.isfile(os.path.expandvars(path)):
            return os.path.expandvars(path)
    buf = ctypes.create_unicode_buffer(1024)
    if _dll("kernel32").SearchPathW(None, exe, None, len(buf), buf, None):
        return buf.value
    return None


def _package_icon(pid: int) -> bytes | None:
    """应用包里的 logo；不是应用包的进程返回 None。"""
    w = _wintypes()
    kernel32 = _dll("kernel32")
    kernel32.OpenProcess.restype = w.HANDLE
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return None
    try:
        size = ctypes.c_uint32(0)
        kernel32.GetPackageFullName(w.HANDLE(h), ctypes.byref(size), None)
        if not size.value:
            return None  # APPMODEL_ERROR_NO_PACKAGE：普通 exe
        name = ctypes.create_unicode_buffer(size.value)
        if kernel32.GetPackageFullName(w.HANDLE(h), ctypes.byref(size), name):
            return None
    finally:
        kernel32.CloseHandle(w.HANDLE(h))
    size = ctypes.c_uint32(0)
    kernel32.GetPackagePathByFullName(name.value, ctypes.byref(size), None)
    folder = ctypes.create_unicode_buffer(max(size.value, 1))
    if not size.value or kernel32.GetPackagePathByFullName(name.value, ctypes.byref(size), folder):
        return None
    root = Path(folder.value)
    try:
        rel = manifest_logo((root / "AppxManifest.xml").read_text(encoding="utf-8"),
                            os.path.basename(_process_path(pid)))
        logo = pick_logo(root, rel) if rel else None
        return logo.read_bytes() if logo else None
    except OSError:
        return None


def _hosted_pid(title: str) -> int | None:
    """标题里有 title 的 ApplicationFrameHost 窗口 → 里面那个应用的进程。"""
    w = _wintypes()
    user32 = _user32()
    proc = getattr(ctypes, "WINFUNCTYPE")(w.BOOL, w.HWND, w.LPARAM)  # noqa: B009 —— 同上
    user32.EnumWindows.argtypes = [proc, w.LPARAM]
    user32.EnumChildWindows.argtypes = [w.HWND, proc, w.LPARAM]

    def pid_of(hwnd) -> int:
        pid = w.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    frames: list = []

    def each(hwnd, _):
        n = user32.GetWindowTextLengthW(hwnd)
        if n and user32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if title in buf.value and os.path.basename(_process_path(pid_of(hwnd))).lower() == FRAME_HOST:
                frames.append(hwnd)
        return True

    user32.EnumWindows(proc(each), 0)
    for frame in frames:
        host = pid_of(frame)
        found: list[int] = []

        def child(hwnd, _, host=host, found=found):
            cls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            if cls.value == CORE_WINDOW and pid_of(hwnd) != host:
                found.append(pid_of(hwnd))
                return False
            return True

        user32.EnumChildWindows(frame, proc(child), 0)
        if found:
            return found[0]
    return None  # 最小化时里面的应用窗口会脱开，这时认不出来


def _exe_icon(path: str) -> bytes | None:
    """exe / dll 里的第一个图标，按 256 取（小图标会被放大）；没有图标资源返回 None（不要系统默认的）。"""
    w = _wintypes()
    user32, gdi32 = _user32(), _gdi32()
    hicon = w.HICON()
    got = user32.PrivateExtractIconsW(path, 0, ICON_PX, ICON_PX, ctypes.byref(hicon), None, 1, 0)
    if got in (0, 0xFFFFFFFF) or not hicon:
        return None
    try:
        return _hicon_png(user32, gdi32, hicon)
    finally:
        user32.DestroyIcon(hicon)


def _hicon_png(user32, gdi32, hicon) -> bytes | None:
    w = _wintypes()

    class IconInfo(ctypes.Structure):
        _fields_ = [("fIcon", w.BOOL), ("xHotspot", w.DWORD), ("yHotspot", w.DWORD),
                    ("hbmMask", w.HBITMAP), ("hbmColor", w.HBITMAP)]

    class Bitmap(ctypes.Structure):
        _fields_ = [("bmType", w.LONG), ("bmWidth", w.LONG), ("bmHeight", w.LONG), ("bmWidthBytes", w.LONG),
                    ("bmPlanes", w.WORD), ("bmBitsPixel", w.WORD), ("bmBits", ctypes.c_void_p)]

    class BitmapInfoHeader(ctypes.Structure):
        _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD),
                    ("biBitCount", w.WORD), ("biCompression", w.DWORD), ("biSizeImage", w.DWORD),
                    ("biXPelsPerMeter", w.LONG), ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD),
                    ("biClrImportant", w.DWORD)]

    info = IconInfo()
    if not user32.GetIconInfo(hicon, ctypes.byref(info)):
        return None
    try:
        if not info.hbmColor:
            return None  # 只有掩码的黑白老图标，不要
        bm = Bitmap()
        gdi32.GetObjectW(info.hbmColor, ctypes.sizeof(bm), ctypes.byref(bm))
        width, height = bm.bmWidth, bm.bmHeight
        header = BitmapInfoHeader(ctypes.sizeof(BitmapInfoHeader), width, -height, 1, 32, 0)  # 负高 = 自上而下
        hdc = user32.GetDC(None)
        try:
            def bits(hbm) -> bytes:
                buf = ctypes.create_string_buffer(width * height * 4)
                gdi32.GetDIBits(hdc, hbm, 0, height, buf, ctypes.byref(header), 0)
                return buf.raw

            color = bits(info.hbmColor)
            mask = bits(info.hbmMask) if info.hbmMask else None
        finally:
            user32.ReleaseDC(None, hdc)
        return bgra_png(color, width, height, mask)
    finally:
        for hbm in (info.hbmColor, info.hbmMask):
            if hbm:
                gdi32.DeleteObject(hbm)
