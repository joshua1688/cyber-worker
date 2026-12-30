"""工作流的一步写成一句话。"""
import pytest

from cyber_worker.automation.schema import Click, End, Hover, Key, Read, Scroll, TextTarget, TypeText, Wait
from cyber_worker.automation.step_label import step_label

TEXT = {"locate": "text", "text_target": TextTarget(text="{who}")}


@pytest.mark.parametrize(("step", "said"), [
    (Click(id="s", x=1, y=1), "点一下"), (Click(id="s", x=1, y=1, **TEXT), "点「张三」"),
    (Click(id="s", x=1, y=1, count=2, **TEXT), "双击「张三」"),
    (Click(id="s", x=1, y=1, button="right"), "右键点一下"),
    (Click(id="s", x=1, y=1, note="打开设置"), "打开设置"),
    (Hover(id="s", x=1, y=1, **TEXT), "把鼠标停在「张三」上"),
    (TypeText(id="s", text="早\n" + "好" * 40), "输入「早 " + "好" * 28 + "…」"),
    (Key(id="s", combo="cmd+v", times=2), "按 ⌘ + V，2 下"),
    (Scroll(id="s", dy=-3), "往上滚动"), (Wait(id="s", seconds=2), "等 2 秒"), (End(id="s"), "结束"),
    (Read(id="s", x=0, y=0, w=1, h=1), "看有没有新内容"),
])
def test_label(step, said):
    assert step_label(step, lambda t: t.replace("{who}", "张三")) == said
