"""程序：按名字找到程序、后台启动、藏起 / 退出，记下自己开过的程序（工作室重启时收拾）。"""

from __future__ import annotations

import json
import os
import plistlib
import re
import subprocess
import time
from pathlib import Path

import Quartz
from AppKit import NSRunningApplication, NSWorkspace
from Foundation import NSBundle

from cyber_worker.automation.io.android.adb import device_labels
from cyber_worker.automation.io.mac import ax
from cyber_worker.automation.io.mac.web import (
    browser,
)
from cyber_worker.engine import fuzzy

QUIT_WAIT = 5.0  # 关掉等它退干净的时间，过了就强制退


def launch(bundle: str, new: bool = False) -> None:
    """在后台启动一个程序（不抢焦点）。助手自己的浏览器不在「应用程序」里，按路径开。
    new：另开一份（-n），不交给已经在跑的那一份。"""
    own, app = browser()
    subprocess.run(["open", "-g", *(["-n"] if new else []),
                    *(["-a", str(app)] if bundle == own and app is not None else ["-b", bundle])], capture_output=True)


# 自己装的、不是 Mac 程序包的进程：给人看的名字（它们的窗口标题和进程名改不了）
MOBILE = "移动设备"  # 投屏窗口的名字：手机还是平板、叫什么，从设备上读（adb.device_label）
MOBILE_WORDS = ("移动设备", "平板", "手机")  # 用户、模型对它的叫法
SHOWN_NAMES = {"scrcpy": MOBILE}  # 投屏过来的真手机 / 平板：指针类型 touch（app_touch）


def is_mobile(name: str) -> bool:
    """说的是投屏的手机 / 平板（「平板」「手机（vivo Pad3 Pro）」「移动设备」）。"""
    return re.sub(r"（[^（）]*）$", "", name.strip()).casefold() in MOBILE_WORDS


def shown_name(app) -> str:
    raw = str(app.localizedName() or "")
    return SHOWN_NAMES.get(raw, raw)


def running_apps() -> list:
    """现在开着的程序。NSWorkspace 的名单只在主线程的消息循环里更新（工作室没有这个循环），工作室开着以后才打开的
    程序不在里面：再从窗口列表里拿进程号，逐个问系统。"""
    apps = [a for a in NSWorkspace.sharedWorkspace().runningApplications() if not ended(a)]
    known = {int(a.processIdentifier()) for a in apps}
    for pid in window_pids() - known:
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None and not ended(app):
            apps.append(app)
    return apps


def window_pids() -> set[int]:
    """有窗口的进程（别的桌面上、缩起来的也算）。"""
    rows = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID) or []
    return {int(w.get("kCGWindowOwnerPID", 0)) for w in rows} - {0}


def running_named(name: str) -> list:
    """按显示名找开着的程序（装在别的程序里面的帮手程序也算，mdfind 找不到它们，比如微信的「小程序」；
    投屏软件这类没有程序包的进程按 SHOWN_NAMES 里的名字也认）。"""
    want = MOBILE.casefold() if is_mobile(name) else name.strip().casefold()  # 「平板（vivo Pad3 Pro）」按「移动设备」认
    found = [a for a in running_apps()
             if want in (str(a.localizedName() or "").casefold(), shown_name(a).casefold())]
    if found:
        return found
    # 没有程序包、窗口列表里也还没有的进程：按进程名找
    return [a for raw, shown in SHOWN_NAMES.items() if shown.casefold() == want for pid in pids_named(raw)
            if (a := NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)) is not None and not ended(a)]


def pids_named(process: str) -> list[int]:
    try:
        out = subprocess.run(["pgrep", "-x", process], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [int(x) for x in out.split() if x.isdigit()]


def windows_elsewhere(pids: list[int]) -> list[str]:
    """这些进程在别的桌面上（或全屏）的窗口标题：辅助功能只报当前桌面的窗口，窗口列表里还看得到它们。"""
    return [str(w["kCGWindowName"]) for w in listed_windows(pids)
            if w.get("kCGWindowName") and not w.get("kCGWindowIsOnscreen") and on_a_desktop(int(w["kCGWindowNumber"]))]


def on_screen(pids: list[int]) -> bool:
    """这些进程有窗口正显示在屏幕上（按窗口列表）。"""
    return any(w.get("kCGWindowIsOnscreen") for w in listed_windows(pids))


def listed_windows(pids: list[int]) -> list[dict]:
    import Quartz
    rows = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID) or []
    return [w for w in rows if w.get("kCGWindowOwnerPID") in pids and w.get("kCGWindowLayer") == 0
            and float(w["kCGWindowBounds"]["Height"]) >= SMALLEST_WINDOW]


