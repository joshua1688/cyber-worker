"""截好的图除了存进图片库，还要去哪：复制到剪贴板（copy）、另存到文件夹（save）。用户说了才做。"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cyber_worker.automation.media import captures

DOWNLOADS = "downloads"  # save 写它：存到用户的「下载」文件夹


def deliver(root: Path, rel: str, args: dict[str, Any], label: str, clipboard: Callable[[bytes], None] | None) -> str:
    """照 copy / save 送出去，回接在结果后面的话；没写就是空的。"""
    out = []
    path = captures.resolve(root, rel)
    if args.get("copy"):
        if clipboard is None:
            out.append("复制失败：这台电脑上还不能把图放进剪贴板，图已经存好了，照实告诉用户")
        else:
            clipboard(path.read_bytes())
            out.append("已复制到剪贴板")
    folder = str(args.get("save") or "").strip()
    if folder:
        to = captures.downloads_dir() if folder.casefold() == DOWNLOADS else Path(folder).expanduser()
        if not to.is_dir():
            out.append(f"另存失败：没有「{folder}」这个文件夹，问用户存到哪")
        else:
            stem = re.sub(r'[\\/:*?"<>|\s]+', "-", label)[:30].strip("-.") or "截图"
            try:
                saved = captures.copy_to(path, to, f"{stem} {time.strftime('%Y-%m-%d %H.%M.%S')}")
                out.append(f"另存到了 {saved}")
            except OSError as e:
                out.append(f"另存失败：{e.strerror or e}")
    return "".join(f"。{x}" for x in out)
