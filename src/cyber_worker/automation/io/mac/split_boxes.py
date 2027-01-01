"""一格一个字的框（验证码、取件码、卡号分段）：整串打进第一格只留得下一个字，剩下的照顺序放进后面几格。"""
from __future__ import annotations

from cyber_worker.automation.io.mac import ax

WIDE_MAX = 90.0   # 一格最宽多少点：再宽就是普通输入框
SAME = 6.0        # 一组的格子大小、高低最多差多少点
UP = 4            # 往上找几层
KIDS_MAX = 40


def _fields(root, deep: int = 3) -> list:
    out = []
    for kid in (ax.attr(root, "AXChildren") or [])[:KIDS_MAX]:
        if ax.attr(kid, "AXRole") == "AXTextField":
            out.append(kid)
        elif deep:
            out += _fields(kid, deep - 1)
    return out


def row_of(box) -> list:
    """和 box 排在一行、一样大的小格子，从 box 开始往右；不是这种框是空的。"""
    at = ax.frame_of(box)
    if at is None or at[2] > WIDE_MAX:
        return []
    above = box
    for _ in range(UP):
        above = ax.attr(above, "AXParent")
        if above is None:
            return []
        fields = _fields(above)
        if len(fields) > 1:
            break
    else:
        return []
    placed = [(f, e) for e in fields if (f := ax.frame_of(e)) is not None]
    same = [(f, e) for f, e in placed if abs(f[1] - at[1]) < SAME and abs(f[2] - at[2]) < SAME and f[0] >= at[0] - 1]
    return [e for _, e in sorted(same, key=lambda x: x[0][0])]


def spread(box, text: str) -> bool:
    """一格一个字放好，读回来都对才算。格子数和字数不一样的不动。"""
    row = row_of(box)
    if len(text) < 2 or len(row) != len(text) or any(c.isspace() for c in text):
        return False
    for one, ch in zip(row, text, strict=True):
        ax.AX.AXUIElementSetAttributeValue(one, "AXFocused", True)
        if ax.attr(one, "AXValue") != ch and ax.AX.AXUIElementSetAttributeValue(one, "AXValue", ch) != 0:
            return False
    return all(ax.attr(one, "AXValue") == ch for one, ch in zip(row, text, strict=True))
