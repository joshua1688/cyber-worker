"""设备要转方向了就说一声，赶在它自己的转屏动画前面，外壳才来得及把替身盖上去。

点全屏这类（换一个方向不同的页面）：系统先在旧方向里把画面转过去演完，约 0.35 秒后才真的换方向（fixed rotation），
那时再知道就晚了，截到的画面已经是躺着的。所以一有页面切换就问系统「是不是有页面要换方向」（mFixedRotationLaunchingApp）。
拿着设备转、应用自己改方向的没有这一步，看日志「Config changes … land / port」，比投屏窗口变大小早约 0.1 秒。
都听不到也不要紧（有的系统不写这些）：外壳自己还会看窗口的方向，只是晚一点。
"""
from __future__ import annotations

import re
import subprocess
import threading
import time
from collections.abc import Callable

from cyber_worker.automation.io.android.adb import Adb

AGAIN = 3.0  # 秒：断了（线松了一下）隔这么久再接
OLD = 0.5  # 秒：刚接上时补的那一条是旧的，不算
SOON = "turning from "
# 在设备上跑：页面切换后连问几次（刚切的那一下系统还没定），有就报一声现在的方向。
# 后面的 cat 等着输入断开（外壳退了、线拔了），断了就把这一组一起结束，不留在设备上
WATCH = f"""(logcat -b events,main,system -T 1 -v brief -s wm_create_activity wm_finish_activity wm_set_resumed_activity \
ActivityTaskManager:I | while read -r line; do case "$line" in
*"Config changes="*) echo "$line" || exit;;
*wm_*) for n in 1 2 3 4; do s=$(dumpsys window displays | grep -E "^ *(overrideConfig|mFixedRotationLaunchingApp)=")
case "$s" in *mFixedRotationLaunchingApp=A*)
case "$s" in *" land "*) echo "{SOON}land" || exit;; *) echo "{SOON}port" || exit;; esac; break;; esac
done;; esac; done) & cat >/dev/null; kill -9 0"""
_TURNED = re.compile(r"Config changes=[^{]*\{[^}]*?\s(land|port)\s")


def wide_of(line: str) -> bool | None:
    """这行说的是（马上）变成横的还是竖的；不是讲这个的给 None。"""
    if line.startswith(SOON):
        return line.strip() == f"{SOON}port"
    m = _TURNED.search(line)
    return None if m is None else m.group(1) == "land"


class TurnSignal:
    def __init__(self, adb: Adb, on_wide: Callable[[bool], None]) -> None:
        """on_wide(横着吗) 在后台线程里调；方向没变、别的设置变了（字体、语言）也会调。"""
        self._cmd = [str(adb.exe), *(["-s", adb.serial] if adb.serial else []), "shell", WATCH]
        self._on_wide = on_wide
        self._proc: subprocess.Popen[str] | None = None
        self._stopped = False

    def start(self) -> None:
        threading.Thread(target=self._listen, daemon=True, name="turn-signal").start()

    def stop(self) -> None:
        self._stopped = True
        if self._proc is not None:
            self._proc.kill()

    def _listen(self) -> None:
        while not self._stopped:
            try:
                self._proc = subprocess.Popen(self._cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                              stderr=subprocess.DEVNULL, text=True, errors="replace")
                began = time.monotonic()
                for line in self._proc.stdout or ():
                    wide = wide_of(line)
                    if wide is not None and time.monotonic() - began > OLD:
                        self._on_wide(wide)
            except OSError:
                pass
            time.sleep(AGAIN)
