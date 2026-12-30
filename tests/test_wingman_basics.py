"""代聊的常用功能：免打扰时段照作息、用户一回话就让开、该用户拿主意时叫他、聊完一段给小结。"""
import datetime

from test_wingman import CHAT, WARM, Answers, Assistant, Clock, book, seen

from cyber_worker.engine import online_hours, wingman, wingman_recap
from cyber_worker.engine.review import LAST_LOOK, Review, meta_of
from cyber_worker.engine.tone.generator import Draft, Persona
from cyber_worker.engine.workflow.reply import ReplyDrafter
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.review_queue import SqliteReviewQueue
from cyber_worker.studio.draft_cards import opening
from cyber_worker.studio.wiring.wingman import Upkeep, auto, coach, sent_by_us

DAY = {"work": list(range(8, 22)), "rest": [20, 21, 0]}
WED = datetime.datetime(2026, 12, 9, 23, 30)  # 周三
NEED = {**WARM, "move": "接住", "need": "她约你周六下午见面"}


def test_next_online_follows_the_schedule():
    at = online_hours.next_online
    assert at(DAY, WED.replace(hour=10)) == WED.replace(hour=10)
    assert at(DAY, WED) == datetime.datetime(2026, 12, 10, 8)
    assert at(DAY, datetime.datetime(2026, 12, 11, 22, 5)) == datetime.datetime(2026, 12, 12, 0)  # 周五夜里 → 周六 0 点在线
    assert at({"work": [], "rest": []}, WED) is None and at({}, WED) == WED and at(None, WED) == WED
    assert online_hours.day_word(datetime.datetime(2026, 12, 10, 8, 5), WED) == "明天 08:05"


def reviewing(online, b=None):
    a = Assistant()
    b = b or book()
    b.start("小林", app="微信", monitor="和小林的聊天")
    b.update("小林", auto=True)
    r = Review(SqliteReviewQueue(connect(":memory:")), a.start, a.state, auto=auto(b), online=online)
    return r, a, b


def test_auto_replies_wait_for_online_hours():
    now = datetime.datetime.now()
    later = now + datetime.timedelta(hours=5)
    r, a, _ = reviewing(lambda at: later)
    item = r.add(app="微信", to="小林", draft="刚醒", meta={"wingman": "小林", "wait_min": 1})
    due = datetime.datetime.fromisoformat(r.queue.get(item).send_after)
    assert later <= due <= later + datetime.timedelta(minutes=10)
    r.queue.update(item, send_after="2000-01-01T00:00:00")      # 作息改过：到点了却不在线
    r.tick()
    assert a.said == [] and r.queue.get(item).send_after > now.isoformat()
    r.hurry(item)                                               # 用户点了现在就发：不拦
    r.tick()
    assert len(a.said) == 1 and LAST_LOOK in a.said[0]


def test_never_online_asks_and_confirmed_ones_are_not_held():
    r, a, _ = reviewing(lambda at: None)
    item = r.add(app="微信", to="小林", draft="在", meta={"wingman": "小林", "wait_min": 1})
    assert r.queue.get(item).status == "pending"
    r.approve(item, at_once=True)
    r.tick()
    assert len(a.said) == 1


def drafting(*answers, reply=True, clock=None):
    b = book(clock)
    r, _, _ = reviewing(lambda at: at, b)
    told, items = [], []

    def draft(llm, persona, item, edits):
        items.append(item)
        return Draft(reply, "她在问你", f"回「{item.said}」" if reply else "")
    llm = Answers(*answers)
    d = ReplyDrafter(lambda: llm, lambda: Persona(), r.add, draft=draft,
                     coach=coach(b, lambda ev: None, supersede=r.supersede, sent=r.lines_to,
                                 tell=lambda title, text: told.append((title, text))))
    return d, r, b, items, told


def test_the_user_joining_in_stops_it_and_it_comes_back_later():
    clock = Clock()
    d, r, b, _, _ = drafting(WARM, WARM, clock=clock)
    old = d.handle(CHAT, seen(("对方", "在吗")))[0]
    assert r.queue.get(old).status == "approved"
    assert d.handle(CHAT, seen(("对方", "在吗"), ("我", "在的，刚开完会"), ("对方", "辛苦啦"), new=2)) == []
    assert r.queue.get(old).status == "rejected"
    assert b.get("小林").stepped_aside(clock.t)
    again = []
    up = Upkeep(b, lambda: None, lambda *a: None, again.append, lambda ev: None, lambda: False, clock=clock)
    up.tick()
    assert again == []
    clock.t += datetime.timedelta(minutes=wingman.ASIDE_FOR + 1)
    up.tick()
    assert again == ["和小林的聊天"] and not b.get("小林").own_at


