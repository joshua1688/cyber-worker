import pytest

import cyber_worker.flow.live  # noqa: F401  登记各组工具
from cyber_worker.engine import planner
from cyber_worker.flow.agent import registry


def test_every_registered_tool_is_one_the_planner_knows():
    assert registry.TOOLS
    unknown = sorted(set(registry.TOOLS) - planner.TOOLS)
    assert not unknown, f"注册了 planner 不认识的工具：{unknown}"


def test_a_tool_cannot_be_registered_twice():
    with pytest.raises(ValueError):
        registry.tool("zoom")(lambda rt, c: None)
