"""勤奋：每两格一档，定出错后试几次才问用户。"""
from cyber_worker.engine import grit
from cyber_worker.engine.planner import Situation, system_prompt
from cyber_worker.flow.live import _Stuck


def test_two_cells_make_one_tier():
    assert [grit.tries(g) for g in range(1, 11)] == [1, 1, 2, 2, 3, 3, 5, 5, 8, 8]


def test_unset_or_odd_values_are_the_middle_tier():
    assert grit.tries(None) == grit.tries(0) == grit.tries(99) == 3


def test_planner_is_told_how_hard_to_try():
    lazy, keen = (system_prompt(Situation(task="打开计算器", grit=g)) for g in (1, 10))
    assert "出错 1 次就停下" in lazy and "连着失败 8 次" in keen
    assert "发送、付款、删除、登录这些照前面的规则" in lazy and "发送、付款、删除、登录这些照前面的规则" in keen


def _fail_until_told(tries: int) -> list[str]:
    stuck, said = _Stuck(tries), []
    for i in range(20):
        said.append(stuck.after("click", f"{{'target': 'e{i}'}}", "点「登录」：失败，没找到"))
        if said[-1] == _Stuck.STOP:
            break
    return said


def test_lazy_asks_after_the_first_failure():
    said = _fail_until_told(1)
    assert "连着失败 1 次" in said[0] and "ask_user" in said[0]
    assert said[-1] == _Stuck.STOP and len(said) == 4


def test_keen_keeps_trying_before_it_asks():
    said = _fail_until_told(8)
    assert said[1] == said[3] == _Stuck.NUDGE  # 先提醒换一条路
    assert "连着失败 8 次" in said[7]
    assert said[-1] == _Stuck.STOP and len(said) == 11


def test_a_blank_line_in_an_answer_is_the_next_message():
    from cyber_worker.engine.chat import say

    assert say("在的。\n\n 你说，\n我听着 \n\n\n") == "在的。\n\n你说， 我听着"
    assert say("就一句") == "就一句"
