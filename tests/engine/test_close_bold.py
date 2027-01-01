"""落单的加粗记号去掉，成对的、代码里的不动。"""
import pytest

from cyber_worker.engine.markup import close_bold


@pytest.mark.parametrize(("text", "clean"), [
    ("**先停食，盯着看。\n**以后**", "先停食，盯着看。\n**以后**"),
    ("「约 **57…」没查到出处", "「约 57…」没查到出处"),
    ("**甲**和**乙", "**甲**和乙"),
    ("**甲**\n- **乙**：丙", "**甲**\n- **乙**：丙"),
    ("算 `a ** b`，用 *** 分隔", "算 `a ** b`，用 *** 分隔"),
    ("```\nx = 2 ** 3\n```", "```\nx = 2 ** 3\n```")])
def test_only_a_lone_bold_mark_is_dropped(text, clean):
    assert close_bold(text) == clean
