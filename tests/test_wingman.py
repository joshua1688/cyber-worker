"""代聊：判断局面、按对方的速度等一会儿再发、拿不准当普通回复、只认代聊的人。"""
import datetime
import json

from cyber_worker.engine import wingman
from cyber_worker.engine.ports.llm import LLM
from cyber_worker.engine.ports.monitor import MonitorRun, MonitorSpec, Piece
from cyber_worker.engine.review import Review, meta_of
from cyber_worker.engine.tone.generator import Draft, Persona
from cyber_worker.engine.workflow.reply import ReplyDrafter
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.memory_store import SqliteRecordStore
from cyber_worker.infra.sqlite.review_queue import SqliteReviewQueue
from cyber_worker.studio.wiring.wingman import coach, on_sent, still

T0 = datetime.datetime(2026, 12, 9, 20, 0)
SPEC = MonitorSpec("wx/lin", "wx", "和小林聊天", "lin", {}, True, 30, False)


def seen(*lines, new=1, first=False):
    """画面上的聊天（谁, 说了什么），最后 new 句是这次新的。"""
    pieces = [Piece("text", text, who) for who, text in lines]
    return MonitorRun("t", True, first=first, new=[] if first else pieces[len(pieces) - new:], screen=pieces)


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


class Answers(LLM):
    model = "本地模型"

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def chat(self, messages, **kw):
        self.asked.append(messages)
        return json.dumps(self.answers.pop(0), ensure_ascii=False)


WARM = {"stage": 2, "signals": "回得快，反问你周末", "trend": "热", "move": "问回去", "plan": "接住周末的话，问回她"}


def book(clock=None):
    return wingman.WingmanBook(SqliteRecordStore(connect(":memory:"), "wingman"), clock or Clock())


def test_wait_follows_how_fast_she_replies():
    clock = Clock()
    b = book(clock)
    b.start("小林", monitor="和小林聊天")
    assert wingman.wait_minutes(b.get("小林")) == wingman.WAIT_DEFAULT
    for gap in (4, 8, 6):
        b.sent("小林")
        clock.t += datetime.timedelta(minutes=gap)
        b.heard("小林")
    assert b.get("小林").gaps == [4, 8, 6] and wingman.wait_minutes(b.get("小林")) == 6
    b.update("小林", gaps=[300.0])
    assert wingman.wait_minutes(b.get("小林")) == wingman.WAIT_MAX


def test_only_people_being_coached_and_not_paused_match():
    b = book()
    b.start("小林", monitor="和小林聊天")
    assert b.match("和小林聊天", "对方").who == "小林"      # 私聊读不出名字：看是哪个监控
    assert b.match("周末徒步群", "小林").who == "小林"
    assert b.match("周末徒步群", "张三") is None
    b.update("小林", on=False)
    assert b.match("和小林聊天", "小林") is None


def test_inviting_before_any_liking_is_held_back_and_bad_answers_retry():
    p = wingman.Person("小林", since="2026-12-01")
    llm = Answers({"stage": 9}, {**WARM, "stage": 0, "move": "约"})
    got = wingman.assess(llm, p, ("小林：你好",), "你好呀", now=T0)
    assert got.move == "接住" and got.stage == 0
    assert "stage" in llm.asked[1][-1].content


def test_a_coached_message_is_judged_then_drafted_with_that_aim():
    b = book()
    b.start("小林", app="微信", monitor="和小林聊天", goal="约出来")
    queue = SqliteReviewQueue(connect(":memory:"))
    review = Review(queue, lambda t: "r", lambda: None)
    drafted = []

    def draft(llm, persona, item, edits):
        drafted.append(item)
        return Draft(True, "她在问你", "在家躺着，你呢")
    d = ReplyDrafter(lambda: Answers(WARM), lambda: Persona(), review.add, draft=draft,
                     coach=coach(b, lambda ev: None))
    ids = d.handle(SPEC, seen(("对方", "你周末一般干嘛呀")))
    m = meta_of(queue.get(ids[0]))
    assert (m["wingman"], m["stage"], m["move"], m["trend"], m["wait_min"]) == ("小林", 2, "问回去", 1, wingman.WAIT_DEFAULT)
    assert drafted[0].aim.startswith("这一条要做的：问回去")
    assert b.get("小林").stage == 2 and b.get("小林").steps[-1]["stage"] == 2


def test_others_get_the_usual_reply_without_judging():
    b = book()
    queue = SqliteReviewQueue(connect(":memory:"))
    review = Review(queue, lambda t: "r", lambda: None)
    d = ReplyDrafter(lambda: Answers(), lambda: Persona(), review.add,
                     draft=lambda *a: Draft(True, "问你", "好的"), coach=coach(b, lambda ev: None))
    ids = d.handle(SPEC, MonitorRun("t", True, new=[Piece("text", "明天几点", "张三")]))
    assert queue.get(ids[0]).meta == ""


class Assistant:
    def __init__(self):
        self.said, self.run = [], None

    def start(self, text, review_item=0, shown=""):
        self.said.append(text)
        self.run = {"id": f"r{len(self.said)}", "status": "running"}
        return self.run["id"]

    def state(self):
        return self.run


