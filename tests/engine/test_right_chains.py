"""回答里一步步写下来的算式：几段算出来都相等，后面的数是算出来的，不用出处。"""
import time

import pytest

from cyber_worker.engine.voice.arithmetic import without_right_results


@pytest.mark.parametrize("text, left", [
    ("年应税 = (15000×12 + 60000) − 2600×12 = 240000 − 31200 = 208800", "年应税 = (15000×12 + 60000) − 2600×12"),
    ("(3+4)×5 = 35", "(3+4)×5"),
    ("(3+4)×5 = 36", "(3+4)×5 = 36"),  # 算错的留着
    ("(15000×12 + 60000) = 240000 − 60000 = 180000", "(15000×12 + 60000) = 240000 − 60000 ="),  # 前两段不等，只认后面算对的
    ("2026-12-30 = 1984", "2026-12-30 = 1984"),
])
def test_a_chain_of_equal_steps_keeps_only_the_first_one(text, left):
    assert without_right_results(text).strip() == left


def test_long_runs_of_numbers_do_not_take_long():
    began = time.monotonic()
    without_right_results("|" + "1-2 (3 " * 500 + "=" + "4 " * 500)
    assert time.monotonic() - began < 1
