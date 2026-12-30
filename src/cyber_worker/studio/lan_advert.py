"""在局域网里广播手机入口（mDNS / DNS-SD，服务类型 _cyberworker._tcp）：路由器给电脑换了地址，手机 App 按证书指纹找回来。
广播谁都能发、谁都能看：里面只有地址、端口和证书指纹，连上去时手机还要核对证书。

macOS 交给系统自带的 dns-sd（地址变了系统自己跟着改，也不受「本地网络」权限限制）；Windows 用 zeroconf，自己看着地址。"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
import sys
from collections.abc import Callable
from typing import Any

TYPE = "_cyberworker._tcp"
DNS_SD = "/usr/bin/dns-sd"
CHECK_EVERY = 15.0  # 秒：多久看一次地址变了没有、广播还在不在
log = logging.getLogger(__name__)


def service_name(fingerprint: str) -> str:
    return f"cw-{fingerprint[:8]}"  # 不写电脑的名字：同一个 Wi-Fi 里谁都看得到


class LanAdvert:
    """start 之后一直广播，地址变了跟着改；没连局域网时停着。"""

    def __init__(self, ip: Callable[[], str | None], port: int, fingerprint: str) -> None:
        self._ip, self.port, self.fingerprint = ip, port, fingerprint
        self._at: str | None = None
        self._zc: Any = None
        self._child: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._keep())

    async def _keep(self) -> None:
        step = self._system if sys.platform == "darwin" else self._follow
        while True:
            try:
                await step()
            except (OSError, RuntimeError, ImportError) as e:  # 广播不了只是换地址后找不回来，不影响用
                log.warning("手机入口的局域网广播没开成：%s", e)
                await self._drop()
            await asyncio.sleep(CHECK_EVERY)

    async def _system(self) -> None:
        if self._child is None or self._child.returncode is not None:
            self._child = await asyncio.create_subprocess_exec(
                DNS_SD, "-R", service_name(self.fingerprint), TYPE, "local", str(self.port), f"f={self.fingerprint}",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)

    async def _follow(self) -> None:
        from zeroconf import IPVersion, ServiceInfo
        from zeroconf.asyncio import AsyncZeroconf

        ip = await asyncio.to_thread(self._ip)
        if ip == self._at:
            return
        await self._drop()
        if ip is not None:
            kind, name = f"{TYPE}.local.", service_name(self.fingerprint)
            self._zc = AsyncZeroconf(interfaces=[ip], ip_version=IPVersion.V4Only)
            await self._zc.async_register_service(
                ServiceInfo(kind, f"{name}.{kind}", addresses=[socket.inet_aton(ip)], port=self.port,
                            properties={"f": self.fingerprint}, server=f"{name}.local."), allow_name_change=True)
        self._at = ip

    async def _drop(self) -> None:
        zc, self._zc, self._at = self._zc, None, None
        if zc is not None:
            with contextlib.suppress(OSError, RuntimeError):  # 网卡已经没了
                await zc.async_unregister_all_services()
            with contextlib.suppress(OSError, RuntimeError):
                await zc.async_close()
        child, self._child = self._child, None
        if child is not None and child.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                child.terminate()
            await child.wait()

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self._drop()
