"""系统小工具：剪贴板、按键名换键码、截窗口（失败重试）。"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import Quartz
from AppKit import NSPasteboard, NSPasteboardItem, NSPasteboardTypeHTML, NSPasteboardTypePNG, NSPasteboardTypeString
from Foundation import NSURL, NSData


def read_clipboard() -> str:
    """剪贴板里的字（没有字就空）。"""
    return str(NSPasteboard.generalPasteboard().stringForType_(NSPasteboardTypeString) or "")


def write_clipboard(text: str) -> None:
    board = NSPasteboard.generalPasteboard()
    board.clearContents()
    board.setString_forType_(text, NSPasteboardTypeString)


def write_clipboard_image(png: bytes) -> None:
    """放一张图进剪贴板：哪儿都能粘贴。"""
    board = NSPasteboard.generalPasteboard()
    board.clearContents()
    board.setData_forType_(NSData.dataWithBytes_length_(png, len(png)), NSPasteboardTypePNG)


def write_clipboard_files(paths: list[Path]) -> None:
    """放几个文件进剪贴板（和在文件夹里选中几个再复制一样）：聊天软件、文件夹里粘贴一次就是全部。"""
    board = NSPasteboard.generalPasteboard()
    board.clearContents()
    board.writeObjects_([NSURL.fileURLWithPath_(str(p.resolve())) for p in paths])


@contextmanager
def borrowed_clipboard(text: str, html: str = "") -> Iterator[None]:
    """临时用一下剪贴板：用户原来的内容（图片、文件也算）先存好，用完原样放回去。"""
    board = NSPasteboard.generalPasteboard()
    kept = [{kind: item.dataForType_(kind) for kind in item.types()} for item in board.pasteboardItems() or []]
    write_clipboard(text)
    if html:
        board.setString_forType_(html, NSPasteboardTypeHTML)
    mine = board.changeCount()
    try:
        yield
    finally:
        if board.changeCount() == mine:  # 这期间用户自己复制了新的：留着新的
            items = []
            for data in kept:
                item = NSPasteboardItem.alloc().init()
                for kind, value in data.items():
                    if value is not None:
                        item.setData_forType_(value, kind)
                items.append(item)
            board.clearContents()
            if items:
                board.writeObjects_(items)


def grab(capture, geo):
    """截窗口。系统截屏工具偶尔失败一下（返回错误、卡住）：等一会儿再截，三次都不行才报错。"""
    for attempt in range(3):
        try:
            return capture(geo)
        except (subprocess.SubprocessError, OSError):
            if attempt == 2:
                raise
            time.sleep(0.5)
    return None


# macOS 虚拟键码，顺序就是键码。10 是部分键盘才有的 § 键：漏了它，b 以后的字母和数字全错一位（按 R 发出去的是 E）
LETTERS = {k: v for k, v in zip("asdfhgzxcv§bqweryt123465=97-80]ou[ip", range(36), strict=True) if k != "§"}


KEYS = {**{k: v for k, v in LETTERS.items() if k not in "]["}, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
         "minus": 27, "plus": 24, "equal": 24, ",": 43, ".": 47, "/": 44, ";": 41, "'": 39, "\\": 42, "`": 50, "[": 33, "]": 30,
         "enter": 36, "return": 36, "回车": 36, "tab": 48, "space": 49, "空格": 49, "backspace": 51, "delete": 51, "退格": 51,
         "forwarddelete": 117, "escape": 53, "esc": 53, "left": 123, "right": 124, "down": 125, "up": 126,
         "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
         **{f"f{i}": c for i, c in enumerate((122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111), start=1)}}


MODS = {"cmd": Quartz.kCGEventFlagMaskCommand, "command": Quartz.kCGEventFlagMaskCommand,
         "ctrl": Quartz.kCGEventFlagMaskControl,
         "control": Quartz.kCGEventFlagMaskControl, "alt": Quartz.kCGEventFlagMaskAlternate,
         "option": Quartz.kCGEventFlagMaskAlternate, "shift": Quartz.kCGEventFlagMaskShift}


def key_event(combo: str) -> tuple[int, int] | None:
    """「cmd+shift+a」→（键码, 修饰键）。不认识的键返回 None。"""
    parts = [p.strip().casefold() for p in combo.replace("＋", "+").split("+") if p.strip()]
    if not parts:
        return None
    flags = 0
    for mod in parts[:-1]:
        flag = MODS.get(mod)
        if flag is None:
            return None
        flags |= flag
    code = KEYS.get(parts[-1])
    return None if code is None else (code, flags)
