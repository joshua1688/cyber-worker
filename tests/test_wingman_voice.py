"""代聊：语音听成字再回、听过的不重复听、没听成不猜；正聊得来时看得勤、回得快。"""
import datetime

import pytest
from test_wingman import SPEC, T0, WARM, Answers, Clock, book

from cyber_worker.engine import wingman
from cyber_worker.engine.monitor import LIVELY_GAP, MIN_GAP, MonitorLoop, align
from cyber_worker.engine.ports.monitor import MonitorRun, Piece, Reading, VoiceUnheard
from cyber_worker.engine.tone.generator import Draft, Persona
from cyber_worker.engine.workflow.reply import ReplyDrafter
from cyber_worker.studio.wiring.voice import RETRIES, Ears
from cyber_worker.studio.wiring.wingman import coach

VOICE5, VOICE6 = "[语音 5 秒]", "[语音 6 秒]"


def run_of(*lines, new=1):
    pieces = [Piece("text", text, who) for who, text in lines]
    return MonitorRun("t", True, new=pieces[-new:], screen=pieces)


def drafter(hear):
    b, added = book(), []
    b.start("小林", monitor="和小林聊天")
    d = ReplyDrafter(lambda: Answers(*[WARM] * 5), lambda: Persona(name="我"), lambda **kw: added.append(kw) or len(added),
                     draft=lambda llm, p, item, edits: Draft(True, "好", item.said, ""),
                     coach=coach(b, lambda e: None), hear=hear)
    return d, added


def test_replies_to_what_the_voice_said_and_hears_it_once():
    asked = []
    d, added = drafter(lambda spec, lengths, who: asked.append((lengths, who)) or ["周六有空吗", ""][:len(lengths)])
    d.handle(SPEC, run_of(("我", "在呢"), ("小林", VOICE5), ("小林", "怎么不说话")))
    assert asked == [((5,), "小林")] and added[0]["said"] == "[语音] 周六有空吗\n怎么不说话"
    d.handle(SPEC, run_of(("我", "在呢"), ("小林", VOICE5), ("小林", "怎么不说话"), ("小林", VOICE6)))
    assert asked[1:] == [((6,), "小林")]
    assert added[1]["said"].startswith("[语音] 周六有空吗")


def test_same_length_later_is_a_different_voice():
    said = iter([["第一条"], ["第二条"]])
    d, added = drafter(lambda spec, lengths, who: next(said))
    d.handle(SPEC, run_of(("我", "早"), ("小林", VOICE5)))
    d.handle(SPEC, run_of(("我", "早"), ("小林", VOICE5), ("我", "哈哈"), ("小林", VOICE5)))
    assert [a["said"] for a in added] == ["[语音] 第一条", "[语音] 第二条"]


def test_unheard_voice_is_never_guessed():
    def no(spec, lengths, who):
        raise VoiceUnheard("没听到声音")
    d, added = drafter(no)
    d.handle(SPEC, run_of(("我", "早"), ("小林", VOICE5)))
    assert added == []
    d.handle(SPEC, run_of(("我", "早"), ("小林", VOICE5), ("小林", "你听了吗")))
    assert added[0]["said"] == VOICE5 + "\n你听了吗"


def test_other_peoples_voice_is_left_alone():
    d, added = drafter(lambda *a: pytest.fail("不该点开"))
    d.handle(SPEC, MonitorRun("t", True, new=[Piece("text", VOICE5, "甲"), Piece("text", VOICE6, "乙")],
                              screen=[Piece("text", VOICE5, "甲"), Piece("text", VOICE6, "乙")]))
    assert added == []


def test_new_voice_of_the_same_length_counts_as_new():
    old = align(None, Reading(True, pieces=[Piece("text", VOICE5, "小林"), Piece("text", "哈哈哈哈哈哈", "我")]), "t").tail
    got = align(old, Reading(True, pieces=[Piece("text", "哈哈哈哈哈哈", "我"), Piece("text", VOICE5, "小林")]), "t")
    assert [p.text for p in got.new] == [VOICE5]


def lively_person(gaps=(1, 0.5, 2), trend="热"):
    clock = Clock()
    b = book(clock)
    b.start("小林", monitor="和小林聊天")
    for g in gaps:
        b.sent("小林")
        clock.t += datetime.timedelta(minutes=g)
        b.heard("小林")
    b.judged("小林", wingman.Assessment(2, "x", wingman.TRENDS[trend], "接住", "y"))
    return b.get("小林"), clock.t


def test_keeps_going_while_the_talk_is_lively():
    p, now = lively_person()
    assert wingman.lively(p, now) and wingman.wait_minutes(p, now) == wingman.LIVELY_WAIT
    later = now + datetime.timedelta(minutes=wingman.LIVELY_FOR + 1)
    assert not wingman.lively(p, later) and wingman.wait_minutes(p, later) == 1.0


@pytest.mark.parametrize("kw", [{"gaps": (20, 25, 18)}, {"trend": "冷"}, {"gaps": ()}])
def test_not_lively_when_slow_cooling_or_unknown(kw):
    p, now = lively_person(**kw)
    assert not wingman.lively(p, now)


def test_wrapping_up_says_so_naturally():
    said = wingman.aim(wingman.Assessment(1, "x", 0, "收住", "她要睡了"))
    assert "自然交代一句" in said and "别编借口" in said


class Watch:
    def __init__(self):
        self.heard, self.why = [], ""

    def signal_changed(self, m):
        return True

    def blocked(self, m):
        return self.why

    def hear(self, m, lengths, aloud):
        self.heard.append(aloud)
        return ["好"]

    def settle(self, m):
        pass


class Store:
    def last(self, key):
        return MonitorRun(T0.isoformat(), True)


def test_looks_more_often_while_lively():
    loop = MonitorLoop(Watch(), Store())
    assert not loop.due(SPEC, T0 + LIVELY_GAP) and loop.due(SPEC, T0 + MIN_GAP)
    loop.lively = lambda m: True
    assert loop.due(SPEC, T0 + LIVELY_GAP)


class Live:
    def __init__(self):
        self.asked = []

    def ask_aside(self, key, question, options, on_pick):
        self.asked.append((key, on_pick))


def ears(need):
    b, live, again, started = book(), Live(), [], []
    b.start("小林", monitor="和小林聊天")

    class Loop:
        def hear(self, spec, lengths, aloud):
            if need == "aloud" and aloud:
                return ["好"]
            raise VoiceUnheard("x", need)
    shelf = type("Shelf", (), {"start": lambda self, keys: started.append(keys)})()
    return Ears(Loop(), b, live, shelf, again.append), b, live, again, started


def test_asks_before_playing_aloud_on_the_computer():
    e, b, live, again, _ = ears("aloud")
    with pytest.raises(VoiceUnheard):
        e.hear(SPEC, (5,), "小林")
    live.asked[0][1](0)
    assert b.get("小林").aloud and again == [SPEC.key] and e.hear(SPEC, (5,), "小林") == ["好"]


def test_a_refusal_is_not_asked_again():
    e, _b, live, _, started = ears("model")
    for _ in range(2):
        with pytest.raises(VoiceUnheard):
            e.hear(SPEC, (5,), "小林")
        live.asked[0][1](1)
    assert len(live.asked) == 1 and not started


def test_a_passing_failure_is_retried_a_few_times():
    e, _, live, again, _ = ears("")
    for _ in range(RETRIES + 3):
        with pytest.raises(VoiceUnheard):
            e.hear(SPEC, (5,), "小林")
    assert len(again) == RETRIES and not live.asked
