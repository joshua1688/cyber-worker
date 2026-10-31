"""「读取」步骤：把窗口里框出的一块读成一段一段：一条消息（人名 + 说的话、折成几行的一段话）一段，
一张图片一段（记成「[图片]」占位）。

先分栏：框里常常连着几块面板（左边会话列表、中间聊天、右边群公告），按同一高度从左到右读会把几栏的字交错在一起，
所以先找出上下贯通的分界线（面板边框、底色交界），每一栏各自从上往下读。不按空白竖条分：聊天里左右两边的气泡中间常常是空的，
那样会把「别人说的」和「我说的」拆成两栏。
再合块：同一栏里上下挨得近（间距不到 MERGE_GAP 个字高）、左边对齐的几行合成一段，用换行连起来；还要底色一样
（同一个气泡里），或者上面那行在底板上、下面那行在气泡里（人名在他的消息正上方）：聊天排得紧的时候，消息和下一个人的
名字也挨得很近，光看间距会把一屏消息合成一段，底色（气泡和底板）分得开。
监控拿这些段和上次读到的对齐，找出新的；一条消息被拆成几行的话，旧消息换一下行就会被当成新的。
图片只记位置不看内容：头像比图片小（MIN_IMAGE 以下），不算；带字的方块（聊天气泡）也不算。
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np

from cyber_worker.flow.vision.ocr import TextBox

MIN_IMAGE = 60  # 图片至少这么宽、这么高（点）：头像、表情小图标不算
IMAGE = "[图片]"
MERGE_GAP = 0.8  # 上下两行间距不到这么多个字高，又左边对齐：同一段（人名和他的话、折行）
NAME_GAP = 1.6  # 底板上的人名到他的气泡里的第一行：深色主题下隔得远一点（QQ 隔了 0.9 个字高）
BUBBLE_GAP = 2.5  # 同一个气泡里（中间一直是气泡色）：引用框和正文之间隔得再远也是一条消息
ALIGN = 1.5  # 左边差不到这么多个字高算对齐
SEPARATOR = 0.6  # 一条竖线在这么多行上都是明显的边（面板边框、底色交界）：算分栏线
CHROME = re.compile(r"^[\d,]+\+?\s*条新消息$|^有新消息$|^回到底部$")
MIN_COLUMN = 40  # 分出来的一栏至少这么宽（点），太窄的是滚动条、细边框，不算一栏


@dataclass(frozen=True)
class Block:
    kind: Literal["text", "image"]
    text: str  # 认出的字；图片是「[图片]」
    x: float  # 窗口内，点
    y: float
    w: float
    h: float


def find_images(crop: np.ndarray, text_px: list[tuple[float, float, float, float]], scale: float) -> list[tuple]:
    """区域里的图片（像素框）：边缘多、够大、里面基本没有字、不是整块区域本身。"""
    g = cv2.cvtColor(crop[:, :, :3], cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    edges = cv2.dilate(cv2.Canny(g, 40, 120), np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    side, area = MIN_IMAGE * scale, crop.shape[0] * crop.shape[1]
    out = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        if w < side or h < side or w * h > 0.8 * area or g[y:y + h, x:x + w].std() < 12:
            continue
        covered = sum(max(0, min(x + w, tx + tw) - max(x, tx)) * max(0, min(y + h, ty + th) - max(y, ty))
                      for tx, ty, tw, th in text_px)
        if covered < 0.15 * w * h:  # 字占得多的是气泡、卡片，不是图片
            out.append((x, y, w, h))
    return out


def separators(crop: np.ndarray, scale: float) -> list[int]:
    """分栏线的 x（像素）：这一列和左边一列在大半行上都差得明显（面板边框、两块底色的交界）。
    气泡、头像的边只占几行，不算。挨着的几列算一条。"""
    if crop.shape[1] < 3:
        return []
    g = (cv2.cvtColor(crop[:, :, :3], cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop).astype(np.int16)
    edge = (np.abs(np.diff(g, axis=1)) > 8).mean(axis=0)  # 每条竖线上有明显的边的行占多少
    xs = [int(x) + 1 for x in np.flatnonzero(edge >= SEPARATOR)]
    out: list[int] = []
    for x in xs:
        if out and x - out[-1] <= 3 * scale:
            continue
        out.append(x)
    edges, wide = [0, *out, crop.shape[1]], MIN_COLUMN * scale
    return [x for x, a, b in zip(out, edges, edges[2:], strict=False) if x - a >= wide and b - x >= wide]


LONE_ALIGN = 0.3  # 单个字和别的字左边（或右边）差不到这么多个字高：排在同一列里，是字
LONE_REACH = 3  # 上下这么多个字高以内找同一列的字


def lone_icon(b: TextBox, boxes: list[TextBox], line: float) -> bool:
    """只有一个字、周围又没有字：多半是图标被认成了字（放大镜认成「Q」、菜单认成「三」、加号「+」）。
    认字的把握分不开（「Q」有 0.99），看位置：同一行紧挨着别的字（「G 编辑个性签名」的「G」），
    或者和上下的字左边 / 右边对齐（成员列表里叫「a」的人、右边气泡里的「好」）的才算字。
    只认两个字以上的邻居：侧边栏一列图标（「白」「#」）互相对齐，不能互相作证。"""
    if len(b.text.strip()) != 1:
        return False
    for c in boxes:
        if c is b or len(c.text.strip()) < 2:
            continue
        dx = max(0.0, max(b.x, c.x) - min(b.x + b.w, c.x + c.w))
        dy = max(0.0, max(b.y, c.y) - min(b.y + b.h, c.y + c.h))
        if abs((c.y + c.h / 2) - (b.y + b.h / 2)) <= line / 2 and dx <= line:
            return False
        aligned = min(abs(c.x - b.x), abs((c.x + c.w) - (b.x + b.w))) <= LONE_ALIGN * line
        if aligned and dy <= LONE_REACH * line:
            return False
    return True


