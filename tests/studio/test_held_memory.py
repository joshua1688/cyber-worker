"""固定提示里的那份记忆：记了新的不整段重读，删掉的马上拿走。"""
from dataclasses import replace

from cyber_worker.engine.planner import Situation
from cyber_worker.engine.planner.conversation import static_system
from cyber_worker.engine.planner.prompt import describe
from cyber_worker.studio.wiring.held_memory import IDLE, NEW_MAX, HeldMemory


def _held():
    now = [0.0]
    held = HeldMemory(lambda: now[0])
    assert held.split(["a", "b"], ["a", "b"]) == (("a", "b"), ())
    return held, now


def test_a_new_memory_waits_beside_the_fixed_part_until_idle():
    held, now = _held()
    assert held.split(["a", "b", "c"], ["a", "b", "c"]) == (("a", "b"), ("c",))
    now[0] = IDLE - 1
    held.asked()
    now[0] += IDLE - 1
    assert held.split(["a", "b", "c"], ["a", "b", "c"])[1] == ("c",)
    now[0] += 2
    assert held.split(["a", "b", "c"], ["a", "b", "c"]) == (("a", "b", "c"), ())


def test_a_deleted_one_leaves_at_once_and_one_rotated_out_does_not_count():
    held, _ = _held()
    assert held.split(["b", "c"], ["a", "b", "c"]) == (("a", "b"), ("c",))  # 带不下了，还存着
    assert held.split(["b", "c"], ["b", "c"]) == (("b", "c"), ())
    many = [f"n{i}" for i in range(NEW_MAX + 1)]
    assert held.split(["b", "c", *many], ["b", "c", *many])[1] == ()


def test_the_fixed_text_stays_the_same_and_the_model_still_sees_the_new_one():
    s = Situation(task="算一下", memory=("喜欢爬山",))
    later = replace(s, memory_new=("家里四口人",))
    assert static_system(s) == static_system(later)
    assert "家里四口人" in describe(later)
