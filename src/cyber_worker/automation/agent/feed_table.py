"""读到的一行行本来是网页上的一张表（有表头，每行几格和表头对得上）：按栏目记，不当成评论去认谁说的、几个赞。"""

from __future__ import annotations

import re
from collections.abc import Sequence

SEP = " | "
ROWS_MIN = 3
WIDTH = range(3, 9)  # 几栏才当表格：两栏的和「名字 | 正文」分不开；再宽卡片放不下
HEAD_MAX = 12        # 表头一格最多这么多字
NUMBERED = 0.8       # 这么多行带数，才拿带数的行来认哪个是表头
PAGER_MIN = 2        # 翻页条至少露出这么多个控件，才从那里切掉

_PAGER = re.compile(r"^(?:首页|上一?页|下一?页|前一页|后一页|尾页|末页|[«‹<]?\s*(?:prev(?:ious)?|next|first|last)\s*[»›>]?"
                    r"|共\s*\d+\s*(?:条|页|项|个)(?:数据|记录|结果)?(?:[,，\s]*当前.{0,12})?|(?:当前|第)\s*\d+\s*(?:/\s*\d+)?\s*页"
                    r"|跳转|跳至|GO|[«‹<»›>]+)$", re.I)
_PAGE_NO = re.compile(r"^(?:\d{1,5}|…|\.{3}|\d+\s*/\s*\d+)$")
_BUTTON = re.compile(r"^(?:回复|点赞|赞|分享|转发|举报|reply|share|like|report)$", re.I)


def _parts(line: str) -> list[str]:
    return [p.strip() for p in line.split(SEP.strip()) if p.strip()]


def without_pager(line: str) -> str:
    """去掉粘在后面的翻页条（「共22条数据 | 首页 | 上一页 | 1 | 尾页」）；整行都是翻页条的变成空的。"""
    parts = _parts(line)
    at = len(parts)
    while at and (_PAGER.match(parts[at - 1]) or _PAGE_NO.match(parts[at - 1])):
        at -= 1
    while at < len(parts) and not _PAGER.match(parts[at]):  # 翻页条前面的数字是这一条自己的
        at += 1
    if sum(1 for p in parts[at:] if _PAGER.match(p)) < PAGER_MIN:
        return line
    return SEP.join(parts[:at])


def _shape(cell: str) -> str:
    """带数的格子是什么写法（「2026-09-28 09:42」→「9-9-9 9:9」）；没有数的是空的。"""
    return re.sub(r"\d+", "9", cell) if re.search(r"\d", cell) else ""


def _is_head(cells: Sequence[str]) -> bool:
    return (len(set(cells)) == len(cells)
            and all(len(c) <= HEAD_MAX and not re.search(r"\d|[。！？!?，,]", c) and not _BUTTON.match(c) for c in cells))


def table_of(lines: Sequence[str]) -> list[dict[str, str]]:
    """一行一个「栏目 → 内容」；不是表格、有一行格数对不上的是空的（宁可照旧，不把内容放错栏）。"""
    split = [_parts(without_pager(line)) for line in lines]
    best: tuple[list[str], list[list[str]]] | None = None
    full = 0  # 表里有几行带数（时间、价钱）
    for i, cells in enumerate(split):
        head, start = (cells, i + 1) if len(cells) > 1 else _stacked(split, i)
        rows = _rows_under(split, head, start) if len(head) in WIDTH and _is_head(head) else []
        if not rows:
            continue
        numbered = sum(1 for r in rows if any(_shape(c) for c in r))
        if best is None:
            best, full = (head, rows), numbered
        elif numbered == full >= NUMBERED * len(rows):  # 带数的行一行没少：前面那个是导航栏，离内容最近的才是表头
            best = head, rows
    return [dict(zip(best[0], r, strict=True)) for r in best[1]] if best else []


def _rows_under(split: list[list[str]], head: list[str], start: int) -> list[list[str]]:
    """表头下面连着的各行；格数对不上、带按钮的不是表格。"""
    body = [r for r in split[start:] if len(r) > 1 and r != head]  # 单独一段字的是标题、页脚；表头每屏都可能再读到
    n = next((k for k, r in enumerate(body) if len(r) != len(head)), len(body))
    rows, rest = body[:n], body[n:]
    if len(rows) < ROWS_MIN or any(_BUTTON.match(c) for r in rows for c in r):
        return []
    shapes = {_shape(c) for r in rows for c in r} - {""}
    # 后面还有同样写法的时间、数：是格数对不上的行，不是页脚
    return [] if any(_shape(c) in shapes for r in rest for c in r) else rows


def _stacked(split: list[list[str]], i: int) -> tuple[list[str], int]:
    """表头每格各读成一行的：表格第一行前面连着的几段字，格数照第一行的。"""
    n = 0
    while i + n < len(split) and len(split[i + n]) == 1:
        n += 1
    if i + n >= len(split) or n != len(split[i + n]):
        return [], i
    return [s[0] for s in split[i:i + n]], i + n


def to_feed(table: Sequence[dict[str, str]]) -> list[dict]:
    """表格的一行也是一条：show 的 read 按第几到第几行放，放出来还是表格。"""
    return [{"who": "", "text": SEP.join(row.values()), "time": "", "pics": [], "cells": dict(row)} for row in table]


def to_blocks(feed: Sequence[dict], rows_max: int) -> list[dict]:
    """放进卡片：一张表最多 rows_max 行，多的接着放下一张。"""
    head = list(feed[0]["cells"])
    return [{"type": "table", "columns": head, "rows": [list(f["cells"].values()) for f in feed[i:i + rows_max]]}
            for i in range(0, len(feed), rows_max)]
