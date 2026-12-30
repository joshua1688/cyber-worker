"""截长图读：框出在截的那块、按钟点读到就停、到上限以后接着读、接不上滚回去重截。"""
from __future__ import annotations

import numpy as np
import pytest
from live_fakes import D, FakeDriver, agent_runner, wait_end

from cyber_worker.automation.agent import clock_jump
from cyber_worker.automation.agent.clock_span import ClockSpan, by_clock, minutes_of
from cyber_worker.automation.agent.tools import read_long
from cyber_worker.automation.media import captures
from cyber_worker.automation.vision.ocr import TextBox

ROW, VIEW = 60, 300  # 每条多高、一屏多高（像素）；1 点 = 2 像素


def _times(n: int) -> list[str]:
    """从 06:00 起每 10 分钟一条，到达时间晚两小时。"""
    return [f"{6 + i // 6:02d}:{i % 6}0 {(8 + i // 6) % 24:02d}:{i % 6}0 第{i}趟" for i in range(n)]


def _board(rows: list[str], slack: float = 1.0):
    """一列按 rows 排的内容。每条的底色里藏着序号，「认字」就是把看得见的整条念出来。slack：滚的比说的远多少倍。"""
    rng = np.random.default_rng(3)
    content = rng.integers(0, 255, (len(rows) * ROW, 100, 3), dtype=np.uint8)
    for i in range(len(rows)):
        content[i * ROW:(i + 1) * ROW, 0] = (i % 256, i // 256, 7)
    driver = FakeDriver(page=(("e1", "认出来的字" * 10),))
    top, moves = {"y": 0.0}, []
    driver.from_picture = lambda: True
    driver.view_height = lambda ref=None: VIEW / 2
    driver.capture = lambda: content[int(top["y"]):int(top["y"]) + VIEW]

    def scroll_by(direction, points, ref=None):
        moves.append((direction, points))
        go = points * 2 * slack * (1 if direction == "down" else -1)
        top.update(y=max(0.0, min(top["y"] + go, len(content) - VIEW)))

    driver.scroll_by = scroll_by

    def read(image):
        ids = [int(p[0]) + 256 * int(p[1]) for p in image[:, 0]]
        whole = [i for i in dict.fromkeys(ids) if ids.count(i) >= ROW]
        return [(rows[i], float(ids.index(i)), float(ROW)) for i in whole]

    return driver, top, moves, read


def _run(driver, read, *asks, tmp_path, ocr=None):
    r, _, _, asked = agent_runner([D("create_workflow", name="x", app="车票", inputs={}), *asks, D("finish", result="好")],
                                  driver)
    r.capture_dir = tmp_path
    r._read_text = lambda image: "\n".join(t for t, *_ in read(image))
    r.read_placed, r.ocr = read, ocr
    ops = []
    r._op = lambda run, kind, data=None, **kw: ops.append((kind, data or {}))
    r.start("看看下午的车")
    assert wait_end(r)["status"] == "done"
    return asked[-1]["done"], [f["text"].split()[-1] for f in r._run.feed], ops


def test_a_clock_range_skips_ahead_and_stops_once_past_it(tmp_path):
    driver, top, _moves, read = _board(_times(100))
    done, got, _ = _run(driver, read, D("read_all", **{"from": "12:00", "to": "15:00"}), tmp_path=tmp_path)
    said = next(x for x in done if x.startswith("截长图读"))
    assert "12:00–15:00" in said and "读全了" in said
    seen = set(got)
    assert all(f"第{i}趟" in seen for i in range(36, 54))  # 12:00 到 14:50 一趟不漏
    assert "第20趟" not in seen and "第80趟" not in seen  # 前面的跳过，过了就停
    assert top["y"] < 66 * ROW


def test_a_clock_range_that_is_already_past_goes_back_up_to_its_start(tmp_path):
    driver, top, _moves, read = _board(_times(100))
    top["y"] = 60 * ROW
    _done, got, _ = _run(driver, read, D("read_all", **{"from": "12:00", "to": "13:00"}), tmp_path=tmp_path)
    assert all(f"第{i}趟" in got for i in range(36, 42))


def test_a_start_far_above_is_reached_in_a_few_long_jumps(tmp_path):
    driver, top, moves, read = _board(_times(108))
    top["y"] = 103 * ROW                                      # 停在 23 点
    _done, got, _ = _run(driver, read, D("read_all", **{"from": "12:00", "to": "13:00"}), tmp_path=tmp_path)
    assert all(f"第{i}趟" in got for i in range(36, 42)) and "第90趟" not in got
    ups = [points for way, points in moves if way == "up"]
    assert len(ups) <= 8 and max(ups) > VIEW / 2              # 一次跳几屏，不是一屏屏往回翻


def test_the_jump_reads_plain_lines_not_the_chat_layout(tmp_path):
    """只有一屏时一列车次会被整理成聊天、一个钟点也不剩：跳的时候按原样一行行的字看。"""
    driver, top, _moves, read = _board(_times(108))
    top["y"] = 80 * ROW

    def chat_like(image):
        return read(image) if len(image) > 3 * VIEW else [("对方：[图片]", 0.0, 40.0)]

    def lines(image):
        return [TextBox(t, 0, int(y), 90, int(h), 0.9) for t, y, h in read(image)]

    done, got, _ = _run(driver, chat_like, D("read_all", **{"from": "12:00", "to": "15:00"}), tmp_path=tmp_path, ocr=lines)
    assert all(f"第{i}趟" in got for i in range(36, 54)) and "读全了" in "\n".join(done)


def test_a_few_rows_out_of_order_do_not_stop_the_jump(tmp_path):
    """列表里常有几条先后颠倒：钟点一时没有更早，不等于不是按时间排的。"""
    rows = _times(108)
    for i in range(55, 80, 5):  # 每一小段倒过来排
        rows[i:i + 5] = rows[i:i + 5][::-1]
    rows[60:70] = rows[65:70] + rows[60:65]
    for at in (75, 82, 90, 100):
        driver, top, _moves, read = _board(rows)
        top["y"] = at * ROW
        _done, got, _ = _run(driver, read, D("read_all", **{"from": "12:00", "to": "14:00"}), tmp_path=tmp_path)
        assert all(f"第{i}趟" in got for i in range(36, 48)), at


def test_a_start_never_reached_is_not_called_complete(tmp_path, monkeypatch):
    monkeypatch.setattr(clock_jump, "SEEK_JUMPS", 1)
    driver, top, _moves, read = _board(_times(108))
    top["y"] = 100 * ROW
    done, _got, _ = _run(driver, read, D("read_all", **{"from": "07:00", "to": "08:00"}), tmp_path=tmp_path)
    said = "\n".join(done)
    assert "开头没翻到" in said and "这一段读全了" not in said


def test_a_long_list_of_clocks_is_told_from_a_chat():
    assert by_clock(["17:25 G808 18:33", "17:29", "18:38", "17:30 G938 18:48"])
    assert not by_clock(["13:06", "张三 12:01", "好的", "12:40"])


def test_a_list_not_ordered_by_time_is_read_to_the_end(tmp_path):
    rows = _times(40)
    order = np.random.default_rng(1).permutation(40)
    driver, _top, _moves, read = _board([rows[i] for i in order])
    _done, got, _ = _run(driver, read, D("read_all", **{"from": "09:00", "to": "10:00"}), tmp_path=tmp_path)
    assert all(f"第{i}趟" in got for i in range(18, 24))


def test_reading_stops_at_the_limit_and_more_goes_on_from_there(tmp_path, monkeypatch):
    monkeypatch.setattr(read_long, "LONG_MAX", 5)
    driver, _top, _moves, read = _board(_times(60))
    done, got, _ = _run(driver, read, D("read_all"), D("read_all", more=True), tmp_path=tmp_path)
    first, second = [x for x in done if x.startswith("截长图读")]
    assert "more: true" in first and "左右" in first and "只看了这些" in first
    seen = set(got)
    upto = max(i for i in range(60) if f"第{i}趟" in seen)
    assert upto >= 35 and all(f"第{i}趟" in seen for i in range(upto + 1))  # 两次连着，中间不漏
    assert f"1–{upto + 1}" in second  # 编号接着前面的往下编


def test_a_screen_that_does_not_join_is_taken_again_from_a_bit_back(tmp_path):
    """手机上手指划得比说的远：接不上就滚回去一截重截，不留缺口，以后每下也少滚。"""
    driver, _top, moves, read = _board(_times(60), slack=2.2)
    done, got, _ = _run(driver, read, D("read_all"), tmp_path=tmp_path)
    said = next(x for x in done if x.startswith("截长图读"))
    assert "没接上" not in said and any(way == "up" for way, _ in moves)
    assert all(f"第{i}趟" in got for i in range(60))


def test_the_part_being_read_is_framed_and_the_long_picture_is_kept(tmp_path):
    driver, _top, _moves, read = _board(_times(30))
    from cyber_worker.automation.agent import shot_cue
    place, shot_cue.ShotCue._place = shot_cue.ShotCue._place, lambda self, box: list(box)
    try:
        done, _, ops = _run(driver, read, D("read_all"), tmp_path=tmp_path)
    finally:
        shot_cue.ShotCue._place = place
    cues = [(k, d) for k, d in ops if k in ("frame", "shutter")]
    kinds = [k for k, _ in cues]
    assert kinds[0] == "frame" and kinds[-1] == "shutter" and kinds.count("shutter") == 1
    screens = [d["screens"] for k, d in cues if k == "frame"]
    assert screens == sorted(screens) and screens[-1] >= 5
    pic = cues[-1][1]["pic"]
    meta = captures.meta(tmp_path, pic)
    assert meta["long"] and meta["h"] == 30 * ROW and pic in str(done)


@pytest.mark.parametrize(("spec", "want"), [("12:00", 720), ("下午2点", 840), ("14点半", 870), ("9:05", 545), ("昨天", None),
                                            ("昨天 12:00", None), (r"^\d{1,2}:\d{2}$", None), ("G14", None)])
def test_only_a_bare_time_of_day_is_a_clock(spec, want):
    assert minutes_of(spec) == want


def test_clock_range_needs_both_ends_to_be_clocks():
    assert ClockSpan.of("昨天", "12:00") is None and ClockSpan.of("18:00", "12:00") is None and ClockSpan.of("", "") is None
    span = ClockSpan.of("", "18:00")
    assert span is not None and span.pattern == "18:00 以前"
    assert not span.passed("16:01 18:08\n16:20 18:40")  # 到达过了、出发没过：还没读完
    assert not span.passed("17:50 19:40\n18:03 20:00")
    assert span.passed("18:05 20:00\n18:10 20:30")
