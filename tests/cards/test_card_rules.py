from cyber_worker.engine.cards.rules import BUILT_IN, RuleSet, answers, beats, classify, known

DDZ = BUILT_IN["斗地主"]
PDK = BUILT_IN["跑得快"]


def kind(cards, rules=DDZ, ending=False):
    c = classify(tuple(cards), rules, ending)
    return c.kind if c else None


def test_doudizhu_kinds():
    assert kind([3]) == "single"
    assert kind([16, 17]) == "rocket"
    assert kind([9, 9, 9, 9]) == "bomb"
    assert kind([5, 5, 5, 3]) == "triple_single"
    assert kind([5, 5, 5, 3, 3]) == "triple_pair"
    assert kind([3, 4, 5, 6, 7]) == "straight"
    assert kind([3, 4, 5, 6]) is None  # 顺子至少 5 张
    assert kind([10, 11, 12, 13, 14, 15]) is None  # 2 不能连
    assert kind([3, 3, 4, 4, 5, 5]) == "pair_chain"
    assert kind([7, 7, 7, 8, 8, 8, 3, 9]) == "plane_singles"
    assert kind([7, 7, 7, 8, 8, 8]) == "plane"
    assert kind([6, 6, 6, 6, 3, 4]) == "four_two_singles"


def test_beats():
    pair = classify((9, 9), DDZ)
    assert beats(classify((10, 10), DDZ), pair, DDZ)
    assert not beats(classify((8, 8), DDZ), pair, DDZ)
    assert not beats(classify((10,), DDZ), pair, DDZ)
    assert beats(classify((3, 3, 3, 3), DDZ), pair, DDZ)
    assert beats(classify((16, 17), DDZ), classify((15, 15, 15, 15), DDZ), DDZ)
    assert not beats(classify((4, 5, 6, 7, 8, 9), DDZ), classify((3, 4, 5, 6, 7), DDZ), DDZ)  # 张数不同


def test_answers_only_what_beats():
    last = classify((12,), DDZ)
    got = {c.cards for c in answers((3, 13, 14, 16, 17), last, DDZ)}
    assert (13,) in got and (16, 17) in got and (3,) not in got


def test_paodekuai_short_wings_at_end():
    assert kind([8, 8, 8, 4], PDK) is None
    assert kind([8, 8, 8, 4], PDK, ending=True) == "triple_pair"
    assert kind([3, 3, 4, 4], PDK) == "pair_chain"  # 两对就能连


def test_rules_round_trip_and_lookup():
    again = RuleSet.from_json(PDK.to_json())
    assert again == PDK
    assert known("单机斗地主单机版") is DDZ
    assert known("记事本") is None


def test_rules_written_by_model():
    from cyber_worker.automation.agent.tools.cards import written_rules
    got = written_rules({"players": 3, "hand_size": 17, "kinds": ["single", "pair", "bomb", "nonsense"]}, "某款牌")
    assert got is not None and got.kinds == ("single", "pair", "bomb") and len(got.deck) == 54
    assert written_rules({"players": 9, "hand_size": 17}, "x") is None
