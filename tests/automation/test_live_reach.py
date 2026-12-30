"""它主动找你说话：记进最近的对话、手上有活不说、你没回不再说、你不在电脑前只在聊天软件里说。"""
import threading
import time

from live_fakes import D, FakeDisplay, FakeDriver, FakeLibrary, FakeTarget, wait_end

from cyber_worker.automation.live import LiveRunner


def wait_for(ready, seconds=2):
    """状态先变成「做完」，记录紧跟着才存好：等到为止。"""
    until = time.monotonic() + seconds
    while not ready() and time.monotonic() < until:
        time.sleep(0.005)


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
    wait_for(lambda: len(r.transcript()) == 2)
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


def test_open_pages_are_told_whenever_the_chat_changes():
    """手机上说的，电脑那一页马上要有：开始做、做完、它主动说的，每次都告诉开着的页面。"""
    display = FakeDisplay()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, FakeDriver()), plan=lambda *a, **k: D("finish", result="好"),
                   chat=lambda text, history, persona: "还行")
    told, mentioned = [], []
    r.on_kept = lambda kind: told.append((kind, len(r.transcript())))
    r.on_mention = lambda text, entry, action: mentioned.append(entry)
    r.say("今天怎么样")
    wait_end(r)
    wait_for(lambda: len(told) >= 2)
    assert [k for k, _ in told] == ["active", "run"] and told[-1][1] >= 1  # 告诉的时候记录里已经有了
    r.mention("后台有件事")
    assert told[-1][0] == "reach" and mentioned == [r.transcript()[-1]["id"]]  # 带编号：页面画过就不再画第二遍


def test_waiting_words_are_listed_for_every_page():
    display, told, go = FakeDisplay(), [], threading.Event()
    r = LiveRunner(lambda: (display, FakeTarget()), FakeLibrary(), sleep=lambda s: None,
                   agent=lambda: (display, FakeDriver()), plan=lambda *a, **k: D("finish", result="好"),
                   chat=lambda text, history, persona: go.wait(3) and "还行")
    r.on_kept = told.append
    r.say("第一句")
    assert r.say("第二句")[1] == "queued" and told[-1] == "queued"
    assert r.waiting_words() == [{"text": "第二句", "video": False}]
    go.set()
    wait_for(lambda: len(r.transcript()) == 2 and told[-1] == "run")
    assert r.waiting_words() == []
