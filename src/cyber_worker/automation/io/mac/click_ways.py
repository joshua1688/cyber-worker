"""点击的自我修正（adaptive click strategy）：每个程序记住哪种控件按系统按钮没用、要真点，落点对准要点的那几个字。

- CLICK_WAYS：程序 → 这类控件（角色、子角色、网页 class）要直接真点。试出一次就记住，同一类后面不再先白按一下。
- part_rect：一行字里只有一截能点（「共 4 条回复，点击查看」只有「点击查看」是链接）：量出那几个字在屏幕上的框。
"""

from __future__ import annotations

from cyber_worker.automation.io.mac import ax
from cyber_worker.automation.io.mac.web import quote_span

Rect = tuple[float, float, float, float]

CLICK_WAYS: dict[str, set[tuple]] = {}  # 程序 → 要直接真点的几类控件
PART_NODES = 200
MIN_CHAR_W = 3.0  # 量出来每个字比这还窄：量得不对，不用


def kind_key(element) -> tuple:
    """这是哪一类控件：角色 + 子角色 + 网页里的 class（同一网站同一种按钮都一样）。"""
    classes = ax.attr(element, "AXDOMClassList") or []
    return (str(ax.attr(element, "AXRole") or ""), str(ax.attr(element, "AXSubrole") or ""),
            " ".join(sorted(str(c) for c in classes))[:120])


def press_is_dead(program: str, element) -> bool:
    return bool(program) and kind_key(element) in CLICK_WAYS.get(program, set())


def learn_real_click(program: str, element) -> None:
    if program:
        CLICK_WAYS.setdefault(program, set()).add(kind_key(element))


def part_rect(element, part: str) -> Rect | None:
    """element 里写着 part 的那几个字的框（屏幕坐标）。找不到、量不出就 None。"""
    if not part:
        return None
    budget = ax.Budget()
    budget.nodes = PART_NODES
    holders = ax.walk(element, lambda e: part in str(ax.attr(e, "AXValue") or ""), budget=budget)
    for node in sorted(holders, key=lambda e: len(str(ax.attr(e, "AXValue") or ""))):  # 最贴近那几个字的一块
        text = str(ax.attr(node, "AXValue") or "")
        span = quote_span(text, part)
        lines = ax.line_rects(node, *span) if span else []
        if lines and sum(r[2] for r in lines) >= len(part) * MIN_CHAR_W:
            x0, y0 = min(r[0] for r in lines), min(r[1] for r in lines)
            x1, y1 = max(r[0] + r[2] for r in lines), max(r[1] + r[3] for r in lines)
            return x0, y0, x1 - x0, y1 - y0
        if len(text.strip()) <= len(part) + 2 and (box := ax.frame_of(node)) is not None:  # 这块就只写着这几个字
            return box
    return None
