"""自己打一局牌（card-playing loop）：认牌桌 → 规则 + 搜索挑一手 → 点牌、确认真的选上了 → 点出牌。

不认得规则的游戏用游戏自己的「提示」再「出牌」。叫地主按手牌强弱；加倍一律不加；
充值、购买的弹窗只点关闭类按钮，关不掉就停下告诉用户；绝不碰钱。
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from cyber_worker.engine.cards import search
from cyber_worker.engine.cards.deck import Hand, minus, words
from cyber_worker.engine.cards.rules.base import KIND_WORDS, Combo, RuleSet, classify
from cyber_worker.engine.turnbased.clock import Countdown, think_budget

from .seen import CLOSE_WORDS, HandCard, Seen

THINK = 1.5  # 每手最多想几秒（出牌倒计时一般 15 秒以上）
POLL = 0.3  # 没轮到我时多久看一眼
SETTLE = 0.5  # 点完等画面跟上
PICK_TRIES = 2  # 选牌对不上时重选几次
PICK_WAIT = 1.5  # 点一张牌后最多等这么久，等它翘起来 / 放下（控件重画慢，没等到就再点会把它点回去）
PICK_POLL = 0.15
MISTAKES_MAX = 6  # 一局里被游戏拒了这么多次：认的和游戏对不上，停下
ACT_GUESS = 2.0  # 还没量过时，猜选牌 + 点出牌要几秒
IDLE_LIMIT = 90  # 这么多秒什么都没变：卡住了，停下
START_WORDS = ("继续", "再来一局", "再玩一局", "开始", "开始游戏", "准备")
CALL_STRONG = 6  # 手牌强弱到这个分就叫地主


@dataclass
class RoundLog:
    result: str = ""  # win / lose / ""（没分出来）
    plays: int = 0
    mistakes: int = 0


@dataclass
class Memory:
    """这一局记下的：出过的牌、各家出了几张、桌上上一回看到的。"""

    played: list[int] = field(default_factory=list)
    out_by: dict[int, int] = field(default_factory=dict)
    piles: dict[int, tuple[int, ...] | None] = field(default_factory=dict)
    log: list = field(default_factory=list)
    bottom: Hand = ()

    def note(self, seat: int, cards: tuple[int, ...]) -> None:
        self.played += cards
        self.out_by[seat] = self.out_by.get(seat, 0) + len(cards)


def new_entries(prev: list, cur: list) -> list:
    """出牌记录（新的在前）这次多出来的几条：cur 去掉开头几条后，剩下的和 prev 的开头对得上。"""
    for k in range(len(cur) + 1):
        tail = cur[k:]
        if tail == prev[:len(tail)] and (tail or not prev or k == len(cur)):
            return cur[:k]
    return cur


def _hand_state(seen: Seen) -> tuple:
    return tuple((c.rank, c.suit, c.up) for c in seen.hand)


def strength(hand: Hand) -> int:
    """叫地主看的手牌强弱：王、2、炸弹。"""
    s = 3 * hand.count(17) + 2 * hand.count(16) + 2 * hand.count(15) + hand.count(14)
    s += sum(4 for r in set(hand) if hand.count(r) == 4)
    return s


STALE_END = "画面停在上一局的结算，没找到开新一局的按钮（这款游戏可能只能打一局，要重新打开）"


class CardPlayer:
    def __init__(self, table, rules: RuleSet | None, say: Callable[[str], None], stopped: Callable[[], bool],
                 sleep: Callable[[float], None] = time.sleep, think: float = THINK, rng: random.Random | None = None,
                 now: Callable[[], float] = time.monotonic, on_refused: Callable[[str], None] | None = None):
        self.table, self.rules, self.say, self.stopped = table, rules, say, stopped
        self.sleep, self.think, self.now = sleep, think, now
        self.on_refused = on_refused  # 游戏不认某种牌型时告诉外面（记进规则本）
        self.clock = Countdown()  # 画面上的倒计时：决定这一手能想多久
        self.act_cost = ACT_GUESS  # 选牌 + 点出牌实际要几秒（边打边量）
        self.rng = rng or random.Random()
        self.mem = Memory()
        self.log = RoundLog()

    # ---------- 看 ----------

    def look(self) -> Seen:
        seen = self.table.read()
        tries = 0
        while not seen.whole and tries < 6:  # 提示压在手牌上：等它消失
            self.sleep(POLL)
            seen = self.table.read()
            tries += 1
        self._remember(seen)
        self.clock.see(seen.numbers, self.now())
        return seen

    def _remember(self, seen: Seen) -> None:
        if seen.bottom and not self.mem.bottom:
            self.mem.bottom = seen.bottom
        if getattr(self.table, "log", False):
            for seat, cards in reversed(new_entries(self.mem.log, seen.plays)):
                if cards and seat != 0:  # 我出的在出牌时就记了
                    self.mem.note(seat, cards)
            self.mem.log = list(seen.plays)
            return
        now = dict(seen.plays)
        for seat, cards in now.items():
            if seat != 0 and cards and self.mem.piles.get(seat) != cards:
                self.mem.note(seat, cards)
        self.mem.piles = {s: now.get(s) for s in (1, 2)}

    def last_play(self, seen: Seen) -> tuple[Combo | None, int | None]:
        """要压的那手：从最新的往回找，跳过「不要」，找到我自己出的就是我先出。"""
        rules = self.rules
        for seat, cards in seen.plays:
            if cards is None:
                continue
            if seat == 0 or rules is None:
                return None, None
            got = classify(cards, rules) or classify(cards, rules, ending=True)
            return got, seat
        return None, None

    def view(self, seen: Seen) -> search.View:
        rules = self.rules
        assert rules is not None
        hand = tuple(sorted(c.rank for c in seen.hand))
        first = seen.landlord if seen.landlord is not None else 0
        counts = []
        for seat in range(rules.players):
            if seat == 0:
                counts.append(len(hand))
            elif seat in seen.counts:
                counts.append(seen.counts[seat])
            else:
                start = rules.hand_size + (3 if rules.team_of_first and seat == first else 0)
                counts.append(max(0, start - self.mem.out_by.get(seat, 0)))
        last, by = self.last_play(seen)
        known = {}
        if self.mem.bottom and rules.team_of_first and first != 0:
            known[first] = minus(self.mem.bottom, tuple(self.mem.played))
        return search.View(rules, 0, hand, counts, last, by, tuple(self.mem.played), known, first)

    # ---------- 做 ----------

    def press(self, seen: Seen, *words_: str) -> bool:
        for w in words_:
            if w in seen.buttons:
                if not self._tap(seen.buttons[w]):
                    return False
                self.sleep(SETTLE)
                return True
        return False

    def _tap(self, target) -> bool:
        """点一下；没点上（控件刚被重画掉了、按不下去）不算出错，下一眼重新找。"""
        try:
            self.table.press(target)
            return True
        except Exception:  # noqa: BLE001 —— 画面上的东西随时会变，重看一眼就是
            return False

    def pick(self, seen: Seen, cards: tuple[int, ...]) -> Seen | None:
        """把要出的牌选起来（别的放下），确认对上了。一次只点一张、点完重看一眼：
        很多牌桌点一张就把整排牌重画，拿旧画面接着点会点空。几次都对不上返回 None。"""
        tries = 2 * (len(cards) + len(seen.hand)) + PICK_TRIES
        misses = 0
        for _ in range(tries):
            want: list[HandCard] = []
            pool = list(seen.hand)
            for r in cards:
                hit = next((c for c in pool if c.rank == r and c.up), None) or next((c for c in pool if c.rank == r), None)
                if hit is None:
                    return None
                want.append(hit)
                pool.remove(hit)
            wrong = [c for c in seen.hand if c.up and c not in want]
            todo = [c for c in want if not c.up]
            if not wrong and not todo:
                return seen
            if wrong and len(wrong) > 1 and self.press(seen, "重选", "清空选择"):
                seen = self.look()
                continue
            if not self._tap((wrong or todo)[0].target):
                misses += 1
                if misses > PICK_TRIES:
                    return None
            seen = self._settled(seen)
        return None

    def _settled(self, before: Seen) -> Seen:
        """点完一张牌，等手牌真的变了（翘起 / 放下 / 少了）再往下：画面还没跟上就接着点，会把刚选的点回去。"""
        was = _hand_state(before)
        waited = 0.0
        while True:
            self.sleep(PICK_POLL)
            waited += PICK_POLL
            seen = self.look()
            if _hand_state(seen) != was or waited >= PICK_WAIT:
                return seen

    def play_hand(self, seen: Seen) -> None:
        if self.rules is None:
            self._hinted(seen)
            return
        v = self.view(seen)
        left = self.clock.remaining(self.now())
        choice = search.decide(v, think_budget(left, self.act_cost, self.think), self.rng)
        if choice.combo is None:
            self.say("这手不要")
            if not self.press(seen, "不出", "不要", "要不起"):
                self._hinted(seen)
            return
        self.say(f"出{choice.combo}（{choice.why}）")
        before = len(seen.hand)
        acting = self.now()
        picked = self.pick(seen, choice.combo.cards)
        if picked is None or not self.press(picked, "出牌"):
            self._missed(seen, v.last is None)
            return
        after = self.look()
        self.act_cost = 0.7 * self.act_cost + 0.3 * (self.now() - acting)  # 动手实际用的时间：下一手留够
        if len(after.hand) <= before - len(choice.combo.cards) or not after.hand:
            self.mem.note(0, choice.combo.cards)
            self.log.plays += 1
            return
        self._refused(choice.combo)
        self.press(after, "重选", "清空选择")
        self._missed(self.look(), v.last is None)

    def _refused(self, combo: Combo) -> None:
        """游戏没认这手：多半是这款游戏没有这种牌型（规则写多了）。这局起不再出这种，规则照游戏的真实反应改。"""
        assert self.rules is not None
        self.log.mistakes += 1
        if self.log.mistakes > MISTAKES_MAX:
            raise RuntimeError("出牌连着被游戏拒了好几次，我认的牌或规则和游戏对不上，先停下")
        if combo.kind in self.rules.kinds and combo.kind not in ("single", "pair"):
            self.rules = replace(self.rules, kinds=tuple(k for k in self.rules.kinds if k != combo.kind))
            self.say(f"游戏不认{KIND_WORDS.get(combo.kind, combo.kind)}，以后不出这种")
            if self.on_refused is not None:
                self.on_refused(combo.kind)
        else:
            self.say("这手游戏没认，换一手")

    def _missed(self, seen: Seen, leading: bool) -> None:
        """自己挑的这手没出成：有提示用提示；先出时不能不要，下一轮重新挑。"""
        if "提示" in seen.buttons or not leading:
            self._hinted(seen)

    def _hinted(self, seen: Seen) -> None:
        before = len(seen.hand)
        if self.press(seen, "提示"):
            seen = self.look()
            if any(c.up for c in seen.hand) and self.press(seen, "出牌"):
                after = self.look()
                if len(after.hand) < before:
                    self.log.plays += 1
                    return
        if self.rules is None or self.last_play(seen)[0] is not None:  # 先出时不能不要
            self.press(self.look(), "不出", "不要", "要不起")

    def bid(self, seen: Seen) -> bool:
        hand = tuple(sorted(c.rank for c in seen.hand))
        strong = strength(hand) >= CALL_STRONG
        if "叫地主" in seen.buttons or "抢地主" in seen.buttons:
            self.say("牌不错，叫地主" if strong else "牌一般，不叫")
            return self.press(seen, *(("叫地主", "抢地主") if strong else ("不叫", "不抢")))
        if "不加倍" in seen.buttons:
            return self.press(seen, "不加倍")
        return False

    # ---------- 打 ----------

    def play(self, rounds: int = 1) -> list[RoundLog]:
        """打 rounds 局。只算这次真打了的局：开始时画面停在上一局的结算，先开新一局（开不了就照实说）。"""
        done: list[RoundLog] = []
        quiet_since = time.monotonic()
        last_text = ""
        in_round = False  # 这一局里见过自己的手牌：结算才算这次打的；一上来就是结算画面是上一局留下的
        while not self.stopped() and len(done) < rounds:
            seen = self.look()
            if seen.text != last_text:
                quiet_since, last_text = time.monotonic(), seen.text
            elif time.monotonic() - quiet_since > IDLE_LIMIT:
                raise RuntimeError("牌桌一直没动静，可能卡住了")
            if seen.money:
                if not self.press(seen, *CLOSE_WORDS):
                    raise RuntimeError("弹出了要花钱的框，我没找到关掉它的按钮，先停下")
                continue
            if self.press(seen, "取消托管"):
                continue
            if (over := seen.over) and not in_round:  # 停在上一局的结算：不算一局，开新一局
                if not self.press(seen, *START_WORDS):
                    raise RuntimeError(STALE_END)
                self._wait_new_round()
                continue
            if over:
                in_round = False
                self.log.result = over
                done.append(self.log)
                self.say(f"第 {len(done)} 局{'赢了' if over == 'win' else '输了'}")
                self.mem, self.log = Memory(), RoundLog()
                if len(done) < rounds and not self.press(seen, *START_WORDS):
                    raise RuntimeError("这局打完了，没找到再来一局的按钮")
                if len(done) < rounds:
                    self._wait_new_round()
                continue
            if seen.hand:
                in_round = True
            if self.bid(seen):
                continue
            if seen.my_turn and seen.hand:
                self.play_hand(seen)
                continue
            if not seen.hand and self.press(seen, *START_WORDS):
                continue
            self.sleep(POLL)
        return done

    def _wait_new_round(self) -> None:
        for _ in range(40):
            if self.stopped():
                return
            seen = self.table.read()
            if not seen.over:
                return
            self.sleep(POLL)


def summary(logs: list[RoundLog]) -> str:
    wins = sum(1 for g in logs if g.result == "win")
    return f"打了 {len(logs)} 局，赢 {wins} 局" + (f"（{len(logs) - wins} 局输了）" if len(logs) > wins else "")


__all__ = ["CardPlayer", "RoundLog", "new_entries", "summary", "words"]
