"""又接上一台手机 / 平板、接着的变成好几台时：助手在聊天里带选项问一句用哪台（复用「顺口问一句」），
选了以后没说是哪台时都用那台（adb.choose）。新接上的排第一，一般是想用它才接的。"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from cyber_worker.automation.io.android import adb, netproxy

KEY = "device"  # 同一时间只问一道：又插拔了就换成最新的
QUESTION = "电脑上现在接着 {n} 台设备，我用哪台？"
NEW = "刚接上的"


def ask_which(live: Any, added: list[str]) -> None:
    found = adb.connected_devices()
    if len(found) < 2:
        return
    found.sort(key=lambda d: d[0] not in added)  # 新接上的在前
    options = [{"title": adb.label_of(kind, name), "detail": NEW if serial in added else ""}
               for serial, kind, name in found]

    def picked(i: int) -> str:
        adb.choose(found[i][0])
        return f"好，接下来用{options[i]['title']}"

    live.ask_aside(KEY, QUESTION.format(n=len(found)), options, picked)


def plugged(serials: list[str]) -> None:
    """插上设备（重插也算）：上次在它上面没关掉的代理先关掉（拔线时没来得及改回来）。"""
    if netproxy.current is not None:
        netproxy.current.leftovers(serials)


def device_net(netcap: Any, live: Any) -> netproxy.DeviceNet:
    """手机 / 平板接进抓包：端口是抓包里手机那一路，证书是本机根证书；接着的设备上次没关掉的代理先在后台关掉。"""
    def ca() -> tuple[Path, str] | None:
        if netcap.ca is None:
            return None
        from cyber_worker.automation.netcap.certs import android_name
        return netcap.ca_path, android_name(netcap.ca.ca_cert)
    net = netproxy.DeviceNet(netcap.device_port, ca, netcap.folder / "devices.json", ask=live.ask_aside)
    threading.Thread(target=lambda: net.leftovers([s for s, _, _ in adb.connected_devices()]),
                     daemon=True, name="device-net-leftovers").start()
    return net
