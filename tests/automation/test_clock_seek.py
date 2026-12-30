"""用户说了时段，眼前是一长列带钟点的：程序替模型直接跳到那一段读。"""
from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest

from cyber_worker.automation.agent.clock_seek import asked_span, seek_instead


@dataclass(frozen=True)
class Step:
    tool: str
    args: dict = field(default_factory=dict)


def D(tool, **args):
    return Step(tool, args)


TRAINS = {"e1": "17:25 G808 18:33", "e2": "17:29 G7256 18:38", "e3": "17:30 G938 18:48"}


@pytest.mark.parametrize(("text", "want"), [
    ("上海到南京，明天下午，二等座", ("12:00", "18:00")), ("下午3点到6点的场次", ("15:00", "18:00")),
    ("看看 9:30-11:00 有没有空", ("09:30", "11:00")), ("晚上的票", ("18:00", "23:59")),
    ("上午或者晚上都行", None), ("哪趟最便宜", None)])
def test_the_part_of_the_day_the_user_named(text, want):
    got = asked_span(text)
    assert (got and got[1:]) == want


def _state():
    once = set()
    return SimpleNamespace(done=[], once=once, first=lambda k: k not in once and not once.add(k))


def test_paging_through_a_timed_list_becomes_a_jump_once():
    st = _state()
    got = seek_instead(D("scroll", direction="up"), TRAINS, st, "明天下午的票")
    assert got.tool == "read_all" and got.args == {"direction": "down", "from": "12:00", "to": "18:00"}
    assert "12:00" in st.done[-1]
    again = D("scroll", direction="up")
    assert seek_instead(again, TRAINS, st, "明天下午的票") is again             # 只替它换一次


def test_other_moves_and_other_screens_are_left_alone():
    chat = {"e1": "张三 12:01", "e2": "好的"}
    for d, seen, text in ((D("scroll", direction="up"), chat, "下午的消息"), (D("scroll", direction="up"), TRAINS, "最便宜的票"),
                          (D("scroll", direction="up", edge=True), TRAINS, "下午的票"),
                          (D("click", target="e1"), TRAINS, "下午的票"),
                          (D("read_all", limit=5), TRAINS, "下午的票")):
        assert seek_instead(d, seen, _state(), text) is d
    st = _state()
    own = D("read_all", **{"from": "14:00", "to": "16:00"})
    assert seek_instead(own, TRAINS, st, "下午的票") is own and not st.first("clock_seek")
    said = {f"e{i}": f"G {i} 次列车17点{i + 10}分从上海虹桥出发,19点整到达南京南" for i in range(3)}
    assert seek_instead(D("read_all"), said, _state(), "下午的票").args["from"] == "12:00"  # 控件把钟点报成「几点几分」
    plain = seek_instead(D("read_all"), TRAINS, _state(), "下午的票")
    assert plain.args["from"] == "12:00"


def test_a_list_once_seen_out_of_order_is_never_jumped_by_the_clock():
    """手机车票列表真出过：按用时排的，下一屏碰巧从早到晚，又被当成按钟点排。"""
    st, d = _state(), D("scroll", direction="down")
    mixed = dict(enumerate(["11:59 A1 12:31", "19:34 A2 20:08", "13:05 A3 13:44"]))
    lucky = dict(enumerate(["19:14 A4 20:08", "21:01 A5 21:35", "20:40 A6 21:35"]))
    assert seek_instead(d, mixed, st, "明天下午的票") is d
    assert seek_instead(d, lucky, st, "明天下午的票") is d
    assert seek_instead(d, lucky, _state(), "明天下午的票") is not d
