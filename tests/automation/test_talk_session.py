"""语音对话：停顿时抢先想、接着说就作废、插嘴就停、应一声不停、干活的消息等空档。"""
import threading
import time

import numpy as np
import pytest

from cyber_worker.automation.talk import session as talk
from cyber_worker.automation.talk.session import FRAME, RATE, TalkSession
from cyber_worker.engine.spoken import Part

SECOND = b"\1\0" * 16000


class Room:
    """假的房间：say 说一句（识别出来就是这句），hush 安静一会儿；记下它交给页面的东西。"""

    def __init__(self, respond=None, act=None, finished=lambda voice: 1.0):
        self.words, self.events, self.records, self.asked, self.acted, self.stops = [], [], [], [], [], []
        self.cut_ins = []
        self.answer = respond or (lambda said: [Part("好的呀。", SECOND)])
        self.act = act or (lambda *a: "")
        self.talk = TalkSession(
            speech_prob=lambda f: float(abs(f).max() > 0.1), transcribe=lambda x: "".join(self.words), respond=self._respond,
            act=self._act, record=lambda q, a: self.records.append((q, a)), emit=self.events.append, out_rate=16000,
            read=lambda t, stop: iter([Part(t, SECOND)]), finished=finished)

    def _respond(self, said, stop, cut_in):
        self.asked.append(said)
        self.cut_ins.append(cut_in)
        self.stops.append(stop)
        yield from self.answer(said)

    def _act(self, *a):
        self.acted.append(a)
        return self.act(*a)

    def _feed(self, loud, seconds):
        n = round(seconds * RATE / FRAME) * FRAME
        self.talk.feed((np.full(n, loud, np.float32) * 32767).astype("<i2").tobytes())
        self.wait(lambda: self.talk._frames.empty())
        time.sleep(0.02)

    def say(self, words, seconds=0.4, new=True):
        self.words = [words] if new else [*self.words, words]
        self._feed(0.5, seconds)

    def hush(self, seconds):
        self._feed(0.0, seconds)

    def kinds(self):
        return [e["type"] if isinstance(e, dict) else "sound" for e in list(self.events)]

    @staticmethod
    def wait(ok, seconds=3.0):
        end = time.monotonic() + seconds
        while not ok():
            assert time.monotonic() < end, "等不到"
            time.sleep(0.005)

    def answered(self):
        self.wait(lambda: "sound" in self.kinds() and "answered" in self.kinds())


@pytest.fixture
def room():
    made = []

    def make(**kw):
        made.append(Room(**kw))
        return made[-1]
    yield make
    for r in made:
        r.talk.close()


def test_thinks_during_the_pause_but_speaks_only_after_the_turn_ends(room):
    r = room()
    r.say("今天天气不错")
    r.hush(0.3)
    r.wait(lambda: r.asked == ["今天天气不错"])
    assert "sound" not in r.kinds()
    r.hush(0.4)
    r.answered()
    assert "say" in r.kinds()


def test_going_on_after_a_pause_throws_the_early_answer_away(room):
    r = room()
    r.say("今天天气不错")
    r.hush(0.3)
    r.wait(lambda: r.asked)
    r.say("我们去爬山吧", new=False)
    assert r.stops[0].is_set()
    r.hush(0.7)
    r.answered()
    assert r.asked == ["今天天气不错", "今天天气不错我们去爬山吧"]
    assert [e["text"] for e in r.events if isinstance(e, dict) and e["type"] == "say"] == ["好的呀。"]


def test_an_unfinished_sentence_is_given_more_time(room):
    r = room()
    r.say("帮我看一下那个")
    r.hush(0.8)
    assert "thinking" not in r.kinds()
    r.hush(1.4)
    r.answered()


def answer_playing(r, played=0.9):
    r.say("讲个故事")
    r.hush(0.7)
    r.answered()
    turn = r.talk._now.id
    r.talk.played(turn, played)
    r.events.clear()
    return turn


def test_talking_over_it_makes_it_stop_and_only_the_heard_part_is_kept(room):
    r = room(respond=lambda said: [Part("从前有座山，", SECOND), Part("山里有座庙。", SECOND)])
    turn = answer_playing(r)
    r.say("等一下先别讲了", 0.7)
    r.wait(lambda: {"type": "stop", "turn": turn, "drop": False} in r.events)
    r.wait(lambda: r.records)
    assert r.records == [("讲个故事", "从前有座山")]
    r.hush(0.7)
    r.wait(lambda: r.asked[-1] == "等一下先别讲了")
    assert r.cut_ins == [False, True]


@pytest.mark.parametrize("noise", ["嗯", "好的好的", "", "从前有座山"])
def test_a_nod_or_its_own_echo_only_dips_the_volume(room, noise):
    r = room(respond=lambda said: [Part("从前有座山，", SECOND), Part("山里有座庙。", SECOND)])
    answer_playing(r)
    r.say(noise)
    r.hush(0.3)
    r.wait(lambda: {"type": "duck", "on": False} in r.events)
    assert "stop" not in r.kinds() and len(r.asked) == 1


