"""一长列格式一样的记录（车次、航班、账单、排片）：一行里并排好几格，几行一条，一条条往下重复。

聊天和动态按头像、名字整理（read.py）；这种没有「谁说的」，照那样整理会把一条的几格拆散、配错。
这里只看排版：格子上下对不对得齐、同样的一行是不是反复出现，不认是哪个程序。认不准就返回 None，照原来的整理。"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable
from statistics import median

import numpy as np

from cyber_worker.automation.vision.avatars import Block
from cyber_worker.automation.vision.ocr import TextBox

TALL = 2.5  # 长图至少比宽长这么多倍才看：一两屏的重复不够，看不准
SAMPLE = 3500  # 先认最上面这么多行（像素），看是不是这种列表
CHUNK, LEAD = 5000, 200  # 一段认多高；往上多看一点，压在段边上的字才完整
CELLS = 3  # 一行并排至少几格
WIDE = 0.6  # 并排的几格从左到右占内容宽的这么多：聊天气泡里的表格截图没这么宽
SHARE = 0.6  # 并排的行里的字占全部字的这么多，才是这种列表
ALIGNED = 0.7  # 并排的行里，这么多格在别的行的同一列上也有
TAG_NEAR = 0.4  # 记录上方的小标签离它的第一行不到这么多个字高
REPEATS = 4  # 同样的一行至少出现几次

Row = list[TextBox]


def text_rows(boxes: list[TextBox]) -> list[Row]:
    """高度上对得上的字算一行，行里从左到右。"""
    out: list[Row] = []
    for b in sorted(boxes, key=lambda b: b.y + b.h / 2):
        middle = b.y + b.h / 2
        if out and abs(middle - median(o.y + o.h / 2 for o in out[-1])) < 0.5 * min(b.h, median(o.h for o in out[-1])):
            out[-1].append(b)
        else:
            out.append([b])
    return [sorted(r, key=lambda b: b.x) for r in out]


def _shape(text: str) -> str:
    """字的样子：「11:24」→「9:9」，「¥149起」→「¥9字」。"""
    return re.sub(r"[\u4e00-\u9fff]+", "字", re.sub(r"[A-Za-z]+", "A", re.sub(r"\d+", "9", text.strip())))


def _anchor(rows: list[Row], width: float) -> str | None:
    """每条记录开头那一行（字最大、反复出现的）第一格的样子；不是这种列表是 None。"""
    if not rows:
        return None
    left, right = min(r[0].x for r in rows), max(b.x + b.w for r in rows for b in r)
    many = [r for r in rows if len(r) >= CELLS and r[-1].x + r[-1].w - r[0].x >= WIDE * (right - left)]
    if right - left < WIDE * width or len(many) < REPEATS or sum(map(len, many)) < SHARE * sum(map(len, rows)):
        return None
    tol = median(b.h for r in many for b in r)
    cells = [(k, b) for k, r in enumerate(many) for b in r]
    matched = sum(sum(j != k and (abs(b.x - o.x) < tol or abs(b.x + b.w / 2 - o.x - o.w / 2) < tol)
                      for j, o in cells) >= REPEATS - 1 for k, b in cells)
    if matched < ALIGNED * len(cells):
        return None
    kinds: dict[str, list[Row]] = defaultdict(list)
    for r in many:
        kinds[_shape(r[0].text)].append(r)
    often = {s: rs for s, rs in kinds.items() if len(rs) >= REPEATS}
    return max(often, key=lambda s: median(r[0].h for r in often[s])) if often else None


def _top(r: Row) -> float:
    return min(b.y for b in r)


def _bottom(r: Row) -> float:
    return max(b.y + b.h for b in r)


def group(boxes: list[TextBox], width: float) -> list[Block] | None:
    """认出来的字 → 一条记录一段，段里一行一行用「｜」隔开；不是这种列表是 None。"""
    rows = text_rows([b for b in boxes if b.text.strip()])
    shape = _anchor(rows, width)
    if shape is None:
        return None
    starts = [i for i, r in enumerate(rows) if len(r) >= CELLS and _shape(r[0].text) == shape]
    for k, i in enumerate(starts):  # 紧贴在开头那行上面的小标签（「复兴号」）是这一条的，不是上一条的
        floor = starts[k - 1] if k else 0
        near = TAG_NEAR * max(b.h for b in rows[i])
        while i - 1 > floor and len(rows[i - 1]) < CELLS and _top(rows[i]) - _bottom(rows[i - 1]) < near:
            i -= 1
        starts[k] = i
    parts = [[r] for r in rows[:starts[0]]] + [rows[a:b] for a, b in zip(starts, [*starts[1:], len(rows)], strict=True)]
    out = []
    for part in parts:
        cells = [b for r in part for b in r]
        x, y = min(b.x for b in cells), min(b.y for b in cells)
        out.append(Block("text", "｜".join(" ".join(b.text.strip() for b in r) for r in part), x, y,
                         max(b.x + b.w for b in cells) - x, max(b.y + b.h for b in cells) - y))
    return out


def read_records(image: np.ndarray, read: Callable[[np.ndarray], list[TextBox]]) -> list[Block] | None:
    """长图是一条条记录的列表就按记录读；不是（或者不够长）返回 None。先认一小截，不是就不往下认。"""
    height, width = image.shape[:2]
    if height < TALL * width or _anchor(text_rows(read(image[:SAMPLE])), width) is None:
        return None
    boxes: list[TextBox] = []
    for top in range(0, height, CHUNK):
        start = max(0, top - LEAD)
        for b in read(image[start:min(height, top + CHUNK + LEAD)]):
            if top <= b.y + start < top + CHUNK:
                boxes.append(TextBox(b.text, b.x, b.y + start, b.w, b.h, b.score))
    return group(boxes, width)
