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
from AppKit import NSRunningApplication

from cyber_worker.flow.io.mac import ax
from cyber_worker.flow.io.mac.web import (
    browser,
)

QUIT_WAIT = 5.0  # 关掉等它退干净的时间，过了就强制退


def _launch(bundle: str, new: bool = False) -> None:
    """在后台启动一个程序（不抢焦点）。助手自己的浏览器不在「应用程序」里，按路径开。
    new：另开一份（-n），不交给已经在跑的那一份。"""
    own, app = browser()
    subprocess.run(["open", "-g", *(["-n"] if new else []),
                    *(["-a", str(app)] if bundle == own and app is not None else ["-b", bundle])], capture_output=True)


def _bundle_of(name: str) -> str:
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
    return _bundle_by_chinese_name(clean)


_APP_DIRS = ("/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities")


def _chinese_names(app: Path) -> set[str]:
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


def _bundle_by_chinese_name(name: str, dirs=_APP_DIRS) -> str:
    for folder in dirs:
        for app in sorted(Path(folder).glob("*.app")):
            if name in _chinese_names(app):
                try:
                    return plistlib.loads((app / "Contents/Info.plist").read_bytes()).get("CFBundleIdentifier", "")
                except (OSError, ValueError, plistlib.InvalidFileException):
                    continue
    return ""


def _screen_locked() -> bool:
    return bool((Quartz.CGSessionCopyCurrentDictionary() or {}).get("CGSSessionScreenIsLocked"))


def _front_bundle() -> str:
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


def _ledger() -> list[dict]:
    try:
        got = json.loads(LEDGER.read_text()) if LEDGER else []
    except (OSError, ValueError):
        return []
    return got if isinstance(got, list) else []


def _ledger_save(items: list[dict]) -> None:
    if LEDGER is None:
        return
    try:
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        LEDGER.write_text(json.dumps(items))
    except OSError:
        pass


def _ended(app) -> bool:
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


def _hidden(app, on: bool) -> None:
    """藏起 / 露出一个程序，不换前台。不在程序坞里的程序（助手自己的浏览器）不理 hide / unhide（实测返回 False，
    窗口还在屏上，挡住了后开的贪吃蛇），就走辅助功能的 AXHidden（和按 ⌘H 一样，实测藏得住、前台不变）。"""
    if not (app.hide() if on else app.unhide()):
        ax.AX.AXUIElementSetAttributeValue(ax.AX.AXUIElementCreateApplication(int(app.processIdentifier())), "AXHidden", on)


def _quit(apps) -> None:
    """请它退出；QUIT_WAIT 秒还没退就强制退（程序不理「退出」时窗口会一直留在你屏幕上）。"""
    apps = [a for a in apps if not _ended(a)]
    for a in apps:
        a.terminate()
    gone = time.monotonic() + QUIT_WAIT
    while any(not _ended(a) for a in apps) and time.monotonic() < gone:
        time.sleep(0.1)
    for a in apps:
        if not _ended(a):
            a.forceTerminate()


def sweep_leftovers() -> list[str]:
    """工作室启动时：上次助手开了没关掉的程序，现在关掉。返回关了哪些（程序名）。"""
    closed = []
    for item in _ledger():
        for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(item.get("bundle", "")):
            if int(a.processIdentifier()) == item.get("pid"):
                _quit([a])
                closed.append(str(a.localizedName() or item["bundle"]))
    _ledger_save([])
    return closed
