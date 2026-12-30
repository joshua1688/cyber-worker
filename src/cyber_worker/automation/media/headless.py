"""后台网页（headless browser）：在一个看不见的网页里跑一段脚本，把脚本报上来的东西一行行读回来。

找什么由脚本决定（找视频 sniff.js、读标题 page_title.js），各平台共用；每个平台只有一个薄外壳，命令行和输出都一样：
  外壳 链接 最多等几秒 脚本路径 → 每行一个 JSON：脚本 report() 的对象；网页标题变了再给一行 {"title"}。
macOS 外壳是 studio/cover/headless.swift，编到 user_data/bin，路径经环境变量 ENV 交给下载子进程。
Windows 外壳（WebView2）还没写：没有外壳时 available() 是 False，调用方自己退一步。
公开网页：不带登录状态、不出声；一般只看，解析网页（parse_service.filled）会填链接、点「解析」。
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path

ENV = "CW_HEADLESS"
SCALE_ENV = "CW_SNAP_SCALE"  # 截图按几倍画
APP = "赛博打工人后台网页.app"
EXE = "headless"
TICK = 0.2     # 没有新的一行时，每隔这么久交回一次 None，好让调用方看时间
SPARE = 2.0    # 外壳到时间自己退出；多等这么久还没退就收掉


def helper(user_data: Path) -> Path:
    return user_data / "bin" / APP / "Contents" / "MacOS" / EXE


def env_for(user_data: Path) -> dict[str, str]:
    path = helper(user_data)
    return {ENV: str(path)} if path.is_file() else {}


def available(path: str | None = None) -> bool:
    path = path or os.environ.get(ENV)
    return bool(path) and Path(path).is_file()


def run(url: str, script: Path, wait: float, path: str | None = None, snap_to: str = "",
        scale: int = 0) -> Iterator[dict | None]:
    """打开网页跑脚本：交回每一行（dict），没有新的一行时每 TICK 秒交回 None。
    snap_to：网页报 {"snap": 位置} 时外壳把那一块截成 PNG 存到这里，交回 {"snapped": 路径}；scale：按几倍截，0 = 外壳自己定的。
    外壳退出或到时间就结束；调用方提前不要了就 close()（用 contextlib.closing），外壳随即收掉。"""
    path = path or os.environ.get(ENV)
    if not available(path):
        return
    try:
        proc = subprocess.Popen([path, url, str(wait), str(script), *([snap_to] if snap_to else [])], stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True,
                                env={**os.environ, SCALE_ENV: str(scale)} if scale else None)
    except OSError:
        return
    rows: queue.Queue = queue.Queue()
    threading.Thread(target=lambda: [rows.put(x) for x in proc.stdout], daemon=True).start()
    end = time.monotonic() + wait + SPARE
    try:
        while time.monotonic() < end:
            try:
                line = rows.get(timeout=TICK)
            except queue.Empty:
                if proc.poll() is not None and rows.empty():
                    return
                yield None
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row
    finally:
        if proc.poll() is None:
            proc.kill()
