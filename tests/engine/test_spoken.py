"""语音对话的一轮：边写边切句、说和办分开、打断以后没有下文。"""
import threading

import pytest

from cyber_worker.engine.ports.llm import LLMUnavailable, text_reader
from cyber_worker.engine.spoken import Clauses, Script, reply


class Writer:
    """一个字一个字写出来的模型；wait 里的字写之前先等一下。"""

    def __init__(self, text, streams=True, before=None, owed="否"):
        self.text, self.streams, self.before, self.owed = text, streams, before or {}, owed
        self.asked = []

    def chat(self, messages, **_):
        if _.get("max_tokens"):  # 答完再核对的那一问
            if isinstance(self.owed, Exception):
                raise self.owed
            return self.owed
        self.asked = messages
        for i, c in enumerate(self.text):
            if i in self.before:
                self.before[i]()
            if self.streams:
                text_reader()(c)
        return self.text


def said(llm, **more):
    return [(p.text, p.intent) for p in reply(llm, lambda t: [t.encode()], "原话", threading.Event(), **more)]


def cut(text):
    c = Clauses()
    return [x for ch in text for x in c.feed(ch)] + c.close()


@pytest.mark.parametrize("text, want", [
    ("猫好。猫不用遛，适合你。", ["猫好。", "猫不用遛，适合你。"]),
    ("老板，辛苦一天了，早点睡吧。", ["老板，辛苦一天了，", "早点睡吧。"]),
    ("一共是1,200块，不贵。", ["一共是1,200块，", "不贵。"]),
    ("他说「走吧。」然后就走了", ["他说「走吧。」", "然后就走了"]),
    ("太好了！！真的", ["太好了！！", "真的"]),
])
def test_cuts_into_speakable_clauses(text, want):
    assert cut(text) == want


def test_first_clause_is_spoken_before_the_model_finishes():
    first = threading.Event()
    llm = Writer("说|今天挺好的。你呢？", before={9: lambda: first.wait(5)})
    parts = reply(llm, lambda t: [t.encode()], "你好", threading.Event())
    assert next(parts).text == "今天挺好的。"  # 后面的还没写，这句已经给了
    first.set()
    assert [p.text for p in parts] == ["你呢？"]


def test_work_is_acknowledged_then_handed_over():
    assert said(Writer("办|好，我去看看|打开微信看有没有新消息")) == [("好，我去看看", ""), ("", "打开微信看有没有新消息")]


@pytest.mark.parametrize("text", ["办|好，这就去", "好的，我这就去打开"])
def test_missing_parts_fall_back_to_the_words_heard(text):
    assert said(Writer(text))[-1] == ("", "原话")


def test_unmarked_words_are_not_spoken():
    assert said(Writer("好的，我这就去打开")) == [("", "原话")]


def test_claiming_work_with_nothing_running_really_does_it():
    assert said(Writer("说|已经帮你打开了。"))[-1] == ("", "原话")
    assert said(Writer("说|已经帮你打开了。"), busy="打开微信") == [("已经帮你打开了。", "")]


def test_agreeing_only_in_words_is_handed_over():
    assert said(Writer("说|好，不找了。", owed="是"), busy="找充电器") == [("好，不找了。", ""), ("", "原话")]


def test_check_that_fails_leaves_the_answer_alone():
    assert said(Writer("说|好。", owed=LLMUnavailable("没开"))) == [("好。", "")]


def test_service_without_streaming_still_answers():
    assert said(Writer("说|好。行。", streams=False)) == [("好。", ""), ("行。", "")]


def test_interrupted_reply_goes_quiet():
    stop, made = threading.Event(), []
    parts = reply(Writer("说|第一句话。第二句话。第三句话。"), lambda t: made.append(t) or [], "嗯", stop)
    next(parts)
    stop.set()
    assert list(parts) == [] and len(made) == 1


def test_model_failure_is_raised():
    def down():
        raise LLMUnavailable("没开")
    with pytest.raises(LLMUnavailable):
        said(Writer("说", before={0: down}))


def test_vertical_bar_in_full_width():
    s = Script("x")
    s.feed("办｜好｜去做")
    s.close(False)
    assert s.intent == "去做"


def test_changing_facts_stay_out_of_the_fixed_prompt():
    llm = Writer("说|好。")
    said(llm, busy="刷视频", history=(("在吗", "在"),), persona="爱开玩笑")
    system, user = llm.asked
    assert "爱开玩笑" in system.content and "刷视频" not in system.content
    assert "刷视频" in user.content and "在吗" in user.content


def test_one_clause_is_handed_out_piece_by_piece():
    got = list(reply(Writer("说|今天挺好的。"), lambda t: iter([b"a", b"b"]), "嗯", threading.Event()))
    assert [(p.text, p.sound) for p in got] == [("今天挺好的。", b"a"), ("", b"b")]


def test_words_are_shown_even_when_nothing_is_spoken():
    got = list(reply(Writer("说|今天挺好的。"), lambda t: [], "嗯", threading.Event()))
    assert [(p.text, p.sound) for p in got] == [("今天挺好的。", b"")]