ALL_SPACES = 7  # 当前的、别的、全屏的桌面都算


def on_a_desktop(number: int) -> bool:
    """这个窗口属于某个桌面。程序自己藏着备用的窗口也在窗口列表里，但不属于任何桌面。查不了时当作属于。"""
    import ctypes

    import objc
    from Foundation import NSArray
    try:
        sky = ctypes.CDLL("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight")
        spaces_for = sky.SLSCopySpacesForWindows
    except (OSError, AttributeError):
        return True
    spaces_for.restype = ctypes.c_void_p
    spaces_for.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    wanted = NSArray.arrayWithObject_(number)
    got = spaces_for(sky.SLSMainConnectionID(), ALL_SPACES, objc.pyobjc_id(wanted))
    if not got:
        return True
    spaces = objc.objc_object(c_void_p=got)
    count = len(spaces)
    ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation").CFRelease(ctypes.c_void_p(got))
    return count > 0


SMALLEST_WINDOW = 100  # 再矮的是菜单栏、提示条这类，不算窗口


def open_programs() -> list[str]:
    """用户电脑上开着的程序（程序坞里亮着的那些），按名字，给模型对照用户说的「把某某搬进直播窗」。
    自己没窗口、窗口挂在别的程序名下的帮手写明在哪（「小程序（窗口在微信里）」）。
    只要名字，不带窗口标题（标题里常有聊天对象的名字）。"""
    apps = [a for a in running_apps() if a.activationPolicy() == 0]
    names = {str(a.bundleIdentifier() or ""): str(a.localizedName() or "") for a in apps}
    out: list[str] = []
    mirrored = False
    for a in apps:
        name = shown_name(a)
        if name == MOBILE:
            mirrored = True
            continue
        host = host_bundle(a)
        line = f"{name}（窗口在{names[host]}里）" if host and names.get(host) else name
        if name and line not in out:
            out.append(line)
    # 手机 / 平板：是什么、叫什么从设备上读（「平板（vivo Pad3 Pro）」），接着几台列几台；还没投屏的也列，借的时候会自己投
    return out + (device_labels() or ([MOBILE] if mirrored else []))


def host_bundle(app) -> str:
    """装在另一个程序里面的帮手程序（X.app/Contents/…/Y.app）→ 外面那个程序的 bundle id；不是就返回空字符串。
    这类帮手自己常常没有窗口，窗口挂在外面那个程序名下。"""
    path = str(app.bundleURL().path() if app.bundleURL() else "")
    cut = path.find(".app/Contents/")
    if cut < 0:
        return ""
    outer = NSBundle.bundleWithPath_(path[:cut + 4])
    return str(outer.bundleIdentifier() or "") if outer else ""


def bundle_of(name: str) -> str:
    """程序的名字（中文显示名也行）→ bundle id，找不到返回空字符串。"""
    clean = name.replace('"', "").replace("'", "")
    for shown in (clean, f"{clean}.app"):
        query = f"kMDItemContentType == 'com.apple.application-bundle' && kMDItemDisplayName == '{shown}'c"
        found = subprocess.run(["mdfind", query], capture_output=True, text=True, timeout=10).stdout.split("\n")[0].strip()
        if found:
            got = subprocess.run(["mdls", "-raw", "-name", "kMDItemCFBundleIdentifier", found],
                                 capture_output=True, text=True, timeout=10).stdout.strip()
            if got and got != "(null)":
                return got
    got = subprocess.run(["osascript", "-e", f'id of application "{clean}"'], capture_output=True, text=True, timeout=10)
    if got.returncode == 0:
        return got.stdout.strip()
    return bundle_by_chinese_name(clean)


APP_DIRS = ("/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities")


def chinese_names(app: Path) -> set[str]:
    """程序自带的中文名。英文系统语言下，Spotlight 和 AppleScript 都只认英文名（「字体册」要叫 Font Book）。"""
    table = app / "Contents/Resources/InfoPlist.loctable"
    if not table.is_file():
        return set()
    try:
        names = plistlib.loads(table.read_bytes())
    except (OSError, ValueError, plistlib.InvalidFileException):
        return set()
    found = set()
    for locale in ("zh_CN", "zh-Hans", "zh_Hans"):
        entry = names.get(locale) if isinstance(names, dict) else None
        if isinstance(entry, dict):
            found |= {v for k, v in entry.items() if k in ("CFBundleDisplayName", "CFBundleName") and isinstance(v, str)}
    return found


