"""不限想多长的只有回合制游戏：上网、办公也写着「可以慢慢来」，不能跟着不限。"""
import pytest

from cyber_worker.engine import planner
from cyber_worker.engine.planner import Situation


@pytest.mark.parametrize(("tolerant", "turn_based", "deep"), [(True, True, True), (False, True, False), (True, False, False)])
def test_only_turn_based_games_think_without_a_limit(tolerant, turn_based, deep):
    seen = []

    class LLM:
        def chat_tool(self, messages, tools, **kw):
            seen.append(kw.get("deep", False))
            return "finish", {"result": "好"}

    planner._ask(LLM(), [], Situation(task="查一下", tolerant=tolerant, turn_based=turn_based))
    assert seen == [deep]
