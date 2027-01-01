"""试一下接上的模型能不能看图：给一张纯色小图，问是什么颜色。看不了图的模型能聊天，但没法照着屏幕操作。"""

from __future__ import annotations

import random
import struct
import zlib

from cyber_worker.engine.ports.llm import LLMError, Message

SIDE = 96  # 太小的图有的服务不收
WAIT = 30  # 秒
COLORS = {"红": (220, 30, 30), "绿": (20, 160, 60), "蓝": (30, 70, 220), "黄": (250, 215, 20), "黑": (0, 0, 0)}
ASK = "这张图整张是一种颜色。是红、绿、蓝、黄、黑里的哪一种？只回一个字。看不到图就回「无」。"


def swatch(rgb: tuple[int, int, int]) -> bytes:
    """一张纯色 PNG。"""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = (b"\0" + bytes(rgb) * SIDE) * SIDE
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", SIDE, SIDE, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def sees(llm, pick=random.choice) -> bool | None:
    """True 能看图，False 看不了，None 没试出来（太慢、断了、额度不够……）。"""
    name = pick(list(COLORS))
    try:
        said = llm.chat([Message("user", ASK, images=(swatch(COLORS[name]),))], max_seconds=WAIT)
    except LLMError as e:
        return False if e.status in (400, 404, 415, 422) else None  # 不收图片的服务直接报请求不对
    except Exception:  # noqa: BLE001 —— 只是试一下，不挡着往下走
        return None
    return name in said
