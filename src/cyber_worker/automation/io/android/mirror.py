"""把用数据线接着的手机 / 平板投到电脑上（scrcpy 窗口），助手借进直播窗看、在上面点。

窗口标题用从设备上读到的叫法（「平板（vivo Pad3 Pro）」），不写死。
声音转到电脑上放（安卓 11 起）：设备自己的喇叭不响，你在电脑前听得到；更老的设备 scrcpy 自己退回只有画面。
窗口没有标题栏（外面套设备外壳）。
投屏开着时设备保持唤醒、自己的屏幕关掉（系统和应用照常跑，画面和点划照常）；投屏关掉后 scrcpy 把设置还原。
scrcpy 从 PATH 找（装了「移动设备」组件时最先找到的就是组件里那一份）。
"""
from __future__ import annotations

import contextlib
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from cyber_worker.automation.io.android import media
from cyber_worker.automation.io.android.adb import Adb, AdbError, connected_devices, device_label, find_adb, label_of

FLAGS = ("--stay-awake", "--turn-screen-off", "--window-borderless")  # 不要标题栏：外壳由 mac/device_shell 画
# 设备只有软件编码时用：整幅 60 帧编不过来会越积越多，转屏要等积压的编完才跟上（实测几秒到一直不跟）。
# 窗口在虚拟屏上不到 900 点高，1280 够清楚
LIGHT = ("--max-size=1280", "--max-fps=30")
ENCODERS_WAIT = 10.0  # 秒：问设备有哪些编码器最多等这么久
STARTUP = 2.0  # 秒：开投屏后看这么久，进程没退出就算开起来了
CLOSED = "（投屏关了）"  # 还窗口时：助手自己开的投屏关掉了，没放到用户屏幕上（名字后面带这个）
_OWN: dict[int, subprocess.Popen] = {}  # start 开出来的投屏：进程号 → 进程（stop 只关这些）
_OWN_LOCK = threading.Lock()
_QUIET_BEFORE: dict[int, Adb] = {}  # 开投屏时设备上没在放声音的：进程号 → 设备。收回时还在放的就是助手放的
LOOK_EVERY = 3.0  # 秒：隔多久找一次工作室重启前留下的投屏
_seen_open: tuple[float, set[int]] = (float("-inf"), set())  # 上次找的时刻、找到的进程号
NO_KIT = "电脑上还没有投屏工具：请用户到 设置 › 功能组件 里下载「移动设备」"


class MirrorError(RuntimeError):
    pass


_SOFTWARE_ONLY: dict[str, bool] = {}  # 设备编号 → 是不是只有软件编码


def software_only(listed: str) -> bool:
    """scrcpy --list-encoders 的输出里，h264（投屏用的格式）有编码器、但没有一个是硬件的。"""
    h264 = [line for line in listed.splitlines() if "--video-codec=h264" in line]
    return bool(h264) and not any("(hw)" in line for line in h264)


def _load(exe: str, serial: str) -> tuple[str, ...]:
    """这台设备投多大、多少帧：有硬件编码就不限。问不到当有。"""
    if serial not in _SOFTWARE_ONLY:
        try:
            got = subprocess.run([exe, "-s", serial, "--list-encoders"], capture_output=True, text=True,
                                 timeout=ENCODERS_WAIT)
        except (OSError, subprocess.SubprocessError):
            return ()
        _SOFTWARE_ONLY[serial] = software_only(got.stdout + got.stderr)
    return LIGHT if _SOFTWARE_ONLY[serial] else ()