def test_approved_coached_reply_waits_then_sends_and_records_the_time():
    b = book()
    b.start("小林")
    a = Assistant()
    r = Review(SqliteReviewQueue(connect(":memory:")), a.start, a.state, on_sent=on_sent(b))
    item = r.add(app="微信", to="和小林聊天 · 小林", draft="在家躺着", meta={"wingman": "小林", "wait_min": 5})
    assert r.approve(item, "在家躺着，你呢").send_after
    r.tick()
    assert a.said == []                                    # 还没到点
    r.hurry(item)
    r.tick()
    assert len(a.said) == 1
    a.run["status"] = "done"
    r.tick()
    assert b.get("小林").last_sent


def test_send_now_skips_the_wait():
    a = Assistant()
    r = Review(SqliteReviewQueue(connect(":memory:")), a.start, a.state)
    item = r.add(app="微信", to="小林", draft="好呀", meta={"wingman": "小林", "wait_min": 5})
    assert r.approve(item, "好呀", at_once=True).send_after == ""
    r.tick()
    assert len(a.said) == 1


def test_a_held_opener_stays_hidden_until_it_is_due_and_she_has_not_written():
    b = book()
    b.start("小林")
    r = Review(SqliteReviewQueue(connect(":memory:")), Assistant().start, lambda: None,
               still=still(b))
    later = r.add(app="微信", to="小林", draft="你家橘猫胖了没", meta={"wingman": "小林", "hold": True,
                                                                  "show_at": "2999-01-01T00:00:00"})
    due = r.add(app="微信", to="小林", draft="周末去爬山不", meta={"wingman": "小林", "hold": True,
                                                                "show_at": "2000-01-01T00:00:00"})
    r.release()
    assert (r.queue.get(later).status, r.queue.get(due).status) == ("held", "pending")
    r.drop_held("小林")                                    # 她先来找你了
    assert r.queue.get(later).status == "rejected" and "对方先来找你" in r.queue.get(later).result


def test_a_due_opener_is_dropped_once_coaching_her_stopped():
    b = book()
    b.start("小林")
    b.update("小林", on=False)
    r = Review(SqliteReviewQueue(connect(":memory:")), Assistant().start, lambda: None, still=still(b))
    item = r.add(app="微信", to="小林", draft="在吗", meta={"wingman": "小林", "show_at": "2000-01-01T00:00:00"})
    r.release()
    assert r.queue.get(item).status == "rejected"


def test_holding_sets_when_to_show_it():
    p = wingman.Person("小林", since="2026-12-01")
    m = wingman.meta(p, wingman.Assessment(1, "只回嗯", -1, wingman.HOLD, "先等等"))
    assert m["hold"] and m["show_at"] and m["wait_min"] == 0
    assert "show_at" not in wingman.meta(p, wingman.Assessment(2, "热", 1, "接住", "接住"))


def coached_drafter(*answers):
    b = book()
    b.start("小林", app="手机上的 Soul", monitor="和小林的聊天")
    queue = SqliteReviewQueue(connect(":memory:"))
    review = Review(queue, lambda t: "r", lambda: None)
    items = []

    def draft(llm, persona, item, edits):
        items.append(item)
        return Draft(True, "她在问你", f"回「{item.said}」")
    llm = Answers(*answers)
    d = ReplyDrafter(lambda: llm, lambda: Persona(), review.add, draft=draft, program=lambda s: "手机上的 Soul",
                     coach=coach(b, lambda ev: None, supersede=review.supersede))
    return d, queue, items


CHAT = MonitorSpec("soul/lin", "soul", "和小林的聊天", "lin", {}, True, 30, False)


def test_several_messages_in_a_row_get_one_reply_with_the_earlier_chat_as_context():
    d, queue, items = coached_drafter(WARM)
    ids = d.handle(CHAT, seen(("对方", "在干嘛"), ("我", "刚忙完"), ("对方", "在工作呢"), ("对方", "被我抓到了"), new=2))
    assert len(ids) == 1 and items[0].said == "在工作呢\n被我抓到了"
    assert items[0].before == ("对方：在干嘛", "我：刚忙完")
    item = queue.get(ids[0])
    assert (item.to, item.app) == ("小林", "手机上的 Soul")
    from cyber_worker.engine.review import instruction
    assert instruction(item).startswith("打开手机上的 Soul，回复「小林」说的「在工作呢 被我抓到了」：")


def test_a_line_left_unanswered_before_coaching_started_is_drafted_on_the_first_read():
    d, _, items = coached_drafter(WARM)
    assert d.handle(CHAT, seen(("我", "不知道"), ("对方", "哼，把人家忘了"), first=True))
    assert items[0].said == "哼，把人家忘了"
    d, _, items = coached_drafter()
    assert d.handle(CHAT, seen(("对方", "在吗"), ("我", "在"), first=True)) == [] and items == []


def test_a_stale_draft_goes_when_she_says_more_or_the_user_answers():
    d, queue, _ = coached_drafter(WARM, WARM)
    old = d.handle(CHAT, seen(("对方", "在吗")))[0]
    new = d.handle(CHAT, seen(("对方", "在吗"), ("对方", "吃了没")))[0]
    assert queue.get(old).status == "rejected" and queue.get(new).status == "pending"
    d.handle(CHAT, seen(("对方", "在吗"), ("对方", "吃了没"), ("我", "吃了")))
    assert queue.get(new).status == "rejected"


def test_starting_again_drafts_the_same_unanswered_line_once_more():
    d, _, _ = coached_drafter(WARM, WARM)
    run = seen(("对方", "在吗"), first=True)
    assert d.handle(CHAT, run) and not d.handle(CHAT, run)
    d.forget(CHAT.key)
    assert d.handle(CHAT, run)