def read_region(shot: np.ndarray, scale: float, region: tuple[float, float, float, float],
                read: Callable[[np.ndarray], list[TextBox]], skip: Callable[[str], bool] | None = None) -> list[Block]:
    """region：窗口内的区域（点）。read：认字（Ocr.read）。skip：不要的字（会变的时间，合段之前去掉：
    「3 分钟前」变了不能把整段变成新的）。返回分栏、合段以后的段：一栏读完再读下一栏，栏里从上到下。"""
    rx, ry, rw, rh = region
    x0, y0 = max(0, int(rx * scale)), max(0, int(ry * scale))
    crop = shot[y0:int((ry + rh) * scale), x0:int((rx + rw) * scale)]
    if crop.size == 0:
        return []
    boxes = read(crop)
    # 只有一个字、又比一般的字行高出一大截的：多半是头像、图标被认成了字（圆角头像常认成「0」）
    line = float(np.median([b.h for b in boxes])) if boxes else 0
    boxes = [b for b in boxes if not (len(b.text.strip()) <= 1 and b.h > 1.5 * line)]
    boxes = [b for b in boxes if not lone_icon(b, boxes, line)]
    images = find_images(crop, [(b.x, b.y, b.w, b.h) for b in boxes], scale)  # 时间也不算图片里的字之前先找
    boxes = [b for b in boxes if not CHROME.match(b.text.strip())]  # 「153条新消息」这种浮着的按钮不是消息
    if skip is not None:
        boxes = [b for b in boxes if not skip(b.text)]
    blocks = [Block("text", b.text, round((x0 + b.x) / scale, 1), round((y0 + b.y) / scale, 1),
                    round(b.w / scale, 1), round(b.h / scale, 1)) for b in boxes]
    for x, y, w, h in images:
        blocks.append(Block("image", IMAGE, round((x0 + x) / scale, 1), round((y0 + y) / scale, 1),
                            round(w / scale, 1), round(h / scale, 1)))
    cuts = [(x0 + x) / scale for x in separators(crop, scale)]
    columns: list[list[Block]] = [[] for _ in range(len(cuts) + 1)]
    for b in blocks:
        columns[sum(b.x + b.w / 2 >= c for c in cuts)].append(b)

    def ground(b: Block) -> np.ndarray:  # 字背后的底色：字框里的中位色（笔画只占一小部分）；气泡里是气泡色，名字是底板色
        px, py = int(b.x * scale) - x0, int(b.y * scale) - y0
        area = crop[max(0, py):py + max(1, int(b.h * scale)), max(0, px):px + max(1, int(b.w * scale))]
        return np.median(area.reshape(-1, area.shape[-1]), axis=0) if area.size else np.zeros(3)

    def filled(upper: Block, lower: Block) -> bool:  # 两行之间（对着下面那行的左半边）每一行都是下面那行的底色
        top, bottom = int((upper.y + upper.h) * scale) - y0, int(lower.y * scale) - y0
        left = int(max(upper.x, lower.x) * scale) - x0
        right = int(min(upper.x + upper.w, lower.x + lower.w / 2) * scale) - x0
        if bottom <= top or right - left < 4:
            return bottom <= top
        rows = np.median(crop[max(0, top):bottom, max(0, left):right].astype(np.int16), axis=1)
        return bool(np.all(np.abs(rows - ground(lower)).max(axis=1) <= SAME_GROUND))

    # 每一栏自己的底板颜色（这一栏里最多的那种）：会话列表的底色和聊天区不一样，拿整块的算会把列表当成一个大气泡
    edges = [0, *(int(c * scale) - x0 for c in cuts), crop.shape[1]]
    panels = [np.median(crop[:, a:b].reshape(-1, crop.shape[-1]), axis=0) for a, b in itertools.pairwise(edges)]
    return [p for col, panel in zip(columns, panels, strict=True) for p in paragraphs(reading_order(col), ground, panel, filled)]


