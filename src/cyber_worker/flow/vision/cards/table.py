"""认牌桌（table state）：一张截图 → 我的手牌（点哪里、选起来没有）、各家刚出的牌、底牌、余牌数、按钮。

座位只分「左边 / 右边 / 中间」：比大小类的牌桌几乎都是我在下、两家在左右（三人局）。
提示文字压在牌上时一排会少几张：whole=False，调用方等提示消失再认。
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field

import numpy as np

from . import glyphs

RANK_TEXT = {"A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"}
HAND_MIN = 5  # 最下面一排够这么多张才算手牌
UP_SHARE = 0.4  # 比这一排中位高出这么多个字高 = 被选起来了
PILE_GAP = 4  # 同一排里隔开这么多个字高 = 两堆
BOTTOM_TOP = 0.15  # 窗口最上面这一截里、居中的那堆是底牌
BUTTON_WORDS = ("出牌", "不出", "不要", "要不起", "提示", "重选", "叫地主", "不叫", "抢地主", "不抢",
                "加倍", "不加倍", "明牌", "开始", "继续", "再来一局", "准备")
PLAY_WORDS = ("出牌", "不出", "不要", "要不起", "提示")


@dataclass
class SeenCard:
    rank: str  # 「Q」「10」「大王」
    suit: str  # 「♠」…；王是空的
    box: tuple[int, int, int, int]  # 点数那个字的框（像素）
    click: tuple[int, int] = (0, 0)  # 点这张牌点哪里（像素）：露出来那一条的中间
    up: bool = False  # 被选起来了

    def __str__(self) -> str:
        return f"{self.suit}{self.rank}"


@dataclass
class Pile:
    seat: str  # 左边 / 右边 / 中间 / 底牌
    cards: list[SeenCard]


@dataclass
class TableView:
    hand: list[SeenCard] = field(default_factory=list)
    piles: list[Pile] = field(default_factory=list)
    texts: list = field(default_factory=list)  # 整窗 OCR（TextBox）
    counts: dict[str, int] = field(default_factory=dict)  # 左边 / 右边还剩几张（画面上写了才有）
    buttons: dict[str, tuple[int, int]] = field(default_factory=dict)  # 按钮字 → 中心（像素）
    whole: bool = True  # 手牌这一排没被东西挡住

    @property
    def my_turn(self) -> bool:
        return any(w in self.buttons for w in PLAY_WORDS)

    def pile(self, seat: str) -> list[SeenCard]:
        return next((p.cards for p in self.piles if p.seat == seat), [])


def read_rank(img: np.ndarray, r: glyphs.Part, ocr) -> str:
    import cv2
    x0, y0, x1, y1 = r[:4]
    pad = max(4, (y1 - y0) // 4)
    crop = img[max(0, y0 - pad):y1 + pad, max(0, x0 - pad):x1 + pad]
    crop = cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    text = (ocr.read_line(crop) or "").strip().upper()
    return text.replace("O", "Q").replace("I0", "10").replace("1O", "10")


def find_cards(img: np.ndarray, ocr, suits: glyphs.SuitBook | None = None) -> list[SeenCard]:
    suits = suits or glyphs.SuitBook()
    parts = glyphs.ink_parts(img)
    kings, used = glyphs.jokers(parts)
    parts = [p for p in parts if id(p) not in used]
    out = []
    for r, s in glyphs.corners(parts):
        rank = read_rank(img, r, ocr)
        if rank in RANK_TEXT:
            out.append(SeenCard(rank, suits.suit(img, s), (int(r[0]), int(r[1]), int(r[2]), int(r[3]))))
    for name, p in kings:
        out.append(SeenCard(name, "", (int(p[0]), int(p[1]), int(p[2]), int(p[3]))))
    return out


def rows(cards: list[SeenCard]) -> list[list[SeenCard]]:
    """按高低分排，同一排里隔得远的再分成两堆。"""
    out: list[list[SeenCard]] = []
    for c in sorted(cards, key=lambda c: c.box[1]):
        h = c.box[3] - c.box[1]
        if out and abs(c.box[1] - out[-1][0].box[1]) < max(25, 1.2 * h):
            out[-1].append(c)
        else:
            out.append([c])
    piles = []
    for r in out:
        r.sort(key=lambda c: c.box[0])
        h = r[0].box[3] - r[0].box[1]
        cur = [r[0]]
        for a, b in itertools.pairwise(r):
            if b.box[0] - a.box[2] > PILE_GAP * h:
                piles.append(cur)
                cur = []
            cur.append(b)
        piles.append(cur)
    return piles


def _mark_hand(hand: list[SeenCard]) -> None:
    ys = sorted(c.box[1] for c in hand)
    mid = ys[len(ys) // 2]
    h = hand[0].box[3] - hand[0].box[1]
    for i, c in enumerate(hand):
        x0, _y0, x1, y1 = c.box
        right = hand[i + 1].box[0] if i + 1 < len(hand) else x1 + 2 * (x1 - x0)
        c.click = (int((x0 + right) / 2), int(y1 + 1.5 * h))
        c.up = mid - c.box[1] > UP_SHARE * h


def _seat(cx: float, cy: float, w: int, h: int) -> str:
    if cy < h * BOTTOM_TOP and w * 0.35 < cx < w * 0.65:
        return "底牌"
    return "左边" if cx < w * 0.4 else "右边" if cx > w * 0.6 else "中间"


def _numbers(texts, w: int, hand_top: float) -> dict[str, int]:
    """左右两边、手牌上方写着的小整数（1–20）：多半是那家还剩几张。"""
    got: dict[str, int] = {}
    for t in texts:
        s = t.text.strip()
        if not re.fullmatch(r"\d{1,2}", s) or not 0 < int(s) <= 20:
            continue
        cx, cy = t.center
        if cy >= hand_top:
            continue
        side = "左边" if cx < w * 0.35 else "右边" if cx > w * 0.65 else ""
        if side and side not in got:
            got[side] = int(s)
    return got


def _buttons(texts) -> dict[str, tuple[int, int]]:
    got = {}
    for t in texts:
        s = re.sub(r"\s", "", t.text)
        if s in BUTTON_WORDS and s not in got:
            cx, cy = t.center
            got[s] = (int(cx), int(cy))
    return got


def read_table(img: np.ndarray, ocr, suits: glyphs.SuitBook | None = None, expect: int | None = None) -> TableView:
    """认整张牌桌。expect = 我手里应该有几张（上一回认的减去刚出的）：少了就是被挡住了。"""
    h, w = img.shape[:2]
    cards = find_cards(img, ocr, suits)
    rs = rows(cards)
    view = TableView()
    hand: list[SeenCard] = []
    if rs:
        low = max(rs, key=lambda r: (len(r) >= HAND_MIN, r[0].box[1]))
        if len(low) >= HAND_MIN or (low[0].box[1] > h * 0.6 and len(low) >= 1):
            hand = low
            _mark_hand(hand)
    split = False
    if hand:  # 提示条压在手牌中间：同一高度被劈成两堆，都是手牌，但中间被挡了
        hy, hh = hand[0].box[1], hand[0].box[3] - hand[0].box[1]
        for r in rs:
            if r is not hand and abs(r[0].box[1] - hy) < hh and r[0].box[1] > h * 0.5:
                hand += r
                split = True
        if split:
            hand.sort(key=lambda c: c.box[0])
            _mark_hand(hand)
    view.hand = hand
    for r in rs:
        if r is hand or (hand and r[0] in hand):
            continue
        cx = sum((c.box[0] + c.box[2]) / 2 for c in r) / len(r)
        cy = sum((c.box[1] + c.box[3]) / 2 for c in r) / len(r)
        view.piles.append(Pile(_seat(cx, cy, w, h), r))
    view.texts = ocr.read(img)
    view.buttons = _buttons(view.texts)
    hand_top = min((c.box[1] for c in hand), default=h)
    view.counts = _numbers(view.texts, w, hand_top)
    view.whole = not split and (expect is None or len(hand) >= expect)
    return view
