"""断网了：不让模型换着词重试，程序在这一步里等网回来，回来了接着做。"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from cyber_worker.engine.ports.web import NetworkDown

LIMIT = 120.0  # 秒：最多等这么久
EVERY = 5.0    # 隔多久看一次
DOWN = ("这台电脑断网了，等了 {sec} 秒还没恢复。不是哪个网站的问题：换词、换网站、开浏览器都一样，别再试。"
        "用 fail 照实说断网了、哪些没查到，让用户看看 Wi-Fi 和路由器、公共 Wi-Fi 是不是要先登录；英文报错、试了几次都不用写")


def until_back(rt, step, stop: threading.Event | None, ask: Callable[[], Any], down: Callable[[Any], bool],
               limit: float = LIMIT, every: float = EVERY) -> Any:
    """做一次 ask；因为断网没成的，等网回来再做一次。一直没回来就返回 NetworkDown。"""
    got = ask()
    if not down(got):
        return got
    began, stop = time.monotonic(), stop or threading.Event()
    step.progress = {"pct": None, "text": "断网了，等它恢复"}
    rt._touch()
    try:
        while (left := limit - (time.monotonic() - began)) > 0 and not stop.wait(min(every, left)):
            if rt.web.online():
                got = ask()
                if not down(got):
                    return got
    finally:
        step.progress = None
        rt._touch()
    return NetworkDown(DOWN.format(sec=round(time.monotonic() - began)))
