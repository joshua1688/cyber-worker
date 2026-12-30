"""设备上的固定动作：通知面板、打开应用、转屏。由系统命令直接做，不靠手指划。"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass

from cyber_worker.automation.io.android import keyguard
from cyber_worker.automation.io.android.adb import Adb, AdbError
from cyber_worker.engine import fuzzy

PANELS = {"notifications": "expand-notifications", "quick_settings": "expand-settings", "close_panels": "collapse"}
ROTATIONS = {"portrait": "lock 0", "landscape": "lock 1", "auto_rotate": "free"}
APP = re.compile(r"^ ([*-]) (.+?)\s+([A-Za-z][\w.]+)\s*$", re.M)
APPS_FOR = 60.0       # 秒：应用名单记这么久（用户随时会装、会删）
LIST_TIMEOUT = 20.0
OPEN_TRIES, OPEN_GAP = 25, 0.3  # 每次连查带等约半秒：头一次启动、机器慢的要七八秒
TURN_TRIES = 8


@dataclass(frozen=True)
class DeviceApp:
    name: str      # 图标下面显示的名字
    package: str
    system: bool = False  # 系统自带的（出厂预装的也算）


_APPS: dict[str, tuple[float, list[DeviceApp]]] = {}  # 设备编号 → (什么时候读的, 应用名单)
_ROTATED: dict[str, str] = {}  # 设备编号 → 我们转屏之前的设置


class DeviceActionError(RuntimeError):
    pass


def parse_apps(out: str) -> list[DeviceApp]:
    return [DeviceApp(name.strip(), package, mark == "*") for mark, name, package in APP.findall(out)]


def apps(adb: Adb) -> dict[str, str]:
    """装了哪些应用：显示的名字 → 包名。"""
    return {a.name: a.package for a in list_apps(adb)}


def list_apps(adb: Adb) -> list[DeviceApp]:
    """能打开的应用，分得清是自带的还是用户装的。"""
    at, known = _APPS.get(adb.serial, (0.0, []))
    if known and time.monotonic() - at < APPS_FOR:
        return known
    exe = shutil.which("scrcpy")
    if exe is None:
        raise DeviceActionError("电脑上没找到 scrcpy，读不到设备上有哪些应用")
    try:
        out = subprocess.run([exe, "-s", adb.serial, "--list-apps"], capture_output=True, text=True, timeout=LIST_TIMEOUT,
                             env={**os.environ, "ADB": str(adb.exe)}).stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        raise DeviceActionError("没读到设备上的应用名单") from e
    found = parse_apps(out)
    if not found:
        raise DeviceActionError("没读到设备上的应用名单")
    _APPS[adb.serial] = (time.monotonic(), found)
    return found


def forget_apps(serial: str) -> None:
    """刚装了新的：下次重新读名单。"""
    _APPS.pop(serial, None)


def find_app(words: str, installed: dict[str, str]) -> str:
    """用户说的名字对上名单里的哪一个；对不上说最像的几个。"""
    same = next((n for n in installed if fuzzy.normalize(n) == fuzzy.normalize(words)), None)
    if same:
        return same
    near = fuzzy.rank(words, installed)
    best = fuzzy.sure(near)
    if best:
        return best.name
    if near:
        raise DeviceActionError(f"设备上没有叫「{words}」的应用，像的有：" + "、".join(m.name for m in near[:4]))
    raise DeviceActionError(f"设备上没装「{words}」")


def _shell(adb: Adb, command: str) -> str:
    try:
        return adb.shell(command)
    except AdbError as e:
        raise DeviceActionError(str(e)) from e


def open_app(adb: Adb, words: str, sleep: Callable[[float], None] = time.sleep, again: bool = False) -> str:
    """打开应用（已经开着的就切过去；again = 先关掉），等它到前面来。返回应用的名字。屏幕黑着、锁着的先点亮解开。"""
    if left := keyguard.unlock(adb, sleep):
        raise DeviceActionError(left)
    installed = apps(adb)
    name = find_app(words, installed)
    package = installed[name]
    lines = _shell(adb, f"cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {package}").split()
    activity = lines[-1] if lines else ""
    if "/" not in activity:
        raise DeviceActionError(f"「{name}」没有能打开的界面")
    if again:
        _shell(adb, f"am force-stop {package}")
    _shell(adb, f"am start -n '{activity}'")
    for _ in range(OPEN_TRIES):
        sleep(OPEN_GAP)
        if f"{package}/" in _shell(adb, "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp' || true"):
            return name
    raise DeviceActionError(f"「{name}」点了打开，但还没到前面来：看一下画面上是不是有弹窗挡着")


def pages_open(adb: Adb, app: str) -> int:
    """这个应用现在叠着几页（activity 栈）：1 = 停在首页那一层，更多就是停在上次没关的里面某一页。读不出算 1。"""
    package = apps(adb).get(app, "")
    out = _shell(adb, f"dumpsys activity activities | grep -E 'Task\\{{.*A=[0-9]+:{package}[. ]' || true") if package else ""
    found = re.search(r"visible=true.*\bsz=(\d+)", out)
    return int(found.group(1)) if found else 1


def panel(adb: Adb, action: str) -> None:
    _shell(adb, f"cmd statusbar {PANELS[action]}")


def _turned(adb: Adb) -> bool:
    """画面现在是不是横的。"""
    out = _shell(adb, "dumpsys window displays | grep -m1 mCurrentRotation || true")
    found = re.search(r"mCurrentRotation=ROTATION_(\d+)", out)
    return found is not None and int(found.group(1)) % 180 == 90


def rotate(adb: Adb, action: str, sleep: Callable[[float], None] = time.sleep) -> None:
    """横过来、竖回来、跟着设备自己转。第一次转之前记下原来的设置。"""
    if adb.serial not in _ROTATED:
        _ROTATED[adb.serial] = _shell(adb, "wm user-rotation").strip()
    _shell(adb, f"wm user-rotation {ROTATIONS[action]}")
    if action != "landscape":
        return
    for _ in range(TURN_TRIES):
        sleep(OPEN_GAP)
        if _turned(adb):
            return
    raise DeviceActionError("画面没有横过来：现在这个应用（或桌面）不支持横屏")


def restore_rotation(adb: Adb) -> None:
    """还设备之前把转屏设置放回原样。"""
    before = _ROTATED.pop(adb.serial, "")
    if re.fullmatch(r"free|lock \d", before):
        adb.shell(f"wm user-rotation {before}", check=False)
