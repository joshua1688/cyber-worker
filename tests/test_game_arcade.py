"""摸键测验场：几种不同类型的模拟游戏里都能认出「我」（完整打分用 `python -m cyber_worker.game.eval.arcade 6 --gate`）。"""
import pytest

from cyber_worker.game import affordance as af
from cyber_worker.game.eval import arcade as ar


def _make(sim):
    return af.Discovery(sim.grab, sim.segment, sim.tap, sim.down, sim.up, revive=sim.revive)


@pytest.mark.parametrize("genre", ["跑酷", "俯视走路", "射击"])
def test_it_finds_itself_in_different_kinds_of_games(genre):
    score = ar.play(genre, 0, _make)
    assert score.me_ok, score.wrong
