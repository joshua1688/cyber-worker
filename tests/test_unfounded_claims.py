"""没有依据的说法：替用户添的经历、打包票、没来源的比较、安错对象的数。"""
import re
from pathlib import Path

import pytest

from cyber_worker.engine import cite, touch_up
from cyber_worker.engine.evidence import Fact
from cyber_worker.engine.voice.deliverable import as_told, invented_experience

ASKED = "帮我改简历，不许编：运营专员，负责店铺日常运营；协助做活动。想投运营主管"
WRITTEN = """主管要的是能带人的，「协助」两个字扣分。

改好的版本：
- 独立负责【问：几家店】的日常运营，包括商品上下架、库存同步
- 协助做活动，【问：你管哪块】
- 能带人、能扛指标

你现在缺的是「主导」过什么。"""


def test_experience_the_user_never_told_becomes_a_question():
    found = invented_experience(ASKED, WRITTEN)
    assert found[0] == "独立负责" and any("库存同步" in x for x in found)
    assert any("带人" in x for x in found)
    settled = as_told(ASKED, WRITTEN)
    assert "【问：「独立负责」是真的吗？不是就删】" in settled and "协助做活动，" in settled
    assert settled.endswith("你现在缺的是「主导」过什么。")
    assert settled.startswith("主管要的是能带人的") and not invented_experience(ASKED, settled)


@pytest.mark.parametrize("text", ["写一条广告文案：新出的吸尘器", "给客户写封信，说货到了"])
def test_other_writing_is_left_alone(text):
    assert not invented_experience(text, "独立风道，吸力大幅提升") and as_told(text, "吸力大幅提升") == "吸力大幅提升"


def test_what_the_user_did_say_is_kept():
    told = "写周报：我独立完成了登录页，带人做了测试"
    assert not invented_experience(told, "- 独立完成登录页\n- 带人做测试")


def sources():
    s = cite.Sources()
    s.add("评测", "https://a.example/1", "成分有虾青素、Lipochroman-6、麦角硫因（EGT-pro）。甲水乳 70% 的人认可。")
    return s


FACTS = [Fact("甲精华", "含虾青素", 1), Fact("甲水乳", "70%认可", 1)]


def why(answer, said="查查甲精华值不值得买"):
    return [d.why for d in touch_up.doubts(answer, sources(), said, facts=FACTS)]


def test_a_figure_about_another_thing_is_caught_even_in_a_heading():
    assert why("## 评价\n\n**好评（约70%用户认可）：**\n- 清爽") == [touch_up.MOVED.format("甲水乳")]
    assert why("- 甲水乳有 70% 的人认可[1]。") == []
    got = touch_up.repair(None, "**好评（约70%用户认可）：**\n- 清爽", sources(), "查查甲精华", facts=FACTS)
    assert "来源里讲的是「甲水乳」" in got.answer


def test_two_listed_names_are_not_written_as_one():
    assert "分开写" in why("- 虾青素（Lipochroman-6）：抗氧化[1]。")[0]
    assert why("- 麦角硫因（EGT-pro）：抗氧化[1]。") == []


def test_promises_and_rates_need_a_source():
    assert "打包票" in why("这个分数稳上。")[0] and why("这个分数不一定能上。") == []
    assert "没有来源" in why("这条路的录取率比那条高。")[0]
    assert why("这条路的录取率比那条高[1]。") == []
    assert why("这个分数稳上。", "这个分数稳上吗") == []


def test_every_place_that_loads_the_model_runtime_turns_its_telemetry_off():
    root = Path(__file__).parents[1] / "src"
    for f in root.rglob("*.py"):
        code = f.read_text(encoding="utf-8")
        assert len(re.findall(r"import onnxruntime", code)) == code.count("ort.disable_telemetry_events()"), f
