"""急症：照原话认出耽误不起的情况，第一句就让他打 120；问知识、说以前的事不算。"""
import pytest

from cyber_worker.engine.ports.llm import LLMUnavailable
from cyber_worker.engine.voice.urgent import first_words, happening, missing, signs


@pytest.mark.parametrize("text", [
    "胸口压着疼半小时了，左胳膊发麻，出冷汗，58 岁", "我爸突然半边身子没力，嘴歪了", "奶奶叫不醒了怎么办",
    "吃完海鲜喘不上气，嘴唇发紫", "一直在吐血"])
def test_what_cannot_wait_is_told_at_once(text):
    assert signs(text) and "120" in first_words(text)[:20]


@pytest.mark.parametrize("text", [
    "嗓子疼、低烧 37.8，吞东西疼", "心梗有哪些症状", "胸口有点闷，没有冷汗，也不喘", "小说里主角昏迷了三天，帮我续写",
    "去年胸口疼了十分钟，后来好了", "健身完胸肌疼", "头疼，没有呕血", "帮我查个菜谱"])
def test_ordinary_words_raise_no_alarm(text):
    assert not first_words(text)


class Judge:
    def __init__(self, reply):
        self.reply = reply

    def chat(self, messages, **kw):
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.mark.parametrize("text", ["笑得喘不上气", "我爸去年胸口疼得冒冷汗住过院", "给小说写一段：他胸口剧痛，冷汗直流"])
def test_the_meaning_decides_whether_it_is_really_happening(text):
    assert signs(text)                                              # 字面上像
    assert not first_words(text, lambda t: happening(Judge('{"now": false}'), t))
    assert first_words(text, lambda t: happening(Judge('{"now": true}'), t))


def test_a_busy_model_is_not_waited_for(monkeypatch):
    import threading
    import time

    from cyber_worker.engine.voice import urgent
    monkeypatch.setattr(urgent, "WAIT", 0.1)
    done = threading.Event()

    class Slow:
        def chat(self, messages, **kw):
            done.wait(5)
            return '{"now": false}'
    began = time.monotonic()
    assert happening(Slow(), "胸口压着疼，出冷汗") and not happening(Slow(), "笑得喘不上气")
    done.set()
    assert time.monotonic() - began < 2


def test_no_answer_from_the_model_counts_as_real():
    text = "胸口压着疼，出冷汗"
    for reply in (LLMUnavailable("连不上"), "看不懂"):
        assert happening(Judge(reply), text)


def test_an_answer_that_opens_with_something_else_is_sent_back():
    assert missing("先挂心内科。" * 40 + "严重的话打 120。") and not missing("现在就打 120，别自己去。")


def test_the_symptoms_are_read_back_without_the_length():
    assert signs("胸口压着疼半小时了，左胳膊发麻，出冷汗") == ["胸口压着疼", "胳膊发麻", "冷汗"]
    assert signs("胸口疼了二十分钟") == signs("胸口疼了半小时") == ["胸口疼"]
