"""对话的节奏：开口、停顿、接着说、说完；应一声不算打断，自己的回声不算人说话。"""
import pytest

from cyber_worker.engine.turn_taking import DOUBT, SURE, UNSURE, TurnTaker, backchannel, echo_of, hold_for

STEP = 0.032


def hear(*spans, hold=None):
    """(有没有声音, 秒) 一段段地听，回 [(事, 第几秒)]。"""
    t, at, out = TurnTaker(), 0.0, []
    for loud, sec in spans:
        for _ in range(round(sec / STEP)):
            at += STEP
            if got := t.feed(0.9 if loud else 0.05, STEP):
                out.append((got, round(at, 1)))
                if got == "pause" and hold:
                    t.hold = hold
    return out


def test_one_sentence():
    assert [x for x, _ in hear((1, 1.0), (0, 1.0))] == ["start", "long", "pause", "end"]


def test_a_click_is_not_speech():
    assert hear((1, 0.06), (0, 0.5), (1, 0.06), (0, 0.5)) == []


def test_going_on_after_a_pause_is_the_same_turn():
    assert [x for x, _ in hear((1, 0.4), (0, 0.3), (1, 0.6),
    (0, 1))] == ["start", "pause", "resume", "long", "pause", "end"]


def test_unfinished_words_are_given_more_time():
    end = dict(hear((1, 0.4), (0, 2.5), hold=UNSURE))["end"]
    assert end == pytest.approx(0.4 + UNSURE, abs=0.1)


@pytest.mark.parametrize("text", ["帮我把那个", "我想", "打开微信，然后。", "如果明天下雨的话",
     "嗯", "就是", "给张三发一句，还有"])
def test_hanging_ends_wait(text):
    assert hold_for(text, 0.9) == UNSURE


@pytest.mark.parametrize("text", ["停下来", "明天要下雨吗？", "帮我看看微信有没有新消息。",
     "好累啊。", "一斤等于多少克", "你会？"])
def test_finished_words_do_not(text):
    assert hold_for(text, 0.9) == SURE


@pytest.mark.parametrize("text, finished, wait", [("明天早上七点", 0.9, SURE), ("明天早上七点", 0.1, DOUBT),
                                                  ("今天几号？", 0.1, DOUBT), ("我想", 0.9, UNSURE), ("", 0.9, DOUBT)])
def test_tone_only_adds_time_to_words_that_look_finished(text, finished, wait):
    assert hold_for(text, finished) == wait


@pytest.mark.parametrize("text, just", [("嗯嗯。", True), ("对对对", True), ("好的", True), ("哈哈哈", True),
                                        ("停", False), ("好的停下", False), ("不对", False), ("等一下", False), ("", False)])
def test_backchannel(text, just):
    assert backchannel(text) is just


@pytest.mark.parametrize("heard, mine", [("先别慌千万别硬把人", True), ("先别慌，千万别用把人往起拽", True),
                                         ("那我要叫救护车吗", False),
                                         ("停", False), ("别", False)])
def test_own_voice_is_recognised(heard, mine):
    assert echo_of(heard, "老板，先别慌，千万别硬把人往起拽。") is mine
