"""两句话是不是同一个要求（近似重复检测）：猜下一句、认出「又要一遍」、数常做的事都用它。"""
from __future__ import annotations

import difflib
import re

SAME = 0.8          # 和用户说过的话像到这个程度、数字也一样，就是同一句


def _bare(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?「」『』《》\"']+", "", text).casefold()


def same_request(a: str, b: str, near: float = SAME) -> bool:
    """两句话是不是同一个要求：字面几乎一样、提到的数字也一样（「下载第 112 集」和「下载第 113 集」是两件事）。
    near：字面要像到多少。"""
    x, y = _bare(a), _bare(b)
    if not x or not y or re.findall(r"\d+", x) != re.findall(r"\d+", y):
        return False
    return difflib.SequenceMatcher(None, x, y).ratio() >= near
