"""聊天、动态里的头像：按边线找方块，再挑出排成一列、旁边有内容的。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np


@dataclass(frozen=True)
class Block:
    """读到的一条：有头像的地方是「谁说了什么」（who + text），没有头像的地方（群公告）是一段字，who 为空。"""

    kind: Literal["text", "image"]
    text: str  # 说了什么（几行用换行连起来）；图片是「[图片]」，图片上印着字就跟在后面
    x: float  # 窗口内，点
    y: float
    w: float
    h: float
    who: str | None = None  # 谁说的：名字；自己发的是「我」，私聊里没写名字的是「对方」
    pics: tuple[tuple[float, float, float, float], ...] = ()  # 这一条里的图（x, y, w, h，和上面同一套坐标）：动态的配图
    when: str = ""  # 这一条写的时间（「2小时前」「昨天 18:20」）：不算内容，读到哪停、什么时候发的要用


AVATAR_MIN, AVATAR_MAX = 1.1, 4.5  # 头像边长是一行字高的几倍：各家、各种分辨率的截图都按字的大小比
# （QQ 群成员 1.25 倍、聊天 2.1 倍、会话列表 2.6 倍，朋友圈 2.7 倍）；行内表情靠「排成一列、旁边有字」排除
AVATAR_REACH = 3  # 一条消息的字、图离它的头像不超过这么多个字高（横向）：居中的系统提示、时间不算谁的消息
FACE_LINE = 0.45  # 一行字大约有头像的这么高


def find_avatars(crop: np.ndarray, line: float) -> list[tuple]:
    """可能是头像的块（像素框）：差不多正方形、头像大小。头像里可以有字（群头像上的「杰科」）；
    短消息的方气泡（「好」）也会混进来，要再看位置（avatar_column）才算头像。"""
    g = cv2.cvtColor(crop[:, :, :3], cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    edges = cv2.dilate(cv2.Canny(g, 40, 120), np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)  # 不只要最外层：整块被框住时头像在里层
    lo, hi = AVATAR_MIN * line, AVATAR_MAX * line  # line：一行字高（像素）
    found = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        cut = x <= 1 or x + w >= crop.shape[1] - 1  # 贴着左右边、被框（截图）切掉一截的头像：高度对就算
        square = lo <= w <= hi and 0.8 <= w / h <= 1.25
        if lo <= h <= hi and (square or (cut and 0.4 * h <= w <= 1.25 * h)):
            found.append((x, y, w, h))

    def within(a: tuple, b: tuple) -> bool:
        return a != b and b[0] <= a[0] and b[1] <= a[1] and a[0] + a[2] <= b[0] + b[2] and a[1] + a[3] <= b[1] + b[3]

    found = [a for a in dict.fromkeys(found) if not any(within(a, b) for b in found)]  # 圆框的内圈、头像里的花纹不要

    def twin(a: tuple, b: tuple) -> bool:  # 左右紧挨着一个一样大的方块：九宫格里的照片，头像旁边不会这样
        return (a != b and abs(a[1] - b[1]) <= 0.1 * a[3] and abs(a[2] - b[2]) <= 0.1 * a[2]
                and min(abs(b[0] - (a[0] + a[2])), abs(a[0] - (b[0] + b[2]))) <= 0.3 * a[2])

    return [a for a in found if not any(twin(a, b) for b in found)]


PART_NEAR = 6  # 截图里先认出来的那一块，最多比头像低这么多个头像
MIRROR = 0.2  # 两边的头像大小、离边多远，差不到头像的这么多就算对称


def margin(a: Block, side: str, lo: float, hi: float) -> float:
    """头像离这一栏的边多远。"""
    return a.x - lo if side == "left" else hi - a.x - a.w


def avatar_column(cands: list[Block], blocks: list[Block], lo: float, hi: float, lh: float) -> list[tuple[Block, str]]:
    """一栏里真正的头像和它在哪边（left / right）：旁边紧挨着有字或图（它的名字、消息），
    同一边的头像左边（右边的看右边）排成一列；排得最齐的那一列才是，别的方块（行内表情、图标）不算。"""
    mid = (lo + hi) / 2

    def beside(a: Block, side: str) -> bool:
        reach = AVATAR_REACH * max(lh, FACE_LINE * a.h)  # 图里的小字会把行高拉低：再按头像大小量一次
        for b in blocks:
            if b.y > a.y + a.h + lh or b.y + b.h < a.y - lh:
                continue
            if side == "left" and a.x + a.w - lh / 2 <= b.x <= a.x + a.w + reach:
                return True
            if side == "right" and a.x - reach <= b.x + b.w <= a.x + lh / 2:
                return True
        return False

    out: list[tuple[Block, str]] = []
    main: list[tuple[Block, str]] = []  # 主头像列（不算楼中楼的小头像）：两边比大小只拿它们比
    for side in ("left", "right"):
        group = [a for a in cands if (a.x + a.w / 2 < mid) == (side == "left") and beside(a, side)]
        edge = (lambda a: a.x) if side == "left" else (lambda a: a.x + a.w)
        # 头像总在最外侧：左边的在最左、右边的在最右。九宫格里的照片也是一列列正方形、还更多，不能按多少挑
        # 被区域边切掉一截的方块只在这一边没有完整头像时才算（截图边上的头像）；不然区域边上的一条窄缝会成了「最外侧」
        whole = [a for a in group if a.h <= a.w * 1.25]
        pool = whole or group
        outermost = None if not pool else min(pool, key=edge) if side == "left" else max(pool, key=edge)
        best = [b for b in group if abs(edge(b) - edge(outermost)) <= lh / 2] if outermost else []
        if not best:
            continue
        size = float(np.median([a.h for a in best]))  # 按高度比：贴边被切掉一截的头像，宽度变了、高度没变
        # 同一列里旁边没认出字的头像（名字只有一个「*」）也是头像：它上面的字不能漏出来。
        # 大小要和这一列的头像差不多：输入框上的小图标、未读数的小圆块不算
        col = [a for a in cands if (a.x + a.w / 2 < mid) == (side == "left") and abs(edge(a) - edge(best[0])) <= lh / 2
               and 0.75 <= a.h / size <= 1.33]
        out += [(a, side) for a in col]
        main += [(a, side) for a in col]
        # 缩进一级的小头像：评论区的楼中楼回复，头像对着主评论名字的起点，比主头像小
        inner = edge(best[0]) + size if side == "left" else edge(best[0]) - size
        nested = [a for a in group if a not in col and 0.3 * size <= a.h <= 0.85 * size
                  and (0 <= edge(a) - inner <= 1.5 * lh if side == "left" else 0 <= inner - edge(a) <= 1.5 * lh)]
        if nested:
            ref = min(nested, key=edge) if side == "left" else max(nested, key=edge)
            out += [(a, side) for a in nested if abs(edge(a) - edge(ref)) <= lh / 2]
    if len({s for _, s in main}) == 1:  # 另一边的消息是张深色截图，边和底分不清、量不出挨没挨着：聊天两边对称，照对称的位置认
        side = main[0][1]
        size, gap = float(np.median([a.h for a, _ in main])), float(np.median([margin(a, side, lo, hi) for a, _ in main]))
        other = "right" if side == "left" else "left"
        pair = [(a, other) for a in cands if abs(margin(a, other, lo, hi) - gap) <= MIRROR * size
                and abs(a.h - size) <= MIRROR * size and abs(a.w - size) <= MIRROR * size]
        out += pair
        main += pair
    sizes = {side: float(np.median([a.h for a, s in main if s == side])) for side in ("left", "right")
             if any(s == side for _, s in main)}
    if len(sizes) == 2 and not 0.75 <= sizes["right"] / sizes["left"] <= 1.33:  # 两边的头像一样大；对不上的那边是别的东西
        out = [t for t in out if t[1] == max(sizes, key=lambda k: sum(s == k for _, s in main))]
    return sorted(out, key=lambda t: t[0].y)
