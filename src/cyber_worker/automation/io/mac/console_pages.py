"""占满整屏的对话程序：终端里只留得住眼前这一屏。用翻页键往上翻，按重叠的几行拼成完整的内容，再翻回最底下。"""

from __future__ import annotations

import re
import time
from collections.abc import Callable

ANCHOR = 3       # 几行一样才算接得上
ANSWER_PAGES = 15  # 一次回答最多往上翻几页
ALL_PAGES = 60   # 读全部时最多翻几页
TURN_WAIT = 1.0  # 按了翻页，画面最多这么久内变
POLL = 0.05
PINNED = 3       # 钉在最上面的最多几行
HEAD = 30        # 认刚发出去的那句话，看开头几个字
_MARK = re.compile(r"^\s*[^\w\s]{1,2}\s+(\S.*)$")  # 「❯ 说的话」


def _shared(a: list[str], b: list[str]) -> int:
    """开头有几行一样。"""
    return next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), min(len(a), len(b)))


def _find(lines: list[str], want: list[str]) -> int | None:
    """want 这几行（有字的）连着出现在哪；最后一处。"""
    if sum(1 for x in want if x.strip()) < min(ANCHOR, len(want)):
        return None
    for i in range(len(lines) - len(want), -1, -1):
        if lines[i:i + len(want)] == want:
            return i
    return None


def _anchor(lines: list[str], start: int) -> list[str]:
    """从 start 起、刚好含 ANCHOR 行有字的一段。"""
    got = 0
    for i in range(start, len(lines)):
        got += bool(lines[i].strip())
        if got == ANCHOR:
            return lines[start:i + 1]
    return []


def join(upper: list[str], lower: list[str], so_far: list[str]) -> list[str] | None:
    """往上翻一页得到 upper（原来那页是 lower，so_far 从 lower 第一行开始）：接在前面。接不上返回 None。"""
    pinned = _shared(upper, lower)  # 钉在最上面不动的行；钉着的提问换了一句时，跳过它再找
    for skip in range(pinned, pinned + PINNED + 1):
        want = _anchor(lower, skip)
        at = _find(upper, want) if want else None
        if at is not None and at >= skip:
            return upper[:at] + so_far[skip:]
    return None


def since(lines: list[str], sent: str) -> list[str] | None:
    """从刚发出去的那句话起。第一行不算：那可能是钉在最上面的提问，不是它原来的位置。没找到返回 None。"""
    head = " ".join(sent.split("\n", 1)[0].split())[:HEAD]
    if not head:
        return None
    for i in range(len(lines) - 1, 0, -1):
        said = _MARK.match(lines[i])
        if said and " ".join(said[1].split()).startswith(head):
            return lines[i:]
    return None


def collect(frame: Callable[[], list[str]], press: Callable[[str], None], sent: str, pages: int,
            alive: Callable[[], object] = lambda: None) -> list[str]:
    """从最底下往上翻，返回拼好的内容（翻到刚发出去的那句 sent 为止），最后翻回原处。"""
    lower = frame()
    whole, turned = list(lower), 0
    try:
        while turned < pages and since(whole, sent) is None:
            alive()
            press("pageup")
            end = time.monotonic() + TURN_WAIT
            upper = frame()
            while upper == lower and time.monotonic() < end:
                time.sleep(POLL)
                upper = frame()
            if upper == lower:
                break
            turned += 1
            time.sleep(POLL)
            upper = frame()  # 画完整了再读
            joined = join(upper, lower, whole)
            if joined is None:
                break
            whole, lower = joined, upper
    finally:
        for _ in range(turned + 1 if turned else 0):
            press("pagedown")
    after = since(whole, sent)
    return whole if after is None else after
