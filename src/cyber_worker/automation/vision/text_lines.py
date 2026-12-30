"""认字之后的文本行合并（text line merging）：检测模型遇到全角标点那样的空，会把一行字切成左右两个框。

切开的两个框同一行、首尾相接（往往还叠着几个像素）、底色一样；名字和它后面的头衔底色不同，中间也隔着空，不会被接上。
不接回去，离头像远的那一半会被当成不属于任何人的字丢掉。
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any

import numpy as np

from cyber_worker.automation.vision.ocr import TextBox

OVERLAP = 1.0      # 两个框最多叠这么多个字高
GAP = 0.1          # 隔得比这么多个字高还开：本来就是两段字
LEVEL = 0.35       # 中线差不到这么多个字高算同一行
SIZE = 0.7         # 一高一矮差得比这还多的不是同一行字
GROUND = 5         # 底色差不到这么多色阶算同一块底


def _ground(crop: np.ndarray, b: TextBox) -> np.ndarray:
    part = crop[max(0, int(b.y)):int(b.y + b.h) + 1, max(0, int(b.x)):int(b.x + b.w) + 1]
    return np.median(part.reshape(-1, part.shape[-1]), axis=0) if part.size else np.zeros(3)


def joined(crop: np.ndarray, boxes: Sequence[TextBox]) -> list[TextBox]:
    """把一行里被切开的框接回去，其余照原样、照原来的先后。"""
    out: list[TextBox] = []
    for b in sorted(boxes, key=lambda b: b.x):
        for i, a in enumerate(out):
            tall, small = max(a.h, b.h), min(a.h, b.h)
            if (small >= SIZE * tall and abs(a.y + a.h / 2 - b.y - b.h / 2) <= LEVEL * tall
                    and -OVERLAP * tall <= b.x - (a.x + a.w) <= GAP * tall and b.x + b.w > a.x + a.w
                    and np.abs(_ground(crop, a) - _ground(crop, b)).max() <= GROUND):
                y, bottom = min(a.y, b.y), max(a.y + a.h, b.y + b.h)
                out[i] = replace(a, text=a.text + b.text, y=y, w=b.x + b.w - a.x, h=bottom - y, score=min(a.score, b.score))
                break
        else:
            out.append(b)
    return sorted(out, key=lambda b: (b.y, b.x)) if len(out) < len(boxes) else list(boxes)


LABEL_GAP = 1.5  # 时间标签里日期和钟点之间的空，最多这么多个字高


def whole_labels(blocks: list[Any], stamp: Callable[[str], bool], lh: float) -> list[Any]:
    """「星期二」「22:35」被切成左右两段的时间标签接成一个：两段各自都像时间，后一段会盖掉前一段写的是哪天。
    接起来还是一个时间的才接。"""
    out: list[Any] = []
    for b in sorted(blocks, key=lambda b: b.x):
        mate = next((i for i, a in enumerate(out)
                     if a.kind == b.kind == "text" and stamp(a.text) and stamp(b.text)
                     and abs(a.y + a.h / 2 - b.y - b.h / 2) <= LEVEL * lh and -lh <= b.x - a.x - a.w <= LABEL_GAP * lh
                     and stamp(f"{a.text.strip()} {b.text.strip()}")), None)
        if mate is None:
            out.append(b)
            continue
        a = out[mate]
        y, bottom = min(a.y, b.y), max(a.y + a.h, b.y + b.h)
        out[mate] = replace(a, text=f"{a.text.strip()} {b.text.strip()}", y=y, h=bottom - y, w=b.x + b.w - a.x)
    return out
