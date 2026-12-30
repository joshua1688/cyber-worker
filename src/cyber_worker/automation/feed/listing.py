"""列表的一屏：一行行读出来，前后两屏按重合的行接成一整串。

触屏设备的列表（评论、动态）每条是列表控件的一行，行里的字完整、有先后；屏幕边上的行只露出一部分，
接的时候和另一屏里的那一半合起来。"""
from __future__ import annotations

from dataclasses import dataclass, field

from cyber_worker.automation.feed import when

Rect = tuple[float, float, float, float]  # x, y, 宽, 高

ALIKE = 0.6  # 列表外面的字有这么多一样：还是同一页


@dataclass
class Leaf:
    text: str
    box: Rect


@dataclass
class Row:
    leaves: list[Leaf]
    box: Rect
    top_cut: bool = False  # 贴着列表的上边 / 下边：可能只露出一部分
    bottom_cut: bool = False
    pics: list[Rect] = field(default_factory=list)  # 完整露出来的配图
    saved: list[str] = field(default_factory=list)  # 配图存好的编号
    opened: bool = False  # 下面的回复点开读过了
    replies: list[Row] = field(default_factory=list)

    @property
    def texts(self) -> list[str]:
        return [x.text for x in self.leaves]

    @property
    def content(self) -> set[str]:
        """拿来认是不是同一行的字：时间、数字会变，不算。"""
        return {t for t in self.texts if len(t) >= 2 and not t.replace(" ", "").isdigit() and not when.parse(t)}


@dataclass
class Listing:
    rows: list[Row]
    box: Rect
    outside: frozenset[str] = frozenset()  # 列表外面的字：看得出换没换页
    page: Rect | None = None  # 外面那层（会收起视频、标题的）滚动区的框

    def same_page(self, other: Listing) -> bool:
        """还是同一页的同一个列表（里面的内容可以不同）。只比上下边：左右边在切换标签的动画之后常是旧值。"""
        if abs(self.box[1] - other.box[1]) > 2 or abs(self.box[3] - other.box[3]) > 2:
            return False
        both = self.outside | other.outside
        return not both or len(self.outside & other.outside) >= ALIKE * len(both)

    def look(self) -> list[tuple[list[str], int]]:
        return [(r.texts, round(r.box[1])) for r in self.rows]


def same(a: Row, b: Row) -> bool:
    """两屏里的是不是同一行。露出一部分的：一半的字都在另一半里；两边都不全的有共同的字就算。"""
    if a.texts == b.texts:
        return True
    x, y = a.content, b.content
    cut_a, cut_b = a.top_cut or a.bottom_cut, b.top_cut or b.bottom_cut
    if not (cut_a or cut_b):
        return bool(x) and x == y
    if not x or not y:  # 只露出时间、按钮那一截：看它两边的行对不对得上
        return (cut_a and not x) or (cut_b and not y)
    return x <= y or y <= x or (cut_a and cut_b and bool(x & y))


def joined(a: Row, b: Row) -> Row:
    """同一行的前后两次：用完整的那次；两次都不全就把字合起来。"""
    cut_a, cut_b = a.top_cut or a.bottom_cut, b.top_cut or b.bottom_cut
    if cut_a and cut_b:
        have = set(a.texts)
        leaves, top, bottom = a.leaves + [x for x in b.leaves if x.text not in have], a.top_cut, b.bottom_cut
    else:
        one = a if cut_b else b
        leaves, top, bottom = one.leaves, one.top_cut, one.bottom_cut
    return Row(leaves, b.box, top, bottom, b.pics if len(b.pics) >= len(a.pics) else a.pics, a.saved,
               a.opened or b.opened, a.replies or b.replies)


def append(acc: list[Row], rows: list[Row]) -> int | None:
    """把新的一屏接到后面，返回这一屏从第几行开始；没有重合接不上返回 None（acc 不动）。"""
    if not acc:
        acc.extend(rows)
        return 0
    full = max(0, len(acc) - len(rows))
    for start in (*range(full, len(acc)), *range(full - 1, -1, -1)):  # 先按接在末尾试；整屏都读过（退回来了）再往前找
        n = min(len(acc) - start, len(rows))
        pairs = list(zip(acc[start:start + n], rows, strict=False))
        # 「共 3 条回复」这种到处都有的行、只露出按钮的行自己不算数，至少要有一行认得准
        if all(same(a, b) for a, b in pairs) and any(a.content & b.content and len(a.leaves) > 1 for a, b in pairs):
            acc[start:start + n] = [joined(a, b) for a, b in pairs]
            acc.extend(rows[n:])
            return start
    return None
