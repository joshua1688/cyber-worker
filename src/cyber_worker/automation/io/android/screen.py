"""直接看接着的手机 / 平板的屏幕（adb screencap）：监控读设备上的聊天用，不经过电脑上的投屏窗口，
不用等用户停手，也不要求开着投屏。设备只看、不碰：锁着屏、开着别的应用时说清原因，不替用户点亮、切换。
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np

from cyber_worker.automation.io.android import adb as device_adb
from cyber_worker.automation.io.android import device, keyguard
from cyber_worker.automation.io.android.adb import Adb, AdbError
from cyber_worker.automation.io.base import CalibrationError, WindowGeometry

MDPI = 160  # 安卓的 dp 按每英寸 160 点算：截图像素 = dp × 密度 / 160
DEVICE_WORDS = re.compile(r"手机|平板|移动设备|scrcpy", re.I)
_LABEL = re.compile(r"(?:手机|平板|移动设备)(?:（[^（）]*）|\([^()]*\))?|scrcpy", re.I)
_JOINTS = " 上的里中·-—:：，,"


@dataclass(frozen=True)
class DeviceApp:
    """设备上的一个应用。"""

    serial: str
    kind: str     # 手机 / 平板
    name: str     # 应用显示的名字：Soul
    package: str


def _adb(serial: str) -> Adb:
    exe = device_adb.find_adb()
    if exe is None:
        raise CalibrationError("没装「移动设备」组件：到 设置 › 功能组件 里下载")
    return Adb(exe, serial)


def front_package(dev: Adb) -> str:
    """最前面的应用的包名；读不到是空的。"""
    found = re.search(r"mCurrentFocus=.*?\s([\w.]+)/", dev.shell("dumpsys window | grep mCurrentFocus", check=False))
    return found.group(1) if found else ""


def find_app(words: str) -> DeviceApp | None:
    """「手机上的 Soul」「Soul」→ 接着的设备上的应用；只说了手机就是最前面那个应用。没接设备是 None。
    设备上没有这个应用抛 DeviceActionError，接着好几台分不出来抛 SeveralDevices。"""
    if not device_adb.connected_devices():
        return None
    serial, _ = device_adb.one_device(words)
    kind, _ = device_adb.connected_device(serial)
    dev = _adb(serial)
    installed = device.apps(dev)
    name = _LABEL.sub("", words).strip(_JOINTS)
    if name:
        shown = device.find_app(name, installed)
        return DeviceApp(serial, kind, shown, installed[shown])
    package = front_package(dev)
    shown = next((n for n, p in installed.items() if p == package), "")
    if not shown:
        raise device.DeviceActionError("没说是设备上的哪个应用")
    return DeviceApp(serial, kind, shown, package)


def problem(serial: str, package: str, name: str) -> str:
    """现在看不了这个应用的原因；能看是空的。"""
    found = {s: kind for s, kind, _ in device_adb.connected_devices()}
    if serial not in found:
        return "手机或平板没接着电脑，接上以后接着看"
    dev, kind = _adb(serial), found[serial]
    now = keyguard.state(dev)
    if now is None:
        return f"读不到{kind}现在的画面，重新插一下数据线"
    if not now.awake or now.locked:
        return f"{kind}锁着屏，解开以后接着看"
    if now.shade or front_package(dev) != package:
        return f"{kind}上现在开着的不是「{name}」，切回去以后接着看"
    return ""


def locate(serial: str, package: str, name: str) -> WindowGeometry:
    """整块屏幕当作一个窗口（单位 dp）。看不了就抛 CalibrationError，消息说原因。"""
    if why := problem(serial, package, name):
        raise CalibrationError(why)
    dpi = re.findall(r"density: (\d+)", _adb(serial).shell("wm density", check=False))  # 改过的写在后面，按它算
    scale = int(dpi[-1]) / MDPI if dpi else 1.0
    h, w = screenshot(serial).shape[:2]
    return WindowGeometry(0, 0, w / scale, h / scale, scale=scale, device=serial)


def unlock(serial: str) -> str:
    """点亮、解开没设密码的锁屏。返回还要用户做的事（设了密码），好了就是空的。"""
    return keyguard.unlock(_adb(serial))


def screenshot(serial: str) -> np.ndarray:
    try:
        raw = _adb(serial).raw("screencap", "-p")
    except AdbError as e:
        raise CalibrationError(f"截不到手机或平板的画面（{e}）") from e
    shot = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR) if raw else None
    if shot is None:
        raise CalibrationError("截不到手机或平板的画面")
    return shot


class DeviceRoutedIO:
    """给平台 io 加一条路：工作流的窗口在设备上（Window.device）时从设备截图，其余原样转给里面的 io。"""

    def __init__(self, io, locate: Callable[[str, str, str], WindowGeometry] = locate,
                 screenshot: Callable[[str], np.ndarray] = screenshot) -> None:
        self._io, self._locate, self._screenshot = io, locate, screenshot

    def __getattr__(self, name):
        return getattr(self._io, name)

    def locate_window(self, window, avoid=()) -> WindowGeometry:
        if window.device:
            return self._locate(window.device, window.package, window.app)
        return self._io.locate_window(window, avoid=avoid)

    def calibrate(self, window, avoid=()) -> WindowGeometry:
        if window.device:
            return self._locate(window.device, window.package, window.app)
        return self._io.calibrate(window, avoid=avoid)

    def capture(self, geo: WindowGeometry) -> np.ndarray:
        return self._screenshot(geo.device) if geo.device else self._io.capture(geo)
