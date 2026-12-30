"""合并给模型看的工具：露出来的名字少了，做的还是原来那些动作，旧名字也还认。"""
import pytest

from cyber_worker.engine import planner
from cyber_worker.engine.planner import Rejected, Situation
from cyber_worker.engine.planner.checks import check
from cyber_worker.engine.planner.tools import PARAMS, merged


def did(tool, **args):
    d = check({"think": "做", "tool": tool, "args": args}, Situation(task="看看", screen=(("e1", "城市"),)))
    return d.tool, d.args


@pytest.mark.parametrize(("tool", "args", "real"), [
    ("navigate", {"to": "back"}, "go_back"),
    ("navigate", {"to": "reload"}, "reload"),
    ("tabs", {"action": "list"}, "list_tabs"),
    ("tabs", {"action": "switch", "tab": "2"}, "switch_tab"),
    ("tabs", {"action": "close"}, "close_tab"),
    ("dropdown", {"target": "e1"}, "get_dropdown_options"),
    ("dropdown", {"target": "e1", "option": "广州"}, "select_option"),
    ("clipboard", {}, "read_clipboard"),
    ("clipboard", {"text": "字"}, "write_clipboard"),
    ("press_key", {"key": "Down"}, "press_key"),
    ("press_key", {"key": "Down", "seconds": 2}, "hold_key"),
    ("read_file", {"path": "/Users/x/a", "pattern": "*.json"}, "list_files"),
    ("go_back", {}, "go_back"),  # 原来的名字还认
])
def test_a_merged_tool_becomes_the_real_action(tool, args, real):
    assert did(tool, **args)[0] == real


def test_a_choice_that_does_not_exist_says_what_can_be_written():
    with pytest.raises(Rejected, match="back / forward / reload"):
        did("navigate", to="上一页")
    with pytest.raises(Rejected, match="tab"):
        did("tabs", action="switch")


def test_steps_take_merged_tools_and_keep_the_real_actions():
    _, args = did("steps", list=[{"tool": "navigate", "args": {"to": "back"}}, {"tool": "press_key", "args": {"key": "Down"}}])
    assert [x["tool"] for x in args["list"]] == ["go_back", "press_key"]


def test_the_model_is_shown_the_merged_names_only():
    shown = set(merged.offered(PARAMS))
    assert set(merged.MERGED) <= shown
    assert not merged.HIDDEN & shown
    assert merged.HIDDEN <= planner.TOOLS
