"""这台电脑现在上不上得了网：问三家公司专门用来测网络的地址，有一家说通就算通。"""
from __future__ import annotations

import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed

# 手机和电脑系统自己检测网络用的。分属三家：一家出毛病、某个地区连不上都不影响。用 https：连得上、一加密就断的也算断
PROBES = ("https://www.apple.com/library/test/success.html",              # 苹果：回 200，正文是 Success
          "https://cp.cloudflare.com/generate_204",                       # Cloudflare：回 204，没有响应体
          "https://connectivitycheck.platform.hicloud.com/generate_204")  # 华为：同上。留一家国内的：出国线路断了也不误报
PROBE_TIMEOUT = 3.0  # 秒
NO_CONTENT = 204
SUCCESS = b"Success"


def reachable(url: str) -> bool:
    """回 204，或者正文写着 Success。光回 200 不算：公共 Wi-Fi 没登录时会被转到登录页，回的也是 200。"""
    try:
        with urllib.request.urlopen(url, timeout=PROBE_TIMEOUT) as resp:
            return resp.status == NO_CONTENT or SUCCESS in resp.read(500)
    except (OSError, ValueError):
        return False


def online(ask: Callable[[str], bool] = reachable) -> bool:
    pool = ThreadPoolExecutor(len(PROBES))
    try:
        return any(x.result() for x in as_completed([pool.submit(ask, u) for u in PROBES]))
    finally:
        pool.shutdown(wait=False)
