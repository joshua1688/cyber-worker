"""接着的手机 / 平板插上、拔掉时马上知道：跟着 adb track-devices（adb 自带的设备变化推送）走。

adb 每次有设备接上、断开、授权状态变了就推一份完整的设备列表（4 位十六进制长度 + 列表）。
这里只认真设备（不算模拟器）里状态是 device 的，变了就叫 on_change(叫法)；叫法从设备上读，接着几台用顿号连起来，没接是空的。
又接上一台、接着的变成好几台时叫 on_added(新接上的编号)：助手问用哪台。
断开没多久（RECONNECT 内）又连上的不算新接上（数据线松了、系统重连一下）。
插上了但设备上还没点「允许 USB 调试」（unauthorized / authorizing）记在 waiting，变了也叫 on_change。
adb 退出了（被别的 adb 换掉、拔掉重插时偶尔会）就隔一会儿再连。
"""
from __future__ import annotations

import logging
import subprocess
import threading
import time
from collections.abc import Callable

from cyber_worker.automation.io.android import adb as adb_mod

log = logging.getLogger(__name__)

RETRY = 3.0  # 秒：adb 没起来、连接断了，隔这么久再试
RECONNECT = 300.0  # 秒：断开这么久以内又连上，当作同一次连着，不再问用哪台


WAITING = ("unauthorized", "authorizing")  # 插上了，设备上还没点「允许 USB 调试」


def parse(block: str, states: tuple[str, ...] = ("device",)) -> list[str]:
    """一份设备列表 → 状态在 states 里的真设备编号（「编号\\t状态」一行一台）；默认只要连好的。"""
    out = []
    for line in block.splitlines():
        serial, _, state = line.partition("\t")
        if serial and state.strip() in states and not serial.startswith("emulator-"):
            out.append(serial)
    return out


class DeviceWatch:
    def __init__(self, on_change: Callable[[str], None], find_adb: Callable = adb_mod.find_adb,
                 on_added: Callable[[list[str]], None] | None = None,
                 on_plugged: Callable[[list[str]], None] | None = None) -> None:
        self.on_change, self.find_adb, self.on_added = on_change, find_adb, on_added
        self.on_plugged = on_plugged  # 每次插上（重插也算）：收拾上次留在设备上的设置
        self.label = ""  # 接着的设备在后台线程里读（读名字要跑好些 adb 命令，不能拖慢工作室启动）
        self.serials: list[str] | None = None  # 上一次看到的；None = 还没看过（工作室刚起来时接着的不算新接上）
        self.gone: dict[str, float] = {}  # 断开的设备 → 什么时候断的（time.monotonic）
        self.waiting = False  # 有设备插着但还没授权
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._loop, daemon=True, name="device-watch")

    def start(self) -> DeviceWatch:
        self._thread.start()
        return self

    def close(self) -> None:
        self._stop.set()
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()

    def _loop(self) -> None:
        while not self._stop.is_set():
            exe = self.find_adb()
            if exe is not None:
                try:
                    self._follow([str(exe), "track-devices"])
                except OSError:
                    pass
            self._stop.wait(RETRY)

    def _follow(self, cmd: list[str]) -> None:
        self._proc = proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        assert proc.stdout is not None
        while not self._stop.is_set():
            head = proc.stdout.read(4)
            if len(head) < 4:
                return
            try:
                size = int(head, 16)
            except ValueError:
                return
            block = proc.stdout.read(size).decode("utf-8", "replace")
            try:
                self._seen(parse(block), bool(parse(block, WAITING)))
            except Exception:  # 一次读名字或回调出错不能让检测线程整个停掉
                log.exception("处理设备变化出错")

    def _seen(self, serials: list[str], waiting: bool = False) -> None:
        before, self.serials, now = self.serials, serials, time.monotonic()
        for s in before or []:
            if s not in serials:
                self.gone[s] = now
        added = [s for s in serials if before is not None and s not in before
                 and now - self.gone.pop(s, -RECONNECT) >= RECONNECT]
        plugged = [s for s in serials if before is not None and s not in before]
        if plugged and self.on_plugged is not None:
            self.on_plugged(plugged)
        if added and len(serials) > 1 and self.on_added is not None:
            self.on_added(added)
        label = "、".join(adb_mod.device_labels()) if serials else ""
        waiting = waiting and not label
        if (label, waiting) != (self.label, self.waiting):
            self.label, self.waiting = label, waiting
            self.on_change(label)
