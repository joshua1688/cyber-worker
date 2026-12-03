"""学习曲线：越玩越好看得出来；和底线比的门槛；从日志读每局。"""
from cyber_worker.game.eval import learning_curve as lc


def test_a_rising_curve_has_a_positive_trend_and_a_better_end():
    c = lc.curve([1, 2, 3, 5, 8, 13, 21, 34, 55])
    assert c.trend > 0 and c.last > c.first and c.best == 55


def test_one_lucky_round_does_not_make_a_trend():
    assert abs(lc.curve([5, 5, 5, 500, 5, 5, 5]).trend) < 1e-9


def test_the_gate_needs_the_end_and_the_median_to_hold():
    base = lc.curve([5, 10, 20, 30])
    assert lc.passes(lc.curve([6, 12, 25, 40]), base)[0]
    ok, why = lc.passes(lc.curve([60, 2, 2, 2]), base)
    assert not ok and "后几局" in why


def test_rounds_are_read_from_a_controller_log():
    log = "第 1 局结束：活了 0.5 秒，跳了 0 次\n别的\n第 2 局结束：活了 17.4 秒，跳了 16 次"
    assert lc.rounds_in(log) == [0.5, 17.4]


def test_the_recorded_baselines_load():
    assert "恐龙实机-老控制器-960x620" in lc.baselines()
