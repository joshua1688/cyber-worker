"""用一个按控件文字出牌的假牌桌（规则和练习斗地主一样：我是地主先出，右家、左家按快速策略跟）打完整局。"""

import random
from dataclasses import replace

from cyber_worker.automation.cards.player import CardPlayer, new_entries, summary
from cyber_worker.automation.cards.seen import TextTable
from cyber_worker.engine.cards import policy
from cyber_worker.engine.cards.deck import SUITS, minus, name
from cyber_worker.engine.cards.rules import BUILT_IN, beats, classify

DDZ = BUILT_IN["斗地主"]
SEAT = {1: "右家", 2: "左家"}


class FakeTable:
    def __init__(self, seed, rules=DDZ):
        self.rules = rules
        rng = random.Random(seed)
        deck = list(DDZ.deck)
        rng.shuffle(deck)
        self.me = [[r, SUITS[i % 4], False] for i, r in enumerate(sorted(deck[:20]))]
        self.hands = {1: tuple(sorted(deck[20:37])), 2: tuple(sorted(deck[37:]))}
        self.last, self.by, self.over, self.bad = None, None, "", 0
        self.log, self.rng = [], rng
        self.redraw, self.gen = False, 0  # redraw：每点一下整排牌重画，旧编号作废（网页牌桌那样）

    def elements(self):
        out = [("h", "你是地主" + ("。你赢了" if self.over == "win" else "。电脑赢了" if self.over else ""))]
        out += [(f"c{i}" + (f"g{self.gen}" if self.redraw else ""), f"{s}{name(r)}" + ("（选中）" if up else ""))
                for i, (r, s, up) in enumerate(self.me)]
        if not self.over:
            out += [("go", "出牌"), ("pass", "不要"), ("clr", "清空选择")]
        out.append(("n", f"右家还剩 {len(self.hands[1])} 张，左家还剩 {len(self.hands[2])} 张"))
        out += [(f"l{i}", line) for i, line in enumerate(self.log[:6])]
        return out

    def click(self, ref):
        if self.redraw and ref.startswith("c"):
            i, gen = ref[1:].split("g")
            if int(gen) != self.gen:
                raise RuntimeError("这个东西按不下去")  # 拿着重画前的编号
            self.me[int(i)][2] ^= True
            self.gen += 1
        elif ref.startswith("c") and ref[1:].isdigit():
            self.me[int(ref[1:])][2] ^= True
        elif ref == "clr":
            for c in self.me:
                c[2] = False
        elif ref == "pass":
            assert self.last is not None
            self.log.insert(0, "你：不要")
            self.others()
        elif ref == "go":
            cards = tuple(sorted(r for r, _s, up in self.me if up))
            k = classify(cards, self.rules)
            if not k or not beats(k, self.last, self.rules):
                self.bad += 1
                return
            self.me = [c for c in self.me if not c[2]]
            self.log.insert(0, "你出了：" + " ".join(map(name, cards)))
            self.last, self.by = k, 0
            if not self.me:
                self.over = "win"
                return
            self.others()

    def others(self):
        for seat in (1, 2):
            if self.by == seat:
                self.last, self.by = None, None
            hand = self.hands[seat]
            danger = len(self.me) <= 4
            if self.last is None:
                c = policy.lead(hand, self.rules, self.rng, danger)
            else:
                c = policy.follow(hand, self.last, self.rules, self.by not in (None, 0), danger, self.rng)
            if c is None:
                self.log.insert(0, f"{SEAT[seat]}：不要")
                continue
            self.hands[seat] = minus(hand, c.cards)
            self.log.insert(0, f"{SEAT[seat]}出了：" + " ".join(map(name, c.cards)))
            self.last, self.by = c, seat
            if not self.hands[seat]:
                self.over = "lose"
                return
        if self.by == 0:
            self.last, self.by = None, None