def test_our_own_line_on_screen_is_not_the_user():
    d, r, b, _, _ = drafting(WARM, WARM)
    item = d.handle(CHAT, seen(("对方", "在吗")))[0]
    r.queue.update(item, status="sending")
    d.handle(CHAT, seen(("对方", "在吗"), ("我", "回「在吗」"), ("对方", "哈哈"), new=2))
    assert not b.get("小林").own_at
    assert sent_by_us("刚下班到家累死叻", ["刚下班到家，累死了"]) and not sent_by_us("好的", ["刚下班到家"])


def test_things_only_the_user_can_decide_are_never_sent_by_itself():
    d, r, _, items, told = drafting(NEED)
    item = r.queue.get(d.handle(CHAT, seen(("对方", "周六下午出来喝咖啡？")))[0])
    assert item.status == "pending" and meta_of(item)["check"] == NEED["need"]
    assert "不替他答应" in items[0].aim and "拿主意" in opening({"who": "小林"}, meta_of(item)) and told == []
    d, r, _, _, told = drafting(NEED, reply=False)              # 没写出话来：照样叫他
    assert d.handle(CHAT, seen(("对方", "周六下午出来喝咖啡？"))) == []
    assert NEED["need"] in told[0][0]


def test_a_finished_stretch_gets_a_recap_once():
    clock = Clock()
    b = book(clock)
    b.start("小林", monitor="和小林的聊天")
    b.talked("小林", ["小林：在干嘛", "我：刚下班", "小林：我养了只橘猫", "我：叫啥", "小林：年糕", "小林：周六给你看"])
    b.talked("小林", ["小林：周六给你看"])                        # 重新读到的不重复记
    assert len(b.get("小林").talk) == 6
    llm = Answers({"talked": "聊了下班和她的橘猫年糕", "about": "养猫", "todo": "周六看她的猫"})
    told, awake = [], [False]
    up = Upkeep(b, lambda: llm, lambda *a: told.append(a), lambda n: None, lambda ev: None, lambda: False,
                lambda at: at if awake[0] else at + datetime.timedelta(hours=3), clock)
    up.tick()
    clock.t += datetime.timedelta(minutes=50)
    up.tick()
    assert told == []                                           # 免打扰时段不吵
    awake[0] = True
    up.tick()
    up.tick()
    assert len(told) == 1 and "有事要你办" in told[0][0] and "橘猫年糕" in told[0][1]
    p = b.get("小林")
    assert p.talk == [] and p.notes[0]["todo"] == "周六看她的猫"


def test_recap_without_content_is_none():
    assert wingman_recap.recap(Answers({"talked": ""}, {"talked": ""}, {"talked": ""}), "小林", ["小林：嗯"]) is None
    assert "没有要你接着办的事" in wingman_recap.Recap("聊了猫").text("小林")


def test_a_short_chat_is_framed_down_to_the_input_box(monkeypatch):
    import numpy as np

    from cyber_worker.automation import monitor_setup
    from cyber_worker.automation.io.base import WindowGeometry, WindowInfo

    class IO:
        def list_windows(self):
            return [WindowInfo("WeChat", "小林", 460, 712)]

        def locate_window(self, window):
            return WindowGeometry(0, 0, 460, 712, 1)

        def capture(self, geo):
            return np.zeros((712, 460, 3), np.uint8)
    monkeypatch.setattr(monitor_setup, "suggest_region", lambda *a, **kw: (0, 90, 460, 170))  # 现在只有上面几句
    step = monitor_setup.build(IO(), lambda img: [], "微信", "小林", "x").workflow.steps[0]
    assert step.y + step.h == 712 - monitor_setup.INPUT_AREA


def test_a_todo_stays_until_it_is_done_and_done_can_be_undone():
    b = book(Clock())
    b.start("小林")
    b.noted("小林", {"talked": "约了咖啡", "about": "爱喝咖啡", "todo": "定下哪家店"})
    b._clock.t += datetime.timedelta(hours=1)
    for i in range(12):
        b.noted("小林", {"talked": f"第{i}段", "about": "", "todo": ""})
        b._clock.t += datetime.timedelta(hours=1)
    p = b.get("小林")
    assert [n["todo"] for n in p.open_notes] == ["定下哪家店"] and len(p.notes) == 11  # 没办的不会被挤掉
    at = p.open_notes[0]["at"]
    b.settled("小林", at)
    assert b.get("小林").open_notes == []
    b.settled("小林", at, False)
    assert len(b.get("小林").open_notes) == 1
