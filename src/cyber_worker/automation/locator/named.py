"""按名字盯一个群 / 一个人：所有聊天软件都一样的地方只有「名字显示在屏幕上」，别的（红点什么颜色、在哪、
列表会不会上下跳）都不写死。

- 列表里找名字（same_name）：完全一样；显示不全带省略号的，前半截对得上也算；名字后面跟着人数「(683)」也算。
  不模糊匹配：「张三丰」不是「张三」，点错了比找不到更糟。
- 名字那一行（row_of）：以名字为准往下包住预览那一行，左右是名字所在的那一栏（头像、未读标记都在里面）。
- 正开着的是不是它（title_has）：监控区域正上方那一条（聊天窗口的标题）里有这个名字。
"""

from __future__ import annotations

from cyber_worker.automation.locator.text import ELLIPSIS, normalize
from cyber_worker.automation.vision.ocr import TextBox

TITLE_H = 64  # 监控区域上面这么高（点）一条当标题看
ROW_UP = 0.6  # 名字那一行往上包这么多个字高（头像比字高）
ROW_DOWN = 2.8  # 往下包这么多个字高：名字下面那行预览、时间、未读数
AFTER_NAME = "(（[【 ·-"  # 名字后面跟着这些的也算这个名字：「家庭群(5)」「家庭群 · 3 人」


def same_name(text: str, name: str) -> bool:
    t, n = text.strip(), normalize(name)
    cut = False
    for e in ELLIPSIS:
        if t.endswith(e):
            t, cut = t[: -len(e)], True
            break
    t = normalize(t)
    if not t or not n:
        return False
    if t == n:
        return True
    if cut:  # 显示不全：「周末徒步…」
        return len(t) >= 2 and n.startswith(t)
    if t.startswith(n):  # 「家庭群(5)」：名字后面紧跟着人数
        rest = text.strip()[len(name.strip()):][:1]
        return rest != "" and rest in AFTER_NAME
    return False


def find_name(boxes: list[TextBox], name: str) -> TextBox | None:
    """列表里这个名字（点）；好几处都对得上时取最上面的。"""
    hits = [b for b in boxes if same_name(b.text, name)]
    return min(hits, key=lambda b: (b.y, b.x)) if hits else None


def title_has(boxes: list[TextBox], name: str) -> bool:
    """标题那一条里有没有这个名字（标题常带人数、备注：包含就算）。"""
    n = normalize(name)
    return bool(n) and any(n in normalize(b.text) for b in boxes)


def title_strip(region: tuple[float, float, float, float]) -> tuple[float, float, float, float] | None:
    """监控区域正上方那一条（点）：聊天窗口的标题一般就在这里。区域贴着窗口顶时没有。"""
    x, y, w, _ = region
    top = max(0.0, y - TITLE_H)
    return (x, top, w, y - top) if y - top >= 12 else None


def row_of(box: TextBox, cuts: list[float], width: float) -> tuple[float, float, float, float]:
    """名字所在的那一行（点）：左右到名字所在那一栏的边（cuts 是分栏线），上下包住头像和预览。"""
    left = max([c for c in cuts if c <= box.x] or [0.0])
    right = min([c for c in cuts if c > box.x + box.w / 2] or [width])
    top = max(0.0, box.y - ROW_UP * box.h)
    return left, top, right - left, box.y + ROW_DOWN * box.h - top