def test_plays_whole_rounds_without_illegal_moves():
    results = []
    for seed in range(4):
        game = FakeTable(seed)
        player = CardPlayer(TextTable(game), DDZ, say=lambda _t: None, stopped=lambda: False,
                            sleep=lambda _s: None, think=0.05, rng=random.Random(seed))
        logs = player.play(1)
        assert len(logs) == 1 and logs[0].result in ("win", "lose")
        assert game.bad == 0
        results.append(logs[0])
    assert "打了 4 局" in summary(results)


def test_new_log_entries():
    assert new_entries([], [("a",), ("b",)]) == [("a",), ("b",)]
    assert new_entries([("b",), ("c",)], [("a",), ("b",), ("c",)]) == [("a",)]
    assert new_entries([("a",)], [("a",)]) == []


def test_learns_kinds_the_game_does_not_have():
    """游戏没有三带二、飞机、四带二（练习版）：被拒一次就不再出这种，照样打完。"""
    plain = replace(DDZ, kinds=("single", "pair", "triple", "triple_single", "straight", "bomb", "rocket"))
    refused = 0
    for seed in range(6):
        game = FakeTable(seed, plain)
        player = CardPlayer(TextTable(game), DDZ, say=lambda _t: None, stopped=lambda: False,
                            sleep=lambda _s: None, think=0.05, rng=random.Random(seed))
        logs = player.play(1)
        assert logs[0].result in ("win", "lose")
        refused += game.bad
        assert set(player.rules.kinds) >= set(plain.kinds)
    assert refused <= 6 * 4


def test_table_that_redraws_after_every_click():
    """网页牌桌点一张就重画整排牌：一次点一张、点完重看，不拿旧编号接着点。"""
    t = FakeTable(3)
    t.redraw = True
    p = CardPlayer(TextTable(t), DDZ, lambda s: None, lambda: False, sleep=lambda s: None, think=0.02, rng=random.Random(3))
    logs = p.play(1)
    assert logs and logs[0].result in ("win", "lose") and t.bad == 0


class LaggyTable(FakeTable):
    """点一张牌，要再读两次画面才显示翘起来（控件重画慢）。"""

    def __init__(self, seed):
        super().__init__(seed)
        self.taps, self.lag = 0, 0

    def elements(self):
        if self.lag:
            self.lag -= 1
            shown = [c[:] for c in self.me]
            shown[self.pending][2] ^= True  # 还是点之前的样子
            real, self.me = self.me, shown
            try:
                return super().elements()
            finally:
                self.me = real
        return super().elements()

    def click(self, ref):
        super().click(ref)
        if ref.startswith("c"):
            self.taps += 1
            self.pending, self.lag = int(ref[1:]), 2


def test_waits_for_a_slow_redraw_instead_of_tapping_again():
    t = LaggyTable(1)
    p = CardPlayer(TextTable(t), DDZ, lambda s: None, lambda: False, sleep=lambda s: None, think=0.02, rng=random.Random(1))
    seen = p.look()
    want = (seen.hand[0].rank,)
    got = p.pick(seen, want)
    assert got is not None and t.taps == 1


def test_a_result_screen_left_from_last_time_is_not_counted_as_a_round():
    """一上来就是上一局的结算：不算这次打的。有「再来一局」就开新一局真打，没有就照实说开不了。"""
    import pytest

    from cyber_worker.automation.cards.player import STALE_END

    class Again(FakeTable):
        def elements(self):
            return super().elements() + ([("again", "再来一局")] if self.over else [])

        def click(self, ref):
            if ref == "again":
                self.__init__(7)
                return
            super().click(ref)

    def player_for(game):
        return CardPlayer(TextTable(game), DDZ, say=lambda _t: None, stopped=lambda: False,
                          sleep=lambda _s: None, think=0.05, rng=random.Random(1))

    game = Again(3)
    game.over, game.me = "win", []  # 上一局已经赢完
    logs = player_for(game).play(1)
    assert len(logs) == 1 and logs[0].plays > 0  # 真出过牌的那一局才算
    stale = FakeTable(3)
    stale.over, stale.me = "win", []
    with pytest.raises(RuntimeError, match="上一局的结算"):
        player_for(stale).play(1)
    assert "开新一局" in STALE_END
