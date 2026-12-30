"""设备的锁屏（keyguard）和通知面板：从系统直接读，不靠看画面猜；没设密码的锁屏直接解开。

锁屏上盖着通知面板、快捷设置时，看画面很容易当成「通知栏没关」；系统的 dismiss-keyguard 会连面板一起收掉。
"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from cyber_worker.automation.io.android.adb import Adb, AdbError

QUERY = ('dumpsys window policy | grep -E "^ +(showing|secure|screenState)="; '
         'dumpsys window | grep -E "mCurrentFocus|^ +Window #[0-9]+ Window|^ +fl=.*[ =]SECURE( |$)"')
QUERY_TIMEOUT = 3.0  # 秒
UNLOCK_TRIES, UNLOCK_GAP = 10, 0.2  # 解锁动画要一会儿：隔多久看一次、最多看几次

LOCKED_NOTE = "设备锁着，设了锁屏密码：用 ask_user 请用户在设备上解开，解开以后再接着做"
ASLEEP_NOTE = "设备的屏幕黑着：按 wakeup 键点亮"
KEYGUARD_NOTE = "现在是设备的锁屏画面（没设密码）：按 menu 键解开，或者用 swipe 往上划"
SHADE_NOTE = "设备的通知面板 / 快捷设置拉下来了，盖住了下面的画面：按 back 键收起来"

# 应用自己不让截屏（FLAG_SECURE）：登录、付款、银行的页面常见。这是保护账号和钱的，不绕
HIDDEN_NOTE = ("这一页应用不让截屏：投屏和截图都是黑的，只能照读到的控件文字来，点、打字照常。二维码截不出来，不要带 qr；"
               "也不能用「我来操作」把画面交给用户：要他看、要他自己弄的，请他直接在设备上弄，弄好说一声；"
               "要登录又因此卡住的，用 ask_user 问用户要不要改用网页版（在电脑上登录查），不要在这一页死磕")


@dataclass(frozen=True)
class ScreenState:
    awake: bool = True
    locked: bool = False
    secure: bool = False   # 设了密码、图案、指纹这类
    hidden: bool = False   # 最上面那个页面不让截屏
    shade: bool = False    # 没锁屏时通知面板 / 快捷设置开着

    def note(self) -> str:
        """告诉模型现在是什么状态；没什么特别的就是空的。"""
        if not self.awake:
            return ASLEEP_NOTE
        if self.locked:
            return LOCKED_NOTE if self.secure else KEYGUARD_NOTE
        return SHADE_NOTE if self.shade else HIDDEN_NOTE if self.hidden else ""


def parse(out: str) -> ScreenState:
    def value(name: str) -> str:
        found = re.search(rf"^\s+{name}=(\S+)", out, re.M)
        return found.group(1) if found else ""
    locked = value("showing") == "true"
    focus = next((x for x in out.splitlines() if "mCurrentFocus" in x), "")
    return ScreenState(awake=value("screenState") != "SCREEN_STATE_OFF", locked=locked, secure=value("secure") == "true",
                       shade=not locked and "NotificationShade" in focus, hidden=not locked and _hidden(out, focus))


def _hidden(out: str, focus: str) -> bool:
    """有焦点的窗口带不带 SECURE：窗口列表里它那一行的下一行就是它的标记。"""
    token = re.search(r"Window\{(\w+)", focus)
    return bool(token and re.search(rf"^ +Window #\d+ Window\{{{token[1]} .*\n +fl=.*\bSECURE\b", out, re.M))


def state(adb: Adb) -> ScreenState | None:
    """现在的状态；读不到是 None。"""
    try:
        out = adb.shell(QUERY, timeout=QUERY_TIMEOUT, check=False)
    except AdbError:
        return None
    return parse(out) if "showing=" in out else None


def unlock(adb: Adb, sleep: Callable[[float], None] = time.sleep) -> str:
    """点亮并解开没设密码的锁屏。返回还没解决的事（设了密码、没解开），好了或读不到状态就是空的。"""
    now = state(adb)
    if now is None or (now.awake and not now.locked):
        return ""
    try:
        if not now.awake:
            adb.shell("input keyevent KEYCODE_WAKEUP", check=False)
        if not now.secure:
            adb.shell("wm dismiss-keyguard", check=False)
    except AdbError:
        return now.note()
    for _ in range(UNLOCK_TRIES):
        sleep(UNLOCK_GAP)
        now = state(adb) or now
        if now.awake and (now.secure or not now.locked):
            break
    return now.note() if now.locked or not now.awake else ""