def start(serial: str, log: Path | None = None, rect: tuple[float, float, float, float] | None = None,
          on_spawn: Callable[[int], None] | None = None) -> subprocess.Popen:
    """给这台设备开投屏窗口；等 scrcpy 起来（进程还活着、等过一会儿）才回。出错抛 MirrorError，说怎么办。
    rect = 窗口一出来就在的位置和大小（全局坐标，点）；on_spawn(进程号) 在进程起来后马上调（先把外壳开上）。"""
    exe, adb = shutil.which("scrcpy"), find_adb()
    if exe is None or adb is None:
        raise MirrorError(NO_KIT)
    device, silent = Adb(adb, serial), False
    with contextlib.suppress(AdbError, OSError, subprocess.SubprocessError):
        silent = not media.is_playing(device)
    title = device_label(serial) or "移动设备"
    place = [] if rect is None else [f"--window-{k}={round(v)}" for k, v in zip(("x", "y", "width", "height"), rect)]
    out = open(log, "ab") if log else subprocess.DEVNULL  # noqa: SIM115 —— 子进程拿到自己的一份，这边用完就关
    try:
        proc = subprocess.Popen([exe, "-s", serial, *FLAGS, *_load(exe, serial), "--window-title", title, *place],
                                stdout=out, stderr=out, start_new_session=True)
    finally:
        if not isinstance(out, int):
            out.close()
    with _OWN_LOCK:
        _OWN[proc.pid] = proc
        if silent:
            _QUIET_BEFORE[proc.pid] = device
    def reap() -> None:  # 退出后收掉，不留僵尸（外壳按进程在不在认），也不再记着它
        proc.wait()
        with _OWN_LOCK:
            if _OWN.get(proc.pid) is proc:
                del _OWN[proc.pid]
            _QUIET_BEFORE.pop(proc.pid, None)
    threading.Thread(target=reap, daemon=True, name="mirror-reap").start()
    if on_spawn is not None:
        on_spawn(proc.pid)
    end = time.monotonic() + STARTUP
    while time.monotonic() < end:  # 起来这么久还活着：窗口一般已经出来了（连不上设备时几百毫秒内就退出）
        if proc.poll() is not None:
            raise MirrorError("投屏没开起来：请用户看一下设备上有没有弹出「允许 USB 调试」，点允许后再说一次")
        time.sleep(0.1)
    return proc


def own_pids() -> set[int]:
    """助手自己开着的投屏：设备上的声音从这些进程放出来。工作室重启前开的、还没关的也算。"""
    with _OWN_LOCK:
        own = set(_OWN)
    return own | _left_open()


def _left_open() -> set[int]:
    """照命令行认：用的是同一个投屏程序、带着 start 写的那几个参数。隔 LOOK_EVERY 秒查一次。"""
    global _seen_open
    if time.monotonic() < _seen_open[0] + LOOK_EVERY:
        return _seen_open[1]
    exe, found = shutil.which("scrcpy"), set()
    if exe is not None:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            listed = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True, timeout=3).stdout
            for line in listed.splitlines():
                pid, _, command = line.strip().partition(" ")
                program = command.strip().split(" -s ")[0]
                if Path(program).resolve() == Path(exe).resolve() and all(f in command.split() for f in FLAGS):
                    found.add(int(pid))
    _seen_open = (time.monotonic(), found)
    return found


def _hush(device: Adb) -> None:
    """夜间免打扰时收回投屏：声音会回到设备自己的喇叭，助手放的还没停就先暂停。"""
    from cyber_worker.automation import program_audio
    if not program_audio.quiet_until():
        return
    with contextlib.suppress(AdbError, OSError, subprocess.SubprocessError):  # 线拔了之类：照样往下收
        if media.is_playing(device):
            media.pause(device)


def stop(pid: int) -> None:
    """关掉助手自己开的投屏：scrcpy 收到 SIGTERM 正常退出，设备屏幕、常亮设置随之还原。
    只关这次工作室里 start 开出来、还没退出的那个：已经退了的进程号可能被系统分给了别的程序，不能去关。"""
    with _OWN_LOCK:
        proc, device = _OWN.pop(pid, None), _QUIET_BEFORE.pop(pid, None)
    if proc is None or proc.poll() is not None:
        return
    if device is not None:
        _hush(device)
    try:
        proc.send_signal(signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass


def _args(pid: int) -> list[str]:
    try:
        return subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True,
                              timeout=3).stdout.split()
    except (OSError, subprocess.SubprocessError):
        return []


def keeps_dark(pid: int) -> bool:
    """这个投屏是不是要设备自己的屏幕关着。用户自己开、没这么要求的不去关。"""
    return any(a in ("-S", "--turn-screen-off") for a in _args(pid))


def serial_of(pid: int) -> str:
    """这个投屏进程投的是哪台：从它的命令行读 -s / --serial；用户自己开、没写编号的读不到，是空的。"""
    args = _args(pid)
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
