"""它主动找你说话：记进最近的对话、手上有活不说、你没回不再说、你不在电脑前只在聊天软件里说。"""
import time

from live_fakes import D, FakeDisplay, FakeDriver, FakeLibrary, FakeTarget, wait_end

from cyber_worker.flow.live import LiveRunner


def test_reach_out_is_remembered_and_never_interrupts_work():
    """它主动开口：说了记进最近的对话（你接着回它听得懂）；手上有活时不开口。"""
    heard = []
    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, FakeDriver()), plan=lambda *a, **k: D("finish", result="好"),
                   reach=lambda why, history, persona: heard.append((why, history)) or "早呀，今天忙不忙？",
                   chat=lambda text, history, persona: heard.append(("chat", history)) or "还行")
    assert r.reach("morning") == "早呀，今天忙不忙？"
    r.say("还行吧")
    wait_end(r)
    assert heard[-1] == ("chat", (("", "早呀，今天忙不忙？"),))
    assert [e["kind"] for e in r.transcript()] == ["reach", "run"]  # 聊天窗重画时它主动说的那句也在，按先后
    r._run.status = "running"
    assert r.reach("care") is None and len(heard) == 2
    assert LiveRunner(None).reach("morning") is None  # 没接模型：不说


def test_reach_waits_for_your_reply_from_anywhere_and_only_speaks_away_when_you_last_spoke_in_a_chat_app():
    events = []
    r = LiveRunner(None, FakeLibrary(), reach=lambda why, history, persona: "早呀")
    r.notify = lambda kind, payload: events.append((kind, payload))
    assert r.reach("morning", away=True) is None  # 页面没人看、你也没在聊天软件里说过话：不说
    assert r.reach("morning") == "早呀" and events[-1] == ("reach", {"text": "早呀", "sticker": None, "to_chat": False})
    assert r.reach("care") is None  # 上一句你还没回
    r._reach_waiting, r._from_chat = False, True  # 你后来在聊天软件里回过、又过了一阵
    assert r.reach("care", away=True) == "早呀" and events[-1][1]["to_chat"] is True
    r._reach_waiting, r._said_at = False, time.monotonic()
    assert r.reach("care") is None  # 刚说过话（哪里说的都算）：不插嘴