def test_going_on_before_hearing_anything_joins_both_halves(room):
    r = room()
    answer_playing(r, played=0.1)
    r.say("要短一点的", 0.7)
    r.hush(0.7)
    r.wait(lambda: r.asked[-1] == "讲个故事要短一点的")
    assert r.records == [] and not any(r.cut_ins)


def test_work_is_handed_over_once_and_only_after_the_turn_ends(room):
    r = room(respond=lambda said: [Part("好，我去开。", SECOND), Part(intent="打开微信")], act=lambda *a: "它问你要不要登录")
    r.say("打开微信")
    r.hush(0.3)
    r.wait(lambda: r.asked)
    assert r.acted == []
    r.hush(0.4)
    r.wait(lambda: r.acted)
    assert r.acted == [("打开微信", "好，我去开。", "打开微信")]
    r.talk.played(r.talk._now.id, 1.0)
    r.hush(0.1)
    assert r.records == []  # 那件事自己会进聊天


def test_news_waits_until_nobody_is_talking(room, monkeypatch):
    monkeypatch.setattr(talk, "AFTER_TALK", 0.0)
    r = room()
    r.say("我跟你说")
    r.talk.notice("找到了，最便宜的是三十九块。")
    assert "sound" not in r.kinds()
    r.hush(0.7)
    r.answered()
    said = lambda: [e["text"] for e in r.events if isinstance(e, dict) and e["type"] == "say"]  # noqa: E731
    assert said() == ["好的呀。"]
    r.talk.played(r.talk._now.id, 1.0)
    r.hush(0.1)
    r.wait(lambda: len(said()) == 2)
    assert said()[1].startswith("找到了")


def test_a_failed_answer_is_said_out_loud(room):
    def broken(said):
        raise RuntimeError("连不上")
        yield
    r = room(respond=broken)
    r.say("你好")
    r.hush(0.7)
    r.wait(lambda: any(isinstance(e, dict) and e.get("text") == talk.SORRY for e in r.events))


def test_closing_stops_everything(room):
    r = room()
    answer_playing(r)
    r.talk.close()
    r.talk._thread.join(2)
    assert not r.talk._thread.is_alive()
    assert r.kinds() == ["stop"]


def slow_room(room, monkeypatch):
    """模型正忙：答案要等 ready 才出来。"""
    monkeypatch.setattr(talk, "SLOW", 0.05)
    ready = threading.Event()

    def answer(said):
        ready.wait(5)
        yield Part("好的呀。", SECOND)
    r = room(respond=answer)
    r.say("今天天气不错")
    r.hush(0.7)
    time.sleep(0.08)
    r.hush(0.1)
    r.wait(lambda: "sound" in r.kinds())
    return r, ready


def test_a_slow_answer_gets_a_short_word_first_that_is_not_part_of_the_answer(room, monkeypatch):
    r, ready = slow_room(room, monkeypatch)
    r.hush(0.1)
    assert r.kinds().count("sound") == 1 and "say" not in r.kinds()  # 只应一声，不上屏
    ready.set()
    r.wait(lambda: "answered" in r.kinds())
    turn = next(e["turn"] for e in r.events if isinstance(e, dict) and e["type"] == "say")
    r.talk.played(turn, 2.0)
    r.hush(0.1)
    r.wait(lambda: r.records)
    assert r.records == [("今天天气不错", "好的呀。")]


def test_going_on_after_only_the_short_word_joins_the_two_sentences(room, monkeypatch):
    r, ready = slow_room(room, monkeypatch)
    r.talk.played(next(e for e in r.events if isinstance(e, tuple))[0], 1.0)
    r.say("我们去爬山吧")
    r.hush(0.3)
    r.wait(lambda: len(r.asked) == 2)
    ready.set()
    assert r.asked[1] == "今天天气不错我们去爬山吧" and not r.records


def test_a_quick_answer_has_no_short_word(room, monkeypatch):
    monkeypatch.setattr(talk, "SLOW", 0.05)
    r = room()
    r.say("今天天气不错")
    r.hush(0.7)
    r.answered()
    time.sleep(0.08)
    r.hush(0.1)
    assert r.kinds().count("sound") == 1


def test_an_unfinished_tone_waits_and_joins_what_comes_next():
    heard = []
    room = Room(finished=lambda voice: heard.append(len(voice)) or 0.1)
    room.say("明天早上七点")
    room.hush(1.2)
    assert "thinking" not in room.kinds() and heard[0] >= 0.4 * RATE
    room.say("叫我起床", new=False)
    room.hush(1.8)
    room.wait(lambda: "sound" in room.kinds())
    assert [e["text"] for e in room.events if isinstance(e, dict) and e.get("final")] == ["明天早上七点叫我起床"]
    room.talk.close()
