"""用户一开口就点名了设备上装着的应用（「在手机上打开下厨房，……」）：借设备、打开它这两步由程序直接定，不问模型。"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import replace
from typing import Any

from cyber_worker.engine import planner

_BORROWED = "借用 "
# 不是要用这个应用本身：装、删、更新它，或者说了用别的看
_OTHER_WAY = re.compile(r"卸载|删掉|删除|安装|装一?个|装上|装了|更新|升级|浏览器|网页|网站|小程序|应用商店|应用市场")
_USE = r"(?:打开|启动|进入?|用|在|去|上|到|看)[^，。；！？,;!?\n]{0,8}?"


def _close(text: str) -> str:
    """不分大小写、不管空格：「铁路 12306」和「铁路12306」是一个。"""
    return re.sub(r"\s+", "", text).casefold()


def named(text: str, apps: Iterable[str]) -> str:
    """话里点名要用的那个应用；没点名、点了不止一个是空的。"""
    if _OTHER_WAY.search(text):
        return ""
    said = _close(text)
    found = {a: short for a in apps if len(short := _close(a.rsplit(" ", 1)[-1])) >= 2 and short in said}
    longest = [a for a, s in found.items() if not any(s != other and s in other for other in found.values())]
    if len(longest) != 1 or not re.search(_USE + re.escape(found[longest[0]]), said):
        return ""
    return longest[0]


_ON_DEVICE = re.compile(r"手机|平板|设备")


def on_device(d: planner.Decision, driver: Any, text: str, devices: Iterable[str], done: list[str]) -> planner.Decision:
    """正在用设备、要的是设备上的应用，却写成了打开（重开）电脑上的程序：换成在设备上打开。"""
    app = str(d.args.get("target") or "")
    if d.tool != "open" or d.args.get("borrow") or not getattr(driver, "touch", lambda: False)():
        return d
    ours = any(x.startswith(f"打开「{app}」") for x in done)  # 这次在设备上打开过
    has = any(app in line.partition("：")[2].split("、") for line in devices)
    if not ours and not (has and _ON_DEVICE.search(text)):
        return d
    again = {"again": True} if ours and d.args.get("again") else {}
    return replace(d, tool="device", args={"action": "open_app", "app": app, **again})


def next_step(text: str, devices: Iterable[str], done: list[str]) -> planner.Decision | None:
    """devices：每台一条「手机（Pixel 6）：微信、QQ」。"""
    if not done or not done[-1].startswith(_BORROWED) or "失败" in done[-1]:
        return None
    apps = next((line.partition("：")[2].split("、") for line in devices if line.partition("：")[0] in done[-1]), [])
    name = named(text, apps)
    return planner.Decision(f"打开{name}", "device", {"action": "open_app", "app": name}) if name else None
