"""choose_file：工具这一层（驱动怎么选在 tests/automation/test_file_panel.py）。"""

from pathlib import Path

import pytest

from cyber_worker.engine.planner.situation import Decision, Rejected, Situation
from cyber_worker.engine.planner.tools import screen


class Driver:
    def __init__(self):
        self.chosen = []

    def choose_file(self, path):
        self.chosen.append(path)
        return "选好了"


def _runner(tmp_path):
    from cyber_worker.automation.live import LiveRunner, Run
    r = LiveRunner(None)
    r.capture_dir = tmp_path / "user_data" / "captures"
    return r, Run("r1", "发朋友圈")


def test_picks_the_given_file(tmp_path):
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x")
    r, run = _runner(tmp_path)
    d = Driver()
    out = r._choose_file(run, Decision("选视频", "choose_file", {"path": str(f)}), d)
    assert d.chosen == [str(f)] and "选好了" in out and run.steps[-1].hit


def test_hidden_folder_is_copied_somewhere_visible(tmp_path):
    f = tmp_path / ".cache" / "a.mp4"
    f.parent.mkdir()
    f.write_bytes(b"x")
    r, run = _runner(tmp_path)
    d = Driver()
    r._choose_file(run, Decision("选视频", "choose_file", {"path": str(f)}), d)
    picked = d.chosen[0]
    assert ".cache" not in picked and picked.startswith(str(tmp_path / "user_data" / "file_picks"))
    assert Path(picked).read_bytes() == b"x"


def test_missing_file_or_no_support_fails_plainly(tmp_path):
    r, run = _runner(tmp_path)
    out = r._choose_file(run, Decision("选", "choose_file", {"path": str(tmp_path / "nope.mp4")}), Driver())
    assert "本机没有这个文件" in out and run.steps[-1].failed
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x")
    out = r._choose_file(run, Decision("选", "choose_file", {"path": str(f)}), object())
    assert "ask_user" in out and run.steps[-1].failed


def test_form_wants_a_full_path():
    form = screen._choose_file_form
    with pytest.raises(Rejected):
        form("choose_file", {"path": "user_data/edits/a.mp4"}, Situation(task="发"))
    assert form("choose_file", {"path": " /Users/x/a.mp4 "}, Situation(task="发"))["path"] == "/Users/x/a.mp4"
