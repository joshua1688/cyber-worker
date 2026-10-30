"""「读取」步骤：把窗口里框出的一块读成一段一段（从上到下）：一行字一段，一张图片一段（记成「[图片]」占位）。

监控拿这些段和上次读到的对齐，找出新的；以后由大模型把它们整理成「谁 · 类型 · 内容」的条目。
图片只记位置不看内容：头像比图片小（MIN_IMAGE 以下），不算；带字的方块（聊天气泡）也不算。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np

from cyber_worker.flow.vision.ocr import TextBox

MIN_IMAGE = 60  # 图片至少这么宽、这么高（点）：头像、表情小图标不算
IMAGE = "[图片]"


@dataclass(frozen=True)
class Block:
    kind: Literal["text", "image"]
    text: str  # 认出的字；图片是「[图片]」
    x: float  # 窗口内，点
    y: float
    w: float
    h: float


def find_images(crop: np.ndarray, text_px: list[tuple[float, float, float, float]], scale: float) -> list[tuple]:
    """区域里的图片（像素框）：边缘多、够大、里面基本没有字、不是整块区域本身。"""
    g = cv2.cvtColor(crop[:, :, :3], cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    edges = cv2.dilate(cv2.Canny(g, 40, 120), np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    side, area = MIN_IMAGE * scale, crop.shape[0] * crop.shape[1]
    out = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if w < side or h < side or w * h > 0.8 * area or g[y:y + h, x:x + w].std() < 12:
            continue
        covered = sum(max(0, min(x + w, tx + tw) - max(x, tx)) * max(0, min(y + h, ty + th) - max(y, ty))
                      for tx, ty, tw, th in text_px)
        if covered < 0.15 * w * h:  # 字占得多的是气泡、卡片，不是图片
            out.append((x, y, w, h))
    return out


def read_region(shot: np.ndarray, scale: float, region: tuple[float, float, float, float],
                read: Callable[[np.ndarray], list[TextBox]]) -> list[Block]:
    """region：窗口内的区域（点）。read：认字（Ocr.read）。返回从上到下（同一行从左到右）的段。"""
    rx, ry, rw, rh = region
    x0, y0 = max(0, int(rx * scale)), max(0, int(ry * scale))
    crop = shot[y0:int((ry + rh) * scale), x0:int((rx + rw) * scale)]
    if crop.size == 0:
        return []
    boxes = read(crop)
    # 只有一个字、又比一般的字行高出一大截的：多半是头像、图标被认成了字（圆角头像常认成「0」）
    line = float(np.median([b.h for b in boxes])) if boxes else 0
    boxes = [b for b in boxes if not (len(b.text.strip()) <= 1 and b.h > 1.5 * line)]
    blocks = [Block("text", b.text, round((x0 + b.x) / scale, 1), round((y0 + b.y) / scale, 1),
                    round(b.w / scale, 1), round(b.h / scale, 1)) for b in boxes]
    for x, y, w, h in find_images(crop, [(b.x, b.y, b.w, b.h) for b in boxes], scale):
        blocks.append(Block("image", IMAGE, round((x0 + x) / scale, 1), round((y0 + y) / scale, 1),
                            round(w / scale, 1), round(h / scale, 1)))
    return reading_order(blocks)


def reading_order(blocks: list[Block]) -> list[Block]:
    """从上到下、同一行从左到右。先分行（中线差不到半个字高算同一行），再在行里按 x 排：
    聊天里左右两边的气泡、居中的时间差不多一样高，直接按 y 排会因为一两个像素前后颠倒，下次就对不齐了。"""
    if not blocks:
        return []
    texts = [b.h for b in blocks if b.kind == "text"]
    half = (float(np.median(texts)) if texts else 20.0) / 2
    rows: list[list[Block]] = []
    for b in sorted(blocks, key=lambda b: b.y + b.h / 2):
        mid = b.y + b.h / 2
        if rows and mid - (rows[-1][0].y + rows[-1][0].h / 2) <= half:
            rows[-1].append(b)
        else:
            rows.append([b])
    return [b for row in rows for b in sorted(row, key=lambda b: b.x)]
