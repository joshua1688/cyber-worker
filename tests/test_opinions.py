"""转述的好评差评：原文里没人说过的去掉，写明没查到。"""
import json

from cyber_worker.engine.cite import Sources
from cyber_worker.engine.voice import opinions

ANSWER = """## 成分
- 烟酰胺：提亮[1]

## 真实评价

**好评**：
- 吸收快、不油腻[1]

**差评**：
- 老用户说新版比旧版刺激
- 抗老效果有限

## 价格
- 30ml：176 元[2]"""


class _LLM:
    def __init__(self, made_up):
        self.made_up, self.asked = made_up, []

    def chat(self, messages, **_kw):
        self.asked.append(messages)
        return json.dumps({"made_up": self.made_up}, ensure_ascii=False)


def _sources():
    s = Sources()
    s.add("评测", "https://a.example.com", "甲说：用了两周，吸收很快，一点不油。")
    return s


def test_only_lines_about_what_people_said_are_looked_at():
    lines = ANSWER.split("\n")
    assert [lines[i] for i in opinions.reported(ANSWER)] == [
        "- 吸收快、不油腻[1]", "- 老用户说新版比旧版刺激", "- 抗老效果有限"]
    assert opinions.reported("- 价格 99 元\n- 差评：没查到") == []


def test_opinions_nobody_gave_are_dropped_and_said_so():
    llm = _LLM(["老用户说新版比旧版刺激", "抗老效果有限"])
    got = opinions.checked(llm, ANSWER, _sources())
    assert "刺激" not in got and "抗老效果有限" not in got and got.count(opinions.NOBODY) == 1
    assert "吸收快、不油腻[1]" in got and "176 元[2]" in got and "甲说" in llm.asked[0][1].content


def test_answers_without_opinions_cost_nothing_and_prose_gets_a_note():
    llm = _LLM([])
    assert opinions.checked(llm, "明天有雨，带伞。", _sources()) == "明天有雨，带伞。" and not llm.asked
    told = opinions.checked(_LLM(["有人说一周就坏了"]), "买它没错，不过有人说一周就坏了。", _sources())
    assert "没查到谁这么说过" in told
