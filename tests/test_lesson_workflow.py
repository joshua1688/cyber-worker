"""经验怎么验、怎么升级、拿不准怎么问：复盘按每一条记对错；升级到大类由模型判断，拿不准在聊天里问一句。"""

import json
from types import SimpleNamespace as NS

from cyber_worker.automation.live import LiveRunner
from cyber_worker.engine.lesson_review import review, run_lines
from cyber_worker.engine.lessons import LessonBook
from cyber_worker.engine.memory import InMemoryStore


class Script:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []
        self.model = "m"

    def chat(self, messages, **kw):
        self.asked.append(messages)
        return json.dumps(self.answers.pop(0), ensure_ascii=False)


def test_an_aside_question_waits_for_a_pick_then_does_it():
    live = LiveRunner(None, sleep=lambda s: None)
    live._quiet = 0
    live._background = lambda name, fn, *a: fn(*a)  # 测试里不等空闲
    shown, picked = [], []
    live.on_aside = shown.append
    live.ask_aside("k", "要不要以后都这么做？", [{"title": "都这么做"}, {"title": "不用"}],
                   lambda i: picked.append(i) or "好")
    assert shown and shown[0]["options"][1]["title"] == "不用"
    assert live._transcript[-1]["kind"] == "aside"
    assert not live._answer_aside("今天天气怎么样")  # 别的话不当回答
    assert live._answer_aside("2") and picked == [1] and live._transcript[-2].get("picked") == 1
    assert live._aside_open is None and not live._answer_aside("1")


def test_review_merges_keeps_counts_and_says_what_it_dropped():
    lessons = [{"situation": "滑块弹回", "action": "换个说法再拖", "confirmed": 2, "runs": [True]},
               {"situation": "滑块松手弹回原位", "action": "换个说法", "confirmed": 1},
               {"situation": "指针要正对数字", "action": "拖到数字上", "confirmed": 3}]
    llm = Script({"keep": [{"from": [1, 2], "situation": "滑块松手弹回", "action": "看清缺口再拖"}],
                  "new": [{"situation": "同一步一再失败", "action": "换办法"}], "dropped": [{"n": 3, "why": "时针在两数之间"}]})
    out, dropped = review(llm, "闯关", lessons, [{"text": "过关", "status": "done", "sec": 30, "asks": [
        {"think": 3, "thought": "拖滑块", "did": ["拖动 滑块"], "failed": True}]}])
    assert out[0]["confirmed"] == 3 and out[0]["runs"] == [True] and out[1]["trial"]
    assert dropped == [{"situation": "指针要正对数字", "why": "时针在两数之间"}]
    assert "（没成）" in llm.asked[0][1].content


def test_run_lines_keep_failures_and_slow_steps_of_a_long_run():
    asks = [{"think": 1, "thought": f"第{i}步", "did": ["点"], "failed": i == 70} for i in range(100)]
    lines = run_lines({"text": "x", "status": "done", "sec": 9, "asks": asks})
    assert len(lines) < 10 and any("第70步" in x and "（没成）" in x for x in lines)


def test_a_given_lesson_counts_only_when_reflection_says_it_helped(tmp_path):
    from cyber_worker.studio.wiring.lessons import lesson_hooks
    book = LessonBook(InMemoryStore())
    book.add("QQ", [{"situation": "群名截断", "action": "看标题"}, {"situation": "发送没提示", "action": "照实说"}])
    llm = Script({"lessons": [], "misled": [], "helped": [1]})
    app = NS(llm=llm, lesson_store=book.store, proposal_store=InMemoryStore(),
             config=NS(assistant=NS(learn=True), paths=NS(user_data=tmp_path)))
    skills = NS(layers=lambda *a, **k: NS(entries=[]), title_of=lambda k: k)
    api_state = {"given": {"发消息": {"QQ": {"群名截断", "发送没提示"}}}}
    lessons, used = lesson_hooks(app, skills, api_state)
    used({"text": "发消息", "status": "done"})
    lessons("发消息", ["打开 QQ", "点 发送"])
    state = {x["situation"]: (x.get("trial"), x.get("runs")) for x in book.items("QQ")}
    assert state == {"群名截断": (None, [True]), "发送没提示": (True, None)}  # 没帮上的不记一次对


def test_an_unsure_shared_lesson_is_asked_in_the_chat_and_kept_when_you_say_so(tmp_path):
    from cyber_worker.studio.wiring.lessons import lesson_hooks
    book = LessonBook(InMemoryStore())
    for p in ("QQ", "微信", "飞书"):
        book.add(p, [{"situation": "发送成功后没有提示", "action": "按一次就照实说"}])
        book.outcome(p, {"发送成功后没有提示"}, True)
    llm = Script({"verdict": "unsure", "situation": "发送后没有提示", "action": "按一次就照实说"})
    app = NS(llm=llm, lesson_store=book.store, proposal_store=InMemoryStore(),
             config=NS(assistant=NS(learn=True), paths=NS(user_data=tmp_path)))
    group = NS(entries=[NS(key="social-chat", group=True, lesson_fields=())])
    skills = NS(layers=lambda *a, **k: group, title_of=lambda k: "聊天软件")
    asked = []
    live = NS(ask_aside=lambda key, q, opts, on_pick: asked.append((q, opts, on_pick)))
    lessons, _ = lesson_hooks(app, skills, {"live": live})
    lessons("发消息", ["打开 QQ", "点 发送"])  # 一路顺利、没给经验：不复盘，但照样看能不能升级
    assert len(asked) == 1 and "聊天软件" in asked[0][0]
    assert asked[0][2](0).startswith("好")
    assert book.items("@social-chat")[0]["situation"] == "发送后没有提示"
    lessons("发消息", ["打开 QQ"])  # 判断过的不再问
    assert len(asked) == 1
