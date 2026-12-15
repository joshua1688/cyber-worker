import random

from cyber_worker.engine.cards import search
from cyber_worker.engine.cards.rules import BUILT_IN, classify

DDZ = BUILT_IN["斗地主"]
PDK = BUILT_IN["跑得快"]


def test_plays_out_whole_hand():
    v = search.View(DDZ, 0, (5, 6, 7, 8, 9), [5, 17, 17])
    got = search.decide(v, 0.05, random.Random(0))
    assert got.combo is not None and got.combo.cards == (5, 6, 7, 8, 9)


def test_choice_is_legal_and_in_time():
    rng = random.Random(1)
    hand = (3, 3, 4, 6, 7, 9, 10, 10, 12, 13, 14, 15, 15, 16, 17, 8, 5)
    last = classify((11,), DDZ)
    v = search.View(DDZ, 0, tuple(sorted(hand)), [17, 17, 20], last, 2, first=2)
    got = search.decide(v, 0.2, rng)
    assert got.combo is None or search.valid(got.combo, v)
    assert got.tries > 0


def test_must_beat_never_passes():
    v = search.View(PDK, 0, (3, 4, 9, 13), [4, 10, 10], classify((8,), PDK), 2)
    assert None not in search.legal(v)


def test_alarm_single_plays_biggest():
    v = search.View(PDK, 0, (3, 4, 9, 13), [4, 1, 10])
    singles = [m for m in search.legal(v) if m is not None and m.kind == "single"]
    assert [m.main for m in singles] == [13]


def test_unseen_and_deal_keep_counts():
    v = search.View(DDZ, 0, (*tuple(range(3, 15)), 3, 4, 5, 6, 7), [17, 16, 20], played=(15,),
                    known={2: (16, 17, 15)}, first=2)
    hands = search.deal(v, random.Random(2))
    assert [len(h) for h in hands] == [17, 16, 20]
    assert {16, 17} <= set(hands[2])
