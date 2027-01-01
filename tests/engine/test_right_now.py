"""等不了的事：查资料之前先说现在就该做的那一步。"""
import pytest

from cyber_worker.engine.ports.llm import LLMError
from cyber_worker.engine.right_now import first_step
from cyber_worker.engine.voice.deliverable import reworks


class Model:
    def __init__(self, answer):
        self.answer = answer

    def chat(self, messages, **kw):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.mark.parametrize("answer, step", [
    ("「立刻用流动冷水冲。」", "立刻用流动冷水冲。"),
    ("不急", ""),
    ("", ""),
    ("手刚被烫了，怎么办？", ""),        # 照抄问题
    ("先冲水\n再脱衣服", ""),
    ("冲" * 80, ""),
    (LLMError("断了"), ""),
])
def test_only_one_short_step_is_passed_on(answer, step):
    assert first_step(Model(answer), "手刚被烫了怎么办") == step


@pytest.mark.parametrize("text, yes", [
    ("把这句话改短点：由于最近天气比较寒冷", True),
    ("翻译成英文：明天的会改到下午三点", True),
    ("改得客气点:\n你这个表格又填错了", True),
    ("方案改一下：活动时间改成一月五日", False),  # 冒号后面是要求，不是原话
    ("帮我想想：周末去哪玩比较好", False),
    ("这段翻译得怎么样", False),
    ("方案改了三遍还是不行，烦死了", False),
])
def test_text_handed_over_to_be_reworked(text, yes):
    assert reworks(text) is yes
