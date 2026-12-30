"""听电脑上某个程序正在放的声音（聊天里的语音、网页音频）。

macOS 有两条路：按进程抓（Core Audio process tap，由辅助应用做）和按应用抓（ScreenCaptureKit）。
后一条同时有别的抓屏在用时会给一段静音、或者一直没数据（实测 10 次坏 4 次），所以只在辅助应用用不了时才走它。
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

from cyber_worker.automation.listen import ListenError

helper: Path | None = None  # 按进程抓声音的辅助应用在哪（工作室启动时给）


quiet_until: Callable[[], str] = str  # 免打扰到几点（工作室启动时给）；空 = 现在可以出声


def owner_pid(handle: int) -> int:
    """这个窗口是哪个程序的；找不到（窗口关了、不是 macOS）是 0。"""
    if sys.platform != "darwin" or not handle:
        return 0
    import Quartz
    listed = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, handle) or []
    return next((int(w["kCGWindowOwnerPID"]) for w in listed if w.get("kCGWindowNumber") == handle), 0)


def can_mute() -> bool:
    """能不能只录不放（喇叭不出声）。"""
    return sys.platform == "darwin" and helper is not None and (helper / "Contents/MacOS").is_dir()


def start(pid: int, on_audio: Callable, aloud: bool = True) -> object:
    """开始听（能只录不放就不出声），返回有 stop() 的东西；听不了抛 ListenError，说清楚原因。
    aloud：静音那条路走不通时，可不可以让它从喇叭放出来听。"""
    if sys.platform != "darwin":
        raise ListenError("这台电脑上还录不了程序的声音（只做了 macOS）")
    if helper is not None:
        from cyber_worker.automation.io.mac.process_audio import ProcessAudioTap
        tap = ProcessAudioTap(helper, int(pid), on_audio, muted=True)
        if tap.start():
            return tap
        if not aloud:
            raise ListenError(f"没法不出声地听：{tap.error}")
    if until := quiet_until():
        raise ListenError(f"夜间免打扰中，这段会从喇叭放出来，先不听。{until} 以后再听，或者在设置 › 通用里关掉夜间免打扰")
    from cyber_worker.automation.io.mac_audio import AppAudioTap
    other = AppAudioTap(int(pid), on_audio)
    if not other.start():
        raise ListenError(f"录不了这个程序的声音：{other.error}")
    return other
