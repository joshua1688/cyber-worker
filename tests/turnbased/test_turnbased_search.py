"""同一个搜索，两种完全不同的游戏：连珠棋（信息全公开）和比大小的牌（看不到别人的牌）。"""

import random

from cyber_worker.engine.cards.rules import BUILT_IN
from cyber_worker.engine.cards.state import CardState
from cyber_worker.engine.turnbased import search
from cyber_worker.engine.turnbased.mnk import EMPTY, MnkState

X, Z, _ = 0, 1, EMPTY  # 先手、后手、空格


def board(*cells):
    return MnkState(3, 3, 3, tuple(cells))


def test_takes_the_win():
    s = board(X, X, _,
              Z, Z, _,
              _, _, _)
    assert search.decide(s, 0.05, random.Random(0)).action == 2


def test_blocks_the_loss():
    s = board(X, _, _,
              Z, Z, _,
              X, _, _)
    assert search.decide(s, 0.1, random.Random(0)).action == 5


def test_gomoku_board_plays_near_stones():
    s = MnkState.new(15, 15, 5).child(112)  # 中间先下一子
    got = search.decide(s, 0.1, random.Random(1)).action
    r, c = divmod(got, 15)
    assert abs(r - 7) <= 2 and abs(c - 7) <= 2


def test_same_search_on_cards_with_hidden_hands():
    rules = BUILT_IN["跑得快"]
    s = CardState(rules, 0, ((3, 4, 5, 6, 7, 9), None, None), (6, 10, 10), 0)
    got = search.decide(s, 0.1, random.Random(2))
    assert got.action is not None and got.action.cards == (3, 4, 5, 6, 7)  # 顺子先走，剩一张
    assert got.tries > 0


def test_anytime_stops_near_the_budget():
    clock = iter(x * 0.01 for x in range(10_000))
    s = MnkState.new(15, 15, 5).child(112)
    got = search.decide(s, 0.5, random.Random(3), now=lambda: next(clock))
    assert got.tries < 200


def test_countdown_found_by_ticking_number():
    from cyber_worker.engine.turnbased.clock import Countdown, think_budget
    c = Countdown()
    for t, (timer, score) in enumerate([(15, 120), (14, 120), (13, 180)]):
        c.see([("clock", timer), ("score", score)], float(t))
    assert abs(c.remaining(2.5) - 12.5) < 1e-6  # 分数跳着变不算，倒计时按秒减
    assert c.remaining(9.0) is None  # 好久没看到：不算了
    assert think_budget(None, 2.0, 1.5) == 1.5
    assert think_budget(12.5, 2.0, 1.5) == 3.0  # 时间充裕：最多想默认的两倍
    assert think_budget(3.0, 2.0, 1.5) == 0.6  # 快到点：少想
