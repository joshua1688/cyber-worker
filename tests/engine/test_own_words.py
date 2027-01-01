"""贴几句自己说过的话：模型挑的选项要带原话，程序核对；太慢就不等。"""
import json
import time

from cyber_worker.engine.own_words import Question, Seen, check, read
from cyber_worker.engine.ports.llm import cancel_event

QS = [Question("sleep", "几点睡？", ("早：到点睡", "夜 猫子：天亮才睡")),
      Question("temper", "改方案？", ("反骨", "嫌烦", "温和"))]
LIKES = ["游戏", "读书"]
TEXT = "我可没空早起，\n昨晚打本到三点。"


def test_only_choices_backed_by_their_own_words_count():
    raw = {"picks": [{"id": "sleep", "from": "昨晚打本到三点", "pick": "夜 猫子"},
                     {"id": "temper", "from": "气死我了", "pick": "反骨"},
                     {"id": "temper", "from": "没空早起", "pick": "没有这项"},
                     {"id": "nope", "from": "没空早起", "pick": "早"}, "x"],
           "likes": [{"name": "游戏", "from": "打本到三点"}, {"name": "滑雪", "from": "昨晚"},
                     {"name": "读书", "from": ""}], "child": ""}
    assert check(raw, TEXT, QS, LIKES) == Seen({"sleep": 1}, ("游戏",), False)
    same = [{"id": q, "from": "昨晚打本到三点", "pick": p} for q, p in (("sleep", "早"), ("temper", "温和"), ("sleep", "早"))]
    assert check({"picks": same}, TEXT, QS, LIKES) == Seen()  # 一句话答遍所有题：硬凑的
    assert check({"picks": None, "likes": 3, "child": "我儿子"}, TEXT, QS, LIKES) == Seen()
    assert check({"child": "接儿子"}, "下班去接儿子", QS, LIKES).child


class Model:
    def __init__(self, answer, slow=False):
        self.answer, self.slow = answer, slow

    def chat(self, messages, **kw):
        self.messages = messages
        while self.slow and not cancel_event().is_set():
            time.sleep(0.005)
        return self.answer


def test_the_model_sees_the_choices_and_a_slow_one_is_not_waited_for():
    good = json.dumps({"picks": [{"id": "sleep", "from": "没空早起", "pick": "夜猫子：天亮才睡"}],
                       "likes": [], "child": ""}, ensure_ascii=False)
    llm = Model(good)
    assert read(llm, TEXT, QS, LIKES) == Seen({"sleep": 1})
    assert "- 夜 猫子：天亮才睡" in llm.messages[1].content and "没空早起" in llm.messages[1].content
    assert read(Model("看不懂"), TEXT, QS, LIKES) is None
    assert read(Model(good, slow=True), TEXT, QS, LIKES, seconds=0.05) is None
