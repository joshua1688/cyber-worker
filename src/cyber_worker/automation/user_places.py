"""用户的文件会放在哪：主文件夹（桌面、下载、文稿都在里面），和另外的盘（移动硬盘、U 盘、Windows 的 D 盘）。

系统盘上主文件夹以外的地方都是系统和程序的，不算。
"""
from __future__ import annotations

import os
import string
import sys
from pathlib import Path

SYSTEM = frozenset({"System Volume Information", "$RECYCLE.BIN", "Windows", "Program Files", "Program Files (x86)",
                    "ProgramData"})
VOLUMES = Path("/Volumes")
# Mac 上的聊天、办公沟通软件把收到的文件存在自己的文件夹里，前两处系统护着：没开「完全磁盘访问权限」连看都看不了
APP_FOLDERS = (Path("Library/Containers"), Path("Library/Group Containers"), Path("Library/Application Support"))
# 名字 → 它的文件夹名里有的字（小写）
CHATS = {"微信": ("tencent.xinwechat",), "QQ": ("com.tencent.qq",), "企业微信": ("tencent.wework",), "钉钉": ("dingtalk",),
         "飞书": ("lark", "feishu"), "腾讯会议": ("tencent.meeting",), "Telegram": ("telegram",), "WhatsApp": ("whatsapp",),
         "Slack": ("slack",), "Teams": ("microsoft.teams",), "Discord": ("discord",), "LINE": ("naver.line",),
         "Signal": ("signal",), "Skype": ("skype",)}


def disks() -> list[Path]:
    """现在接着的、系统盘以外的盘。"""
    if sys.platform == "win32":
        own = os.environ.get("SYSTEMDRIVE", "C:").upper()
        return [Path(f"{x}:\\") for x in string.ascii_uppercase if f"{x}:" != own and os.path.exists(f"{x}:\\")]
    try:
        return [p for p in sorted(VOLUMES.iterdir()) if not p.name.startswith(".") and not p.is_symlink() and p.is_mount()]
    except OSError:
        return []


def within(p: Path, home: Path) -> Path | None:
    """这个（已经 resolve 过的）路径在用户放文件的地方里：回它在那个地方里的相对路径；不在回 None。"""
    if p.is_relative_to(home):
        return p.relative_to(home)
    for disk in disks():
        if p.is_relative_to(disk) and not SYSTEM & set(p.relative_to(disk).parts):
            return p.relative_to(disk)
    return None


def _chat(folder: str) -> str:
    """这是哪个聊天软件的文件夹；都不是回空。"""
    low = folder.casefold()
    if low.startswith("com.apple."):
        return ""
    return next((name for name, marks in CHATS.items() if any(m in low for m in marks)), "")


def chat_folders(home: Path) -> tuple[list[Path], tuple[str, ...]]:
    """聊天软件存东西的文件夹，和装了、但没有权限看的是哪几个。"""
    ok: list[Path] = []
    locked: list[str] = []
    for root in APP_FOLDERS:
        try:
            boxes = [(name, p) for p in (home / root).iterdir() if (name := _chat(p.name))]
        except OSError:
            continue
        for name, box in boxes:
            own = root.name == "Containers"  # 这一处还装着软件的缓存、设置：只看放文件的几个
            try:
                next(iter(os.scandir(box / "Data" if own else box)), None)
            except PermissionError:
                locked.append(name)
                continue
            except OSError:
                continue
            inside = [box / "Data" / x for x in ("Documents", "Downloads", "Library/Application Support")] if own else [box]
            ok += [p for p in inside if p.is_dir() and not p.is_symlink()]  # 「下载」是快捷方式，指着用户自己的那个
    return ok, tuple(dict.fromkeys(locked))
