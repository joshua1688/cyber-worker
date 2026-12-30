"""设备概况：装了哪些应用、锁没锁屏、电量、网络、正开着什么。只读，不改设备上的任何设置。"""
from __future__ import annotations

import re
from dataclasses import dataclass

from cyber_worker.automation.io.android import adb as device_adb
from cyber_worker.automation.io.android import device, keyguard
from cyber_worker.automation.io.android.adb import Adb, AdbError
from cyber_worker.engine.device_apps import COMMON

COMPANION = "com.cyberworker.phone"  # 本项目自己的手机应用：不列
QUERY = ("dumpsys battery | grep -E '^ +(level|status):'; "
         "dumpsys connectivity | grep -E 'Active default network|NetworkAgentInfo'; dumpsys window | grep mCurrentFocus")
CHARGING = {"2", "5"}  # BatteryManager 的状态：正在充、充满了
NETWORKS = {"WIFI": "连着 Wi-Fi", "MOBILE": "用着手机流量", "ETHERNET": "连着网线", "VPN": "连着 VPN"}


@dataclass(frozen=True)
class Overview:
    label: str
    state: str                 # 「没锁屏，电量 80%，连着 Wi-Fi，正开着微信」
    own: tuple[str, ...] = ()  # 用户自己装的，含出厂预装的常用应用
    builtin: tuple[str, ...] = ()
    problem: str = ""          # 应用名单没读到的原因

    def text(self) -> str:
        lines = [f"{self.label}：{self.state}"]
        if self.problem:
            return "\n".join([*lines, f"- {self.problem}"])
        lines.append(f"- 用户自己装的应用 {len(self.own)} 个：{'、'.join(self.own) or '没有'}")
        if self.builtin:
            lines.append(f"- 系统自带的 {len(self.builtin)} 个（都能打开；用户问到自带的才列）：{'、'.join(self.builtin)}")
        return "\n".join(lines)


def split(installed: list[device.DeviceApp]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """（自己装的, 自带的）。名字就是包名的是没有给人看的名字的后台组件，不列。"""
    shown = [a for a in installed if a.name != a.package and a.package != COMPANION]
    own = [a.name for a in shown if not a.system or a.package in COMMON]
    return tuple(own), tuple(a.name for a in shown if a.system and a.package not in COMMON)


def network(out: str) -> str:
    """现在走哪个网络；认不出是空的。"""
    default = re.search(r"Active default network: (\w+)", out)
    if default is None:
        return ""
    if not default.group(1).isdigit():
        return "没有网"
    agent = re.search(rf"NetworkAgentInfo\{{network\{{{default.group(1)}\}}.*?ni\{{(\w+)", out)
    return NETWORKS.get(agent.group(1), "有网") if agent else "有网"


def describe(out: str, lock: keyguard.ScreenState | None, names: dict[str, str]) -> str:
    """names：包名 → 应用名。读不到的那几样不写。"""
    said = []
    if lock is not None:
        said.append("屏幕黑着" if not lock.awake else "没锁屏" if not lock.locked else "锁着屏")
        if lock.locked and lock.secure:
            said.append("有锁屏密码，要用户自己解开")
    if level := re.search(r"^\s+level: (\d+)", out, re.M):
        status = re.search(r"^\s+status: (\d+)", out, re.M)
        said.append(f"电量 {level.group(1)}%" + ("，插着电" if status and status.group(1) in CHARGING else ""))
    if net := network(out):
        said.append(net)
    front = re.search(r"mCurrentFocus=.*?\s([\w.]+)/", out)
    if front and front.group(1) in names and not (lock and lock.locked):
        said.append(f"正开着「{names[front.group(1)]}」")
    return "，".join(said) or "读不到现在的状态"


def read(adb: Adb, label: str) -> Overview:
    problem, installed = "", []
    try:
        installed = device.list_apps(adb)
    except device.DeviceActionError as e:
        problem = str(e)
    try:
        out = adb.shell(QUERY, check=False)
    except AdbError:
        out = ""
    state = describe(out, keyguard.state(adb), {a.package: a.name for a in installed})
    return Overview(label, state, *split(installed), problem=problem)


def read_all() -> list[Overview]:
    """接着的每一台。"""
    exe = device_adb.find_adb()
    if exe is None:
        return []
    return [read(Adb(exe, serial), device_adb.label_of(kind, name))
            for serial, kind, name in device_adb.connected_devices()]
