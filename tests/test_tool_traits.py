"""每个工具都在能力表里写明了自己（漏写的新工具会按保守默认值跑，这里先拦下）。"""

from cyber_worker.automation.agent import registry
from cyber_worker.automation.agent.loop import OFF_SCREEN
from cyber_worker.engine import planner
from cyber_worker.engine.planner.tools import traits


def test_every_tool_declares_traits():
    offered = planner.TOOLS | {"use_skill"}
    assert offered == set(traits.TRAITS), "能力表和工具清单对不上：新工具在 engine/planner/tools/traits.py 写一行"
    assert set(registry.TOOLS) <= set(traits.TRAITS)


def test_derived_lists_follow_the_table():
    assert planner.STEP_TOOLS | {"click_look", "screenshot"} >= planner.BATCH_TOOLS  # 看画面当场定的：能连着做、不进工作流
    assert traits.having(screen=False) == OFF_SCREEN
    assert {"wait_agent", "job_kill", "ask_user"} == planner.JOB_TOOLS
    assert not traits.of("click_look").replayable and not traits.of("stroke").replayable
    assert traits.of("没有这个工具") == traits.DEFAULT