SAME_GROUND = 5  # 两行字的底色差不到这么多：同一块底（同一个气泡）。浅色的气泡和底板只差十来个色阶


def paragraphs(blocks: list[Block], ground: Callable[[Block], np.ndarray] | None = None,
               panel: np.ndarray | None = None, filled: Callable[[Block, Block], bool] | None = None) -> list[Block]:
    """一栏里按读的顺序合段：上下挨得近、左边对齐、底色一样（或者上面是底板上的人名、下面是气泡里他的消息）的字合成一段
    （换行连起来），图片自己一段。接到最近的、正好在它上面的那一段后面；都接不上就另起一段。
    ground：一行字的底色，panel：这一栏底板的颜色（不给就不看底色）；
    filled(上, 下)：两行之间是不是一直是下面那行的底色（同一个气泡）。"""
    def same(a: np.ndarray, b: np.ndarray) -> bool:
        return float(np.abs(a - b).max()) <= SAME_GROUND

    def reach(upper: Block, lower: Block) -> float:
        """这两行最多隔多远（几个字高）还算一段：一般 MERGE_GAP；底板上的人名、正下方是他的气泡：NAME_GAP；
        中间一直是同一个气泡的颜色（引用框和正文、长消息分了几块）：BUBBLE_GAP。"""
        if ground is None:
            return MERGE_GAP
        up, low = ground(upper), ground(lower)
        if panel is not None and same(up, panel) and not same(low, panel):
            return NAME_GAP
        if same(up, low) and (panel is None or not same(low, panel)) and filled is not None and filled(upper, lower):
            return BUBBLE_GAP
        return MERGE_GAP if same(up, low) else -1.0

    texts = [b.h for b in blocks if b.kind == "text"]
    lh = float(np.median(texts)) if texts else 20.0
    out: list[list[Block]] = []
    for b in blocks:
        host = None
        if b.kind == "text":
            for para in reversed(out):
                last = para[-1]
                gap = b.y - (last.y + last.h)
                if last.kind == "text" and -lh / 2 <= gap <= reach(last, b) * lh and (
                        abs(b.x - para[0].x) <= ALIGN * lh or min(b.x + b.w, last.x + last.w) - max(b.x, last.x) > 0):
                    host = para
                    break
                if gap > BUBBLE_GAP * lh:  # 更上面的只会更远
                    break
        if host is None:
            out.append([b])
        else:
            host.append(b)
    merged = []
    for para in out:
        first = para[0]
        if len(para) == 1:
            merged.append(first)
            continue
        x, y = min(p.x for p in para), first.y
        right, bottom = max(p.x + p.w for p in para), max(p.y + p.h for p in para)
        merged.append(Block("text", "\n".join(p.text for p in para), x, y, round(right - x, 1), round(bottom - y, 1)))
    return merged


def suggest_region(shot: np.ndarray, scale: float, read: Callable[[np.ndarray], list[TextBox]],
                   top: float = 0.0) -> tuple[float, float, float, float] | None:
    """默认框哪一块：最宽、又有字的那一栏（聊天区一般最宽：会话列表的名字加预览，字数反而比聊天还多），
    上下贴着这一栏里的字。top：标题栏这么高（点）以上不要。读不到字返回 None。"""
    w = shot.shape[1]
    y0 = int(top * scale)
    crop = shot[y0:, :]
    boxes = read(crop)
    if not boxes:
        return None
    edges = [0, *separators(crop, scale), w]
    cols = [(b - a, a, b, [t for t in boxes if a <= t.x + t.w / 2 < b]) for a, b in itertools.pairwise(edges)]
    _, a, b, inside = max((c for c in cols if c[3]), key=lambda c: c[0])
    pad = 6 * scale
    ty = max(0.0, min(t.y for t in inside) - pad)
    by = min(float(crop.shape[0]), max(t.y + t.h for t in inside) + pad)
    return (round(a / scale, 1), round((y0 + ty) / scale, 1), round((b - a) / scale, 1), round((by - ty) / scale, 1))


def reading_order(blocks: list[Block]) -> list[Block]:
    """从上到下、同一行从左到右。先分行（中线差不到半个字高算同一行），再在行里按 x 排：
    聊天里左右两边的气泡、居中的时间差不多一样高，直接按 y 排会因为一两个像素前后颠倒，下次就对不齐了。"""
    if not blocks:
        return []
    texts = [b.h for b in blocks if b.kind == "text"]
    half = (float(np.median(texts)) if texts else 20.0) / 2
    rows: list[list[Block]] = []
    for b in sorted(blocks, key=lambda b: b.y + b.h / 2):
        mid = b.y + b.h / 2
        if rows and mid - (rows[-1][0].y + rows[-1][0].h / 2) <= half:
            rows[-1].append(b)
        else:
            rows.append([b])
    return [b for row in rows for b in sorted(row, key=lambda b: b.x)]
