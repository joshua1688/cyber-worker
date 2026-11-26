"""各组工具的规矩登记表（engine/planner/tools/<组>.py）：名字都对得上真工具，在画面上动手的工具都有规矩。"""

from cyber_worker.engine.planner import STEP_TOOLS, TOOLS
from cyber_worker.engine.planner.checks import FORM, RULES


def test_registered_names_are_real_tools():
    assert set(RULES) <= TOOLS
    assert set(FORM) <= TOOLS


def test_every_screen_tool_has_a_rule():
    assert set(RULES) >= STEP_TOOLS