def bundle_by_chinese_name(name: str, dirs=APP_DIRS) -> str:
    for folder in dirs:
        for app in sorted(Path(folder).glob("*.app")):
            if name in chinese_names(app):
                try:
                    return plistlib.loads((app / "Contents/Info.plist").read_bytes()).get("CFBundleIdentifier", "")
                except (OSError, ValueError, plistlib.InvalidFileException):
                    continue
    return ""


def opens_web(bundle: str) -> bool:
    """能打开网址的（浏览器）：再开一份只会让用户那份多出一个窗口。"""
    url = NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(bundle)
    info = NSBundle.bundleWithURL_(url).infoDictionary() if url is not None else None
    kinds = (info or {}).get("CFBundleURLTypes") or []
    return any("http" in (k.get("CFBundleURLSchemes") or []) for k in kinds)


def installed_names(dirs=APP_DIRS) -> list[str]:
    """电脑上装着的程序叫什么：文件名和自带的中文名都算（模糊找名字的名单）。"""
    names: dict[str, None] = {}
    for folder in dirs:
        for app in sorted(Path(folder).glob("*.app")):
            names[app.stem] = None
            for cn in chinese_names(app):
                names[cn] = None
    return list(names)


def close_to(target: str) -> str:
    """打不开时：装着的、开着的程序里和它接近的，给模型看的一句；没有接近的回空。"""
    try:
        names = [*installed_names(), *open_programs()]
    except OSError:
        return ""
    return fuzzy.hint(target, fuzzy.rank(target, names, limit=3))


def screen_locked() -> bool:
    return bool((Quartz.CGSessionCopyCurrentDictionary() or {}).get("CGSSessionScreenIsLocked"))


def front_bundle() -> str:
    """现在最前面的程序。问系统的 lsappinfo：不用额外权限，也不会卡住。"""
    try:
        asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, timeout=3).stdout.strip()
        got = subprocess.run(["lsappinfo", "info", "-only", "bundleid", asn], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    found = re.search(r'"([^"]+)"', got)
    return found.group(1) if found else ""


# 助手自己开过、还没关的程序记在一个小文件里（ledger）：工作室没正常退出（关了终端、崩了）时，
# 虚拟显示器已经没了，程序却还开着，下次助手会当成你在用的不敢碰。工作室启动时按这本账补关。
# 只记自己开的（pid + bundle 都对上才关），你自己开的程序从不在账上。
LEDGER: Path | None = None


def keep_ledger(path: Path) -> None:
    global LEDGER
    LEDGER = path


def ledger() -> list[dict]:
    try:
        got = json.loads(LEDGER.read_text()) if LEDGER else []
    except (OSError, ValueError):
        return []
    return got if isinstance(got, list) else []


def ledger_save(items: list[dict]) -> None:
    if LEDGER is None:
        return
    try:
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        LEDGER.write_text(json.dumps(items))
    except OSError:
        pass


def ended(app) -> bool:
    """程序退出了没有。isTerminated 只在主线程的消息循环里更新（工作室的主线程是网页服务，没有这个循环），
    程序退了它还一直说没退：直接问系统这个进程还在不在。"""
    if app.isTerminated():
        return True
    try:
        os.kill(int(app.processIdentifier()), 0)
    except ProcessLookupError:
        return True
    except (PermissionError, OSError):
        return False
    return False


def hidden(app, on: bool) -> None:
    """藏起 / 露出一个程序，不换前台。不在程序坞里的程序（助手自己的浏览器）不理 hide / unhide（实测返回 False，
    窗口还在屏上，挡住了后开的贪吃蛇），就走辅助功能的 AXHidden（和按 ⌘H 一样，实测藏得住、前台不变）。"""
    if not (app.hide() if on else app.unhide()):
        ax.AX.AXUIElementSetAttributeValue(ax.AX.AXUIElementCreateApplication(int(app.processIdentifier())), "AXHidden", on)


def quit(apps) -> None:
    """请它退出；QUIT_WAIT 秒还没退就强制退（程序不理「退出」时窗口会一直留在你屏幕上）。"""
    apps = [a for a in apps if not ended(a)]
    for a in apps:
        a.terminate()
    gone = time.monotonic() + QUIT_WAIT
    while any(not ended(a) for a in apps) and time.monotonic() < gone:
        time.sleep(0.1)
    for a in apps:
        if not ended(a):
            a.forceTerminate()


def sweep_leftovers() -> list[str]:
    """工作室启动时：上次助手开了没关掉的程序，现在关掉。返回关了哪些（程序名）。"""
    closed = []
    for item in ledger():
        for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(item.get("bundle", "")):
            if int(a.processIdentifier()) == item.get("pid"):
                quit([a])
                closed.append(str(a.localizedName() or item["bundle"]))
    ledger_save([])
    return closed
