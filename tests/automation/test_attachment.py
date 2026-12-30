"""交出去之前核对附件：放进去的文件和画面上选中的对不上就先不交。"""

from __future__ import annotations

from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from cyber_worker.automation.agent.tools import attachment
from cyber_worker.engine.planner.situation import Decision

SEEN = (("e1", "发布"), ("e2", "Submit post"), ("e3", "返回"))


@pytest.fixture
def case(tmp_path):
    path = tmp_path / "要发的.png"
    cv2.imwrite(str(path), np.full((900, 1200, 3), 90, np.uint8))
    asked = []

    def build(answer, files=(str(path),)):
        rt = SimpleNamespace(same_files=lambda fs, screen: asked.append(fs) or answer)
        run = SimpleNamespace(attached=list(files), wrong_files=0)
        return rt, run, SimpleNamespace(capture=lambda: np.zeros((400, 300, 3), np.uint8)), asked
    return build


def click(ref):
    return Decision("", "click", {"target": ref})


def test_the_wrong_attachment_holds_the_submit_and_says_what_is_there(case):
    rt, run, driver, _ = case((False, "一张海报"))
    for d in (click("e1"), click("e2"), Decision("", "steps", {"list": [{"tool": "click", "args": {"target": "e1"}}]})):
        run.wrong_files = 0
        said = attachment.before_submit(rt, run, d, SEEN, driver)
        assert "一张海报" in said and "图片「要发的」" in said
    ask = Decision("", "ask_user", {"question": "发吗", "options": [{"title": "发布", "publish": {"id": 1}}]})
    run.wrong_files = 0
    assert attachment.before_submit(rt, run, ask, SEEN, driver)


def test_right_or_unsure_or_not_submitting_goes_on(case):
    for answer in ((True, "要发的"), (None, "")):
        rt, run, driver, _ = case(answer)
        assert attachment.before_submit(rt, run, click("e1"), SEEN, driver) == ""
    rt, run, driver, asked = case((False, "别的"))
    asked.clear()
    assert attachment.before_submit(rt, run, click("e3"), SEEN, driver) == "" and asked == []
    rt, run, driver, _ = case((False, "别的"), files=())
    assert attachment.before_submit(rt, run, click("e1"), SEEN, driver) == ""


def test_it_stops_insisting_after_a_few_times(case):
    rt, run, driver, _ = case((False, "别的"))
    got = [bool(attachment.before_submit(rt, run, click("e1"), SEEN, driver)) for _ in range(4)]
    assert got == [True, True, False, False]
