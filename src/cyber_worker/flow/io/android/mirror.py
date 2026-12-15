"""把用数据线接着的手机 / 平板投到电脑上（scrcpy 窗口），助手借进直播窗看、在上面点。

窗口标题用从设备上读到的叫法（「平板（vivo Pad3 Pro）」），不写死。
声音转到电脑上放（安卓 11 起）：设备自己的喇叭不响，你在电脑前听得到；更老的设备 scrcpy 自己退回只有画面。
窗口没有标题栏（外面套设备外壳）。
投屏开着时设备保持唤醒、自己的屏幕关掉（系统和应用照常跑，画面和点划照常）；投屏关掉后 scrcpy 把设置还原。
scrcpy 从 PATH 找（装了「移动设备」组件时最先找到的就是组件里那一份）。
"""
from __future__ import annotations

import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from cyber_worker.flow.io.android.adb import connected_devices, device_label, find_adb, label_of

FLAGS = ("--stay-awake", "--turn-screen-off", "--window-borderless")  # 不要标题栏：外壳由 mac/device_shell 画
STARTUP = 2.0  # 秒：开投屏后看这么久，进程没退出就算开起来了
CLOSED = "（投屏关了）"  # 还窗口时：助手自己开的投屏关掉了，没放到用户屏幕上（名字后面带这个）
_OWN: dict[int, subprocess.Popen] = {}  # start 开出来的投屏：进程号 → 进程（stop 只关这些）
_OWN_LOCK = threading.Lock()
NO_KIT = "电脑上还没有投屏工具：请用户到 设置 › 功能组件 里下载「移动设备」"


class MirrorError(RuntimeError):
    pass


def start(serial: str, log: Path | None = None, rect: tuple[float, float, float, float] | None = None,
          on_spawn: Callable[[int], None] | None = None) -> subprocess.Popen:
    """给这台设备开投屏窗口；等 scrcpy 起来（进程还活着、等过一会儿）才回。出错抛 MirrorError，说怎么办。
    rect = 窗口一出来就在的位置和大小（全局坐标，点）；on_spawn(进程号) 在进程起来后马上调（先把外壳开上）。"""
    exe, adb = shutil.which("scrcpy"), find_adb()
    if exe is None or adb is None:
        raise MirrorError(NO_KIT)
    title = device_label(serial) or "移动设备"
    place = [] if rect is None else [f"--window-{k}={round(v)}" for k, v in zip(("x", "y", "width", "height"), rect)]
    out = open(log, "ab") if log else subprocess.DEVNULL  # noqa: SIM115 —— 子进程拿到自己的一份，这边用完就关
    try:
        proc = subprocess.Popen([exe, "-s", serial, *FLAGS, "--window-title", title, *place],
                                stdout=out, stderr=out, start_new_session=True)
    finally:
        if not isinstance(out, int):
            out.close()
    with _OWN_LOCK:
        _OWN[proc.pid] = proc
    def reap() -> None:  # 退出后收掉，不留僵尸（外壳按进程在不在认），也不再记着它
        proc.wait()
        with _OWN_LOCK:
            if _OWN.get(proc.pid) is proc:
                del _OWN[proc.pid]
    threading.Thread(target=reap, daemon=True, name="mirror-reap").start()
    if on_spawn is not None:
        on_spawn(proc.pid)
    end = time.monotonic() + STARTUP
    while time.monotonic() < end:  # 起来这么久还活着：窗口一般已经出来了（连不上设备时几百毫秒内就退出）
        if proc.poll() is not None:
            raise MirrorError("投屏没开起来：请用户看一下设备上有没有弹出「允许 USB 调试」，点允许后再说一次")
        time.sleep(0.1)
    return proc


def stop(pid: int) -> None:
    """关掉助手自己开的投屏：scrcpy 收到 SIGTERM 正常退出，设备屏幕、常亮设置随之还原。
    只关这次工作室里 start 开出来、还没退出的那个：已经退了的进程号可能被系统分给了别的程序，不能去关。"""
    with _OWN_LOCK:
        proc = _OWN.pop(pid, None)
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.send_signal(signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass


def serial_of(pid: int) -> str:
    """这个投屏进程投的是哪台：从它的命令行读 -s / --serial；用户自己开、没写编号的读不到，是空的。"""
    try:
        args = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True,
                              timeout=3).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return ""
    for i, a in enumerate(args):
        if a in ("-s", "--serial") and i + 1 < len(args):
            return args[i + 1]
        if a.startswith("--serial="):
            return a.split("=", 1)[1]
    return ""


def serial_for_window(pid: int, title: str = "") -> str:
    """投屏窗口对应的设备编号：命令行里写了就用；没写就按窗口标题对叫法；还不行且只接一台就是那台。"""
    if serial := serial_of(pid):
        return serial
    found = connected_devices()
    by_title = [s for s, kind, name in found if title and label_of(kind, name) == title]
    if len(by_title) == 1:
        return by_title[0]
    return found[0][0] if len(found) == 1 else ""
