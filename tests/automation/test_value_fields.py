"""网页上的日期 / 时间框、滑块：写的字拆成每一格，一格一格设好。"""
import sys
from types import SimpleNamespace as NS

import pytest

if sys.platform != "darwin":
    pytest.skip("只有 macOS 有这一层", allow_module_level=True)

from cyber_worker.automation.io.mac import ax, value_fields

DAY = ("日", "月", "年")


@pytest.mark.parametrize(("text", "names", "want"), [
    ("2027-01-05", DAY, {"日": 5, "月": 1, "年": 2027}),
    ("2027年1月5日", DAY, {"日": 5, "月": 1, "年": 2027}),
    ("20270105", DAY, {"日": 5, "月": 1, "年": 2027}),
    ("9:30", ("时", "分"), {"时": 9, "分": 30}),
    ("2027/1/5 21:45", (*DAY, "时", "分"), {"日": 5, "月": 1, "年": 2027, "时": 21, "分": 45}),
    ("2027-01-05", (*DAY, "时", "分"), None),  # 还要几点几分
    ("2027-13-05", DAY, None),
    ("明天", DAY, None),
])
def test_what_was_written_is_split_into_cells(text, names, want):
    assert value_fields.wanted(text, names) == want


def _cell(monkeypatch, start, step=1, blank_to=None):
    cell = NS(v=float(start), pressed=0)

    def act(_e, name):
        cell.pressed += 1
        cell.v = blank_to if blank_to and not cell.v else cell.v + (step if name == "AXIncrement" else -step)
        return 0
    monkeypatch.setattr(ax, "attr", lambda e, _n: e.v)
    monkeypatch.setattr(ax, "AX", NS(AXUIElementPerformAction=act))
    return cell


def test_an_empty_year_jumps_to_this_year_and_then_walks_back(monkeypatch):
    cell = _cell(monkeypatch, 0, blank_to=2026.0)
    assert value_fields._step_to(cell, 1990) and cell.v == 1990


def test_a_slider_stops_when_the_number_falls_between_two_steps(monkeypatch):
    cell = _cell(monkeypatch, 1000, step=50)
    assert value_fields._step_to(cell, 300)
    assert not value_fields._step_to(cell, 725) and cell.pressed < 30


def test_a_field_whose_cells_are_unknown_is_never_reported_as_set(monkeypatch):
    monkeypatch.setattr(value_fields, "cells", lambda e: {})
    assert value_fields.fill("框", "AXDateTimeArea", "2027-01-05") is not None
    assert "点开" in value_fields.format_note("框", "AXDateTimeArea")


def test_the_cells_are_found_in_chinese_and_english(monkeypatch):
    for names in (("day", "month", "year"), ("日", "月", "年")):
        monkeypatch.setattr(ax, "walk", lambda area, want, names=names: list(names))
        monkeypatch.setattr(ax, "attr", lambda e, n: e if n == "AXTitle" else None)
        assert set(value_fields.cells("框")) == {"日", "月", "年"}
