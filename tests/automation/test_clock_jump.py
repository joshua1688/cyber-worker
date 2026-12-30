"""先跳到要的钟点再读：跳得少、不跳过头；不按钟点排的回到最上面；到头了就停。"""
from __future__ import annotations

from cyber_worker.automation.agent import clock_span
from cyber_worker.automation.agent.clock_jump import TreeSight, seek
from cyber_worker.automation.agent.clock_span import ClockSpan

ROWS, SHOWN = 160, 6


class List:
    """一列 160 趟，一屏看得见 6 趟，每屏高 600。"""

    def __init__(self, at=lambda i: 240 + i * 7, first=0):
        self.pos, self.moves, self.at = first, 0, at

    def look(self):
        rows = range(self.pos, min(ROWS, self.pos + SHOWN))
        return {f"e{i}": f"{self.at(i) // 60:02d}:{self.at(i) % 60:02d} 第{i}趟" for i in rows}

    def scroll_by(self, way, points, ref=None):
        self.moves += 1
        step = round(points / 600 * SHOWN) * (1 if way == "down" else -1)
        self.pos = max(0, min(ROWS - SHOWN, self.pos + step))

    def go(self, start, end):
        clock = ClockSpan.of(start, end)
        return seek(TreeSight(self, None, 600, self.look, lambda was: was, 60), clock, 0.8, lambda: None)


def starts(rows):
    return [240 + i * 7 for i in range(rows.pos, rows.pos + SHOWN)]


def test_it_jumps_near_the_start_in_a_few_moves_from_either_side():
    for first in (0, ROWS - SHOWN):
        rows = List(first=first)
        assert rows.go("12:00", "18:00")
        assert rows.moves <= 12 and starts(rows)[0] <= 720 + 7 * SHOWN and starts(rows)[-1] >= 720 - 7
        assert first or starts(rows)[0] <= 720  # 从上面来的：开头那条没被跳过去


def test_a_list_not_in_order_goes_back_to_the_top():
    rows = List(at=lambda i: 240 + (i * 311) % 400)
    assert rows.go("20:00", "22:00") and rows.pos == 0


def test_no_clocks_and_the_end_of_the_list():
    rows = List(at=lambda i: 240 + i)
    assert rows.go("20:00", "") and rows.pos == ROWS - SHOWN


def test_a_list_sorted_by_duration_is_not_in_clock_order():
    """手机 12306 上真读到的几屏：按耗时排的不能按钟点跳，会漏掉最前面最快的。"""
    for column in (["13:22", "19:43", "17:31", "14:56", "14:33"], ["15:31", "07:30", "09:33", "08:18", "19:38"],
                   ["14:19", "14:40", "16:40", "08:22", "15:28"],
                   ["11:59", "11:39", "19:34", "19:14", "21:01"]):  # 碰巧一个比一个晚
        assert not clock_span.in_order(column), column
    for column in (["04:08", "04:32", "04:45", "05:14", "05:52"], ["12:50", "12:50", "13:09", "13:09", "12:56"],
                   ["12:00", "14:10", "12:05", "14:20", "12:30", "14:55"]):  # 开始、到达各占一格
        assert clock_span.in_order(column), column
    spoken = ["G1次列车16点31分从上海出发,17点40分到达", "G2次列车13点22分从上海出发,14点24分到达",
              "G3次列车10点整从上海出发,11点8分到达"]
    assert not clock_span.by_clock(spoken) and clock_span.by_clock(spoken[::-1])


def test_reading_does_not_stop_at_the_end_of_the_span_in_a_mixed_list():
    clock = ClockSpan.of("12:00", "18:00")
    assert not clock.passed("11:59\n19:34\n21:01") and not clock.passed("18:41\n18:21\n19:00\n20:10\n21:30")
