"""助手自己的浏览器里传文件（file upload）：网页要文件时不弹系统的选文件窗口，程序直接把文件交给网页。

浏览器（studio/cover/browser.swift 的 FileRequest）和这里用 user_data/uploads/<浏览器进程号>/ 里的文件传话，不走
cwbrowser:// 指令：那种地址网页自己也能发，会骗走本机文件。
request.json {id}：网页在等文件；answer.json {id, paths}：交过去的。收下了、网页跳走了，浏览器都会把 request.json 删掉。
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from cyber_worker.automation.live import LiveError

FOLDER = "uploads"
TAKE_WAIT = 5.0  # 放好以后等浏览器收下最多几秒
COPY_WAIT = 600.0  # 在别的磁盘上的大视频要真复制
POLL = 0.05
WAITING = "网页在等你选文件"
NOTE = WAITING + "（不会弹窗口）：用 choose_file 给完整路径，程序直接交给网页；不要再点一次上传按钮"


def folder_of(browser_app: Path, pid: int) -> Path:
    return browser_app.parent.parent / FOLDER / str(pid)


def request_id(folder: Path) -> str:
    """正在等文件的那一次的编号；没在等是空的。"""
    with suppress(OSError, ValueError, AttributeError):
        return str(json.loads((folder / "request.json").read_text("utf-8")).get("id") or "")
    return ""


def give(folder: Path, path: str, *, wait: float = TAKE_WAIT, sleep: Callable[[float], None] = time.sleep) -> str:
    """把 path 交给正在等文件的网页。成功返回一句结果；做不到抛 LiveError。"""
    want = request_id(folder)
    if not want:
        raise LiveError("网页现在没有在等文件：先点网页上添加图片 / 视频 / 附件的按钮")
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise LiveError(f"本机没有这个文件：{path}")
    # 克隆一份给浏览器读（同一块磁盘上不占地方）：直接读桌面、文稿里的，系统会弹窗口问权限。上传要读好一会儿，由浏览器下次启动时清
    copy = folder / want / os.path.basename(path)
    copy.parent.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(["/bin/cp", "-c", path, str(copy)], check=True, capture_output=True, timeout=COPY_WAIT)
    except (OSError, subprocess.SubprocessError) as e:
        raise LiveError(f"「{copy.name}」读不出来，没能交给网页") from e
    draft = folder / "answer.tmp"
    draft.write_text(json.dumps({"id": want, "paths": [str(copy)]}), "utf-8")
    draft.replace(folder / "answer.json")  # 写好了再换名：浏览器不会读到半截
    end = time.monotonic() + wait
    while request_id(folder) == want:
        if time.monotonic() >= end:
            (folder / "answer.json").unlink(missing_ok=True)
            raise LiveError(f"「{copy.name}」网页没有收下：再点一次网页上添加文件的按钮")
        sleep(POLL)
    if (folder / "answer.json").exists():  # 没读就不等了：网页跳走了
        (folder / "answer.json").unlink(missing_ok=True)
        raise LiveError("网页换了一页，文件没交上去：回到要传文件的那一页再点一次添加文件的按钮")
    return f"文件「{copy.name}」已经交给网页"
