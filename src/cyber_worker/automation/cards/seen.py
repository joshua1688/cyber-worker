"""牌桌上看到的东西（两种来源同一个格式）：

TextTable   程序把牌写成控件文字（「♠8」「♥Q（选中）」、「右家出了：Q Q」、「右家还剩 7 张」）：读控件。
VisionTable 牌画在画面上：截图认牌（automation/vision/cards）。

座位按出牌顺序：0 = 我，1 = 下家（右边），2 = 上家（左边）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from cyber_worker.engine.cards.deck import parse, rank_of

SEAT_WORDS = {"右家": 1, "下家": 1, "右边": 1, "左家": 2, "上家": 2, "左边": 2, "你": 0, "我": 0}
BUTTONS = ("出牌", "不出", "不要", "要不起", "提示", "重选", "清空选择", "叫地主", "不叫", "抢地主", "不抢",
           "加倍", "不加倍", "取消托管", "继续", "再来一局", "再玩一局", "开始", "开始游戏", "准备")
CLOSE_WORDS = ("关闭", "取消", "以后再说", "不了", "残忍拒绝", "放弃", "暂不", "我知道了", "知道了")
MONEY_WORDS = ("充值", "购买", "支付", "付款", "开通", "首充", "礼包", "¥", "￥")
WIN_WORDS = ("你赢了", "胜利", "获胜", "赢了")
LOSE_WORDS = ("电脑赢了", "失败", "输了")
PICKED = "选中"


@dataclass
class HandCard:
    rank: int
    suit: str
    up: bool
    target: Any  # 点它：控件编号，或窗口里的 (x, y)（点）


@dataclass
class Seen:
    hand: list[HandCard] = field(default_factory=list)
    plays: list[tuple[int, tuple[int, ...] | None]] = field(default_factory=list)  # 最近几手，新的在前；None = 不要
    counts: dict[int, int] = field(default_factory=dict)  # 每家还剩几张（看得到的）
    buttons: dict[str, Any] = field(default_factory=dict)  # 按钮字 → 点它的目标
    bottom: tuple[int, ...] = ()  # 底牌
    landlord: int | None = None
    text: str = ""  # 画面上所有的字（判断输赢、弹窗）
    numbers: list[tuple[Any, int]] = field(default_factory=list)  # 画面上的数字和它在哪：认倒计时用
    whole: bool = True  # 手牌没被挡

    @property
    def my_turn(self) -> bool:
        return any(w in self.buttons for w in ("出牌", "不出", "不要", "要不起", "提示"))

    @property
    def over(self) -> str:
        if any(w in self.text for w in LOSE_WORDS):  # 先看输：「电脑赢了」里也有「赢了」
            return "lose"
        if any(w in self.text for w in WIN_WORDS):
            return "win"
        return ""

    @property
    def money(self) -> bool:
        return any(w in self.text for w in MONEY_WORDS)


def _ranks(text: str) -> tuple[int, ...]:
    """「Q Q」「♠7 ♥6 ♦5」「大王 小王」→ 点数。"""
    out = []
    for word in re.findall(r"大王|小王|[♠♥♣♦]?(?:10|[2-9AJQK])", text.upper()):
        c = parse(word)
        if c is not None:
            out.append(c.rank)
    return tuple(sorted(out))


_LABEL = r"^(?:[^：:，,。]{0,4}[：:])?\s*"  # 前面可以有个短标签（「刚才：」）
_CARDS = r"((?:\s*(?:大王|小王|[♠♥♣♦]?(?:10|[2-9AJQK])))+)"
PLAY_LINE = re.compile(_LABEL + r"(右家|下家|左家|上家|你|我)\s*(?:出了|出)\s*[:：]?\s*" + _CARDS + r"\s*$")
PASS_LINE = re.compile(_LABEL + r"(右家|下家|左家|上家|你|我)\s*[:：]?\s*(?:不要|不出|要不起|过)\s*$")
NUMBER = re.compile(r"(?:倒计时)?\s*(\d{1,3})\s*(?:秒|s)?")
NUMBER_CELL = 30  # 截图上的数字按这么大的格子算同一个位置（点）
COUNT_LINE = re.compile(r"(右家|下家|左家|上家)\s*(?:还剩|剩)\s*(\d+)\s*张")


class TextTable:
    """读控件文字的牌桌。plays 来自出牌记录（新的在前，翻过去就看不到了）。"""

    log = True

    def __init__(self, driver):
        self.driver = driver

    def read(self) -> Seen:
        seen = Seen()
        texts = []
        for ref, text in self.driver.elements():
            t = text.strip()
            texts.append(t)
            word = re.sub(r"[（(]?选中[)）]?", "", t).strip()
            card = parse(word) if len(word) <= 3 else None
            if card is not None:
                seen.hand.append(HandCard(card.rank, card.suit, PICKED in t, ref))
                continue
            if m := NUMBER.fullmatch(word):
                seen.numbers.append((ref, int(m.group(1))))
            if word in BUTTONS or word in CLOSE_WORDS:
                seen.buttons.setdefault(word, ref)
                continue
            for line in re.split(r"[\n。]", t):
                line = line.strip()
                if m := PASS_LINE.match(line):
                    seen.plays.append((SEAT_WORDS[m.group(1)], None))
                elif m := PLAY_LINE.match(line):
                    seen.plays.append((SEAT_WORDS[m.group(1)], _ranks(m.group(2))))
                for m in COUNT_LINE.finditer(line):
                    seen.counts[SEAT_WORDS[m.group(1)]] = int(m.group(2))
            if "你是地主" in t or "我是地主" in t:
                seen.landlord = 0
        seen.text = "\n".join(texts)
        if seen.landlord is None and (m := re.search(r"(右家|下家|左家|上家)是地主", seen.text)):
            seen.landlord = SEAT_WORDS[m.group(1)]
        return seen

    def press(self, target) -> None:
        self.driver.click(target)


class VisionTable:
    """截图认牌的牌桌。认出来的位置换成窗口里的点（截图是像素），点的时候再加上窗口的位置。plays 是桌上各家眼下摆着的牌。"""

    log = False

    def __init__(self, driver, ocr, suits=None):
        from cyber_worker.automation.vision.cards import SuitBook
        self.driver, self.ocr = driver, ocr
        self.suits = suits or SuitBook()
        self.expect: int | None = None
        self.origin = (0.0, 0.0)  # 上次看时窗口左上角在屏幕上的位置（点）

    def read(self) -> Seen:
        from cyber_worker.automation.vision.cards import read_table
        geo = self.driver.geometry()
        self.origin = (float(geo.x), float(geo.y))
        img = self.driver.capture()
        k = geo.scale or 1.0
        v = read_table(img, self.ocr, self.suits, self.expect)
        w = img.shape[1]
        seen = Seen(whole=v.whole)
        for c in v.hand:
            r = rank_of(c.rank)
            if r is not None:
                seen.hand.append(HandCard(r, c.suit, c.up, (c.click[0] / k, c.click[1] / k)))
        for p in v.piles:
            ranks = tuple(sorted(r for c in p.cards if (r := rank_of(c.rank)) is not None))
            if p.seat == "底牌":
                seen.bottom = ranks
            elif p.seat in SEAT_WORDS:
                seen.plays.append((SEAT_WORDS[p.seat], ranks))
        seen.plays.sort(key=lambda sp: sp[0] != 2)  # 上家（左边）出的更新：轮到我时它是最后出的
        for side, n in v.counts.items():
            seen.counts[SEAT_WORDS[side]] = n
        seen.buttons = {b: (x / k, y / k) for b, (x, y) in v.buttons.items()}
        for t in v.texts:  # 关弹窗的按钮也要能点
            s = re.sub(r"\s", "", t.text)
            if s in CLOSE_WORDS and s not in seen.buttons:
                seen.buttons[s] = (t.center[0] / k, t.center[1] / k)
            if "地主" in s and len(s) <= 3 and s not in ("叫地主", "抢地主"):
                cx = t.center[0]
                seen.landlord = 2 if cx < w * 0.35 else 1 if cx > w * 0.65 else 0
        seen.text = "\n".join(t.text for t in v.texts)
        for t in v.texts:
            if m := NUMBER.fullmatch(re.sub(r"\s", "", t.text)):
                cx, cy = t.center
                seen.numbers.append(((round(cx / k / NUMBER_CELL), round(cy / k / NUMBER_CELL)), int(m.group(1))))
        return seen

    def press(self, target) -> None:
        """target 是窗口里的点；click_at 要屏幕上的点：加上窗口的位置。"""
        x, y = target
        self.driver.click_at(self.origin[0] + x, self.origin[1] + y)
