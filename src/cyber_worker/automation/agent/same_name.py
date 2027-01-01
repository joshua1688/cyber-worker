"""画面上有两三处同名的东西（聊天标题和会话列表里的那一行、标签页和正文标题）：每一处说清在哪，点完说清点的是哪一处。

名字后面带了别的（人数、最后一条消息）也算同名：「某某群(1)」和「某某群 张三：在吗」。只看字和位置，不分哪个程序。
一样的多于 SAME_MAX 处的（每条评论下面的「回复」）不说：那是一条条内容各带一个，按行分组已经看得清。
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping

from cyber_worker.automation.agent.target_match import unmark

Rect = tuple[float, float, float, float]

SAME_MAX = 3
NAME_MIN = 3  # 名字至少几个字：太短的（「更多」「12」）同名是常事
BESIDE, ABOVE = 40, 12  # 中心差这么多点以上，才说得出左右、上下
ALIGNED = 14  # 左边对齐差不超过这么多点：同一列
COLUMN = 3  # 同一列里除了它还有这么多条：它是列表里的一条
_COUNT = re.compile(r"\s*[（(]\d+\+?[）)]$")  # 名字后面的人数、条数
_WORDS = re.compile(r"[^\W\d_]")
_SKIP = ("图标", "图片", "输入框", "下拉框", "勾选")


def _name(label: str) -> str:
    """去掉状态、人数，留名字；没有文字的（时间、数字、图标）是空的。"""
    text = _COUNT.sub("", unmark(label).strip()).casefold()
    return "" if len(text) < NAME_MIN or label.startswith(_SKIP) or not _WORDS.search(text) else text


def _inside(a: Rect, b: Rect) -> bool:
    """a 的中心在 b 里：一块和它里面的字，是同一处。"""
    return b[0] <= a[0] + a[2] / 2 <= b[0] + b[2] and b[1] <= a[1] + a[3] / 2 <= b[1] + b[3]


def _families(items: Mapping[str, str]) -> list[list[str]]:
    """同名的编号归在一起：名字一样，或者一个正好是另一个开头的那截（后面隔着空格）。"""
    names = {ref: name for ref, label in items.items() if (name := _name(label))}
    out, used = [], set()
    for ref, name in sorted(names.items(), key=lambda x: len(x[1])):  # 短的在前：长的带着别的内容
        if ref in used:
            continue
        family = [r for r, other in names.items() if r not in used and (other == name or other.startswith(name + " "))]
        used.update(family)
        if len(family) > 1:
            out.append(family)
    return out


def _side(at: Rect, others: list[Rect]) -> str:
    """和同名的别处比，它在哪边：「右边靠上」「最左边」「中间」。"""
    def rank(centre: Callable[[Rect], float], gap: float, low: str, high: str) -> str:
        mine, rest = centre(at), [centre(o) for o in others]
        if all(mine < r - gap for r in rest):
            return low
        return high if all(mine > r + gap for r in rest) else ""

    beside = rank(lambda r: r[0] + r[2] / 2, BESIDE, "左边", "右边")
    above = rank(lambda r: r[1] + r[3] / 2, ABOVE, "靠上", "靠下")
    return beside + above or "中间"


def notes(items: Mapping[str, str], rect_of: Callable[[str], Rect | None]) -> dict[str, str]:
    """编号 → 「同名 2 处，这是右边靠上、单独的那处」。没有同名的就是空的（不去问位置）。"""
    families = [f for f in _families(items) if len(f) <= SAME_MAX * 2]  # 一处常常认成套着的两项，多留一些再合
    if not families:
        return {}
    rects = {ref: r for ref, label in items.items() if not label.startswith("图标") and (r := rect_of(ref)) is not None}
    out = {}
    for family in families:
        places: list[list[str]] = []
        for ref in (r for r in family if r in rects):
            same = next((p for p in places if _inside(rects[ref], rects[p[0]]) or _inside(rects[p[0]], rects[ref])), None)
            if same is None:
                places.append([ref])
            else:
                same.append(ref)
        if not 1 < len(places) <= SAME_MAX:
            continue
        for place in places:
            at = rects[place[0]]
            column = {round(r[1] / ABOVE) for ref, r in rects.items()
                      if ref not in place and abs(r[0] - at[0]) <= ALIGNED and abs(r[1] - at[1]) > ABOVE}
            kind = "列表里的一条" if len(column) >= COLUMN else "单独的一处"
            where = _side(at, [rects[p[0]] for p in places if p is not place])
            out.update(dict.fromkeys(place, f"同名的有 {len(places)} 处，这是{where}、{kind}"))
    return out


def on_screen(items: Mapping[str, str], driver) -> dict[str, str]:
    """现在画面上的；读不到位置就不说。"""
    try:
        return notes(items, driver.rect)
    except Exception:  # noqa: BLE001 —— 只是补一句说明，读不到位置不能让这一步做不下去
        return {}
