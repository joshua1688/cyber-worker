"""控制步骤运行时要用的：条件怎么算、哪些步骤在哪个分支里。

步骤在工作流里是一串平的列表：分支里的步骤记着 inside（外层步骤的编号）和 other（在「否则」里），紧跟在外层后面。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from cyber_worker.automation.locator.text import normalize
from cyber_worker.automation.schema import Condition
from cyber_worker.automation.vision.ocr import TextBox


def pattern(text: str) -> re.Pattern:
    """条件里的字 → 正则：空白不算，「展开 N 条回复」的 N 代表任意数字（和编辑器里数「现在画面上有几处」一样）。"""
    parts = re.sub(r"\s+", "", text).split("N")
    return re.compile(r"\d+".join(re.escape(normalize(p)) for p in parts))


def count(cond: Condition, boxes: Iterable[TextBox], scale: float) -> int:
    """画面上有几处符合条件的字。region 是窗口里的点坐标，boxes 是截图里的像素。"""
    want = pattern(cond.text)
    r = cond.region
    hits = 0
    for b in boxes:
        cx, cy = (b.x + b.w / 2) / scale, (b.y + b.h / 2) / scale
        if r is not None and not (r.x <= cx <= r.x + r.w and r.y <= cy <= r.y + r.h):
            continue
        if want.search(normalize(b.text)):
            hits += 1
    return hits


def holds(cond: Condition, boxes: Iterable[TextBox], scale: float) -> bool:
    return (count(cond, boxes, scale) > 0) == cond.has


def under(steps: Sequence, root: str) -> set[str]:
    """root 里面的全部步骤（分支里的分支也算）。"""
    parent = {s.id: s.inside for s in steps}
    out = set()
    for s in steps:
        up = s.inside
        while up is not None:
            if up == root:
                out.add(s.id)
                break
            up = parent.get(up)
    return out


def not_taken(steps: Sequence, root: str, took_then: bool) -> set[str]:
    """判断走了一边，另一边的步骤（连同它们里面的）都跳过。"""
    skip_other = took_then  # 条件成立：跳过「否则」里的；不成立：跳过「里面」的
    direct = [s.id for s in steps if s.inside == root and s.other == skip_other]
    out = set(direct)
    for sid in direct:
        out |= under(steps, sid)
    return out
