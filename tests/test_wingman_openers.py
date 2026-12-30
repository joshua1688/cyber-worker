"""代聊：记住她说过的事、到日子问一句、没回补一句（只一次）、聊到目标就说一声。"""
import datetime
from types import SimpleNamespace

from test_wingman import WARM, Answers, Clock

from cyber_worker.engine import wingman, wingman_facts, wingman_recap
from cyber_worker.engine.ports.monitor import MonitorSpec, Piece
from cyber_worker.engine.review import OPENER_LOOK, Review, meta_of
from cyber_worker.engine.tone.generator import Draft, Persona
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.memory_store import SqliteRecordStore
from cyber_worker.infra.sqlite.review_queue import SqliteReviewQueue
from cyber_worker.studio.wiring.wingman import Upkeep, coach, on_sent
from cyber_worker.studio.wiring.wingman_openers import Openers, fresh_of, waiting_in

T0 = datetime.datetime(2026, 12, 9, 20, 0)  # 周三
SPEC = MonitorSpec("wx/lin", "wx", "和小林聊天", "lin", {}, True, 30, False)
H, M = lambda n: datetime.timedelta(hours=n), lambda n: datetime.timedelta(minutes=n)


class Kit:
    def __init__(self, *texts, online=lambda at: at, auto=False):
        self.clock, self.told, self.aims, self.texts = Clock(), [], [], list(texts)
        self.book = wingman.WingmanBook(SqliteRecordStore(connect(":memory:"), "wingman"), self.clock)
        self.book.start("小林", app="微信", monitor=SPEC.name, until=1)
        self.review = Review(SqliteReviewQueue(connect(":memory:")), None, None, on_sent=on_sent(self.book), auto=lambda i: auto)
        self.fresh, self.online = True, online
        self.openers = Openers(self.book, lambda: SimpleNamespace(model="m"), self.review.add, spec=lambda n: SPEC,
                               fresh=lambda n: self.fresh, waiting=waiting_in(self.review), persona=Persona,
                               program=lambda s: "微信", tell=lambda *a: self.told.append(a),
                               online=lambda at: self.online(at), draft=self.write)

    def write(self, llm, persona, item):
        self.aims.append(item.aim)
        return Draft(True, "开头", self.texts.pop(0))

    def after(self, delta):
        self.clock.t += delta
        self.openers.tick(self.clock.t)

    def items(self, *status):
        return self.review.queue.items(status or ("pending", "approved"))

    def deliver(self):
        self.review._on_sent(self.items()[0])
        self.review.queue.update(self.items()[0].id, status="sent")


def test_one_opener_after_a_day_of_silence_then_stop():
    k = Kit("刷到个特别离谱的猫视频", "不该写")
    k.book.sent("小林")
    k.after(H(23))
    assert not k.items()
    k.after(H(2))
    item = k.items()[0]
    assert (item.to, item.said, item.draft) == ("小林", "", "刷到个特别离谱的猫视频") and meta_of(item)["opener"]
    k.after(H(30))
    assert len(k.aims) == 1 and not k.told   # 用户还没处理：不再写第二句，也不说她没回
    k.deliver()
    k.after(H(23))
    assert not k.told
    k.after(H(2))
    k.after(H(48))
    assert len(k.told) == 1 and "没回" in k.told[0][1] and len(k.aims) == 1
    k.book.heard("小林")
    p = k.book.get("小林")
    assert (p.nudged, p.gave_up) == ("", "")


def test_no_opener_when_it_should_stay_quiet():
    for setup in (lambda k: k.book.heard("小林"), lambda k: k.book.update("小林", on=False),
                  lambda k: k.book.update("小林", refused=True), lambda k: setattr(k, "fresh", False),
                  lambda k: setattr(k, "online", lambda at: at + H(3)),
                  lambda k: k.review.add(app="微信", to="小林", draft="x", source="automation", meta={"wingman": "小林"})):
        k = Kit("在吗")
        k.book.sent("小林")
        setup(k)
        k.after(H(30))
        assert not k.aims


def test_nagging_openers_are_rewritten_or_dropped():
    k = Kit("怎么不理我", "今天的云像棉花糖")
    k.book.sent("小林")
    k.after(H(25))
    assert k.items()[0].draft == "今天的云像棉花糖" and "不能用" in k.aims[1]
    k = Kit("在吗", "你是不是生气了")
    k.book.sent("小林")
    k.after(H(25))
    assert not k.items() and not k.book.get("小林").nudged


def fact(text, day="", ask="过后"):
    return {"text": text, "day": day, "ask": ask, "old": 0}


def test_asks_once_after_the_day_even_if_she_spoke_last():
    k = Kit("考得咋样", "生日快乐")
    k.book.remember("小林", [fact("要考驾照科目二", "2026-12-11"), fact("养了只猫叫年糕")])
    k.book.heard("小林")
    k.after(H(38))       # 周五 10 点：考试过后再问
    assert not k.aims
    k.after(H(7))
    assert k.items()[0].draft == "考得咋样" and "要考驾照科目二（12月11日，今天）" in k.aims[0]
    k.review.supersede("小林")
    k.book.heard("小林")
    k.after(H(10))
    assert len(k.aims) == 1


def test_same_day_wishes_and_missed_days():
    today = [fact("生日", "2026-12-10", "当天")]
    assert not wingman_facts.due(today, T0)
    assert not wingman_facts.due(today, datetime.datetime(2026, 12, 10, 8))
    assert wingman_facts.due(today, datetime.datetime(2026, 12, 10, 9))
    assert not wingman_facts.due(today, datetime.datetime(2026, 12, 11, 12))


def test_facts_need_her_own_words_and_a_sane_day():
    lines = ["我：我养了条狗", "小林：我周五考科目二，好慌", "小林：我家猫叫年糕"]
    raw = [{"text": "要考科目二", "said": "周五考科目二", "day": "2026-12-11", "ask": "过后"},
           {"text": "养了条狗", "said": "养了条狗"}, {"text": "猫叫年糕", "said": "我家猫叫年糕", "day": "2020-01-01"}, "x"]
    got = wingman_facts.picked(raw, "小林", lines, T0.date())
    assert [(f["text"], f["day"]) for f in got] == [("要考科目二", "2026-12-11"), ("猫叫年糕", "")]
    assert "2026-12-11 本周五" in wingman_facts.calendar(T0.date())


def test_facts_merge_replace_and_stay_bounded():
    have = wingman_facts.merge([], [fact("在银行上班"), fact("养猫")], "2026-12-09T20:00:00")
    have = wingman_facts.merge(have, [{**fact("换到学校上班"), "old": 1}, fact("养猫")], "2026-12-10T20:00:00")
    assert [f["text"] for f in have] == ["换到学校上班", "养猫"]
    many = wingman_facts.merge(have, [fact(f"事{i}") for i in range(40)], "2026-12-10T20:00:00")
    assert len(many) == wingman_facts.FACTS_KEPT and many[-1]["text"] == "事39"


def test_short_talk_is_remembered_without_a_recap():
    k = Kit()
    k.book.talked("小林", ["小林：明天考科目二", "我：稳的"])
    raw = {"talked": "聊考试", "about": "", "todo": "", "facts": [
        {"text": "要考科目二", "said": "明天考科目二", "day": "2026-12-10", "ask": "过后"}]}
    llm = Answers(raw)
    up = Upkeep(k.book, lambda: llm, lambda *a: k.told.append(a), lambda n: None, lambda e: None, lambda: False, clock=k.clock)
    k.clock.t += M(41)
    up.tick()
    up.tick()
    p = k.book.get("小林")
    assert len(llm.asked) == 1 and p.facts[0]["day"] == "2026-12-10" and not p.notes and not k.told and len(p.talk) == 2
    got = wingman_recap.recap(Answers(raw), "小林", p.talk, picked=2, today=datetime.date(2026, 12, 12))
    assert got.facts == []   # 几天前说的「明天」不再算一遍


def test_reaching_the_goal_is_told_once_and_never_pushed_further():
    k = Kit()
    c = coach(k.book, lambda e: None, sent=lambda who: [], tell=lambda *a: k.told.append(a))
    k.book.remember("小林", [fact("猫叫年糕")])
    for _ in range(2):
        llm = Answers({**WARM, "move": "约"})
        assert c(llm, SPEC, Piece("text", "周末干嘛", "小林"), ())[1]["move"] == "接住"
    assert len(k.told) == 1 and "聊熟了" in k.told[0][0]
    asked = llm.asked[0][1].content
    assert "猫叫年糕" in asked and "聊到「聊熟了」就够了，已经到了" in asked
    k.book.start("小林", until=3)
    assert not k.book.get("小林").reached


def test_she_does_not_want_to_talk():
    k = Kit("x")
    c = coach(k.book, lambda e: None, sent=lambda who: [], tell=lambda *a: k.told.append(a))
    meta = c(Answers({**WARM, "stage": 0, "move": "收住", "refused": True}), SPEC, Piece("text", "别找我了", "小林"), ())[1]
    assert "不想聊" in meta["check"] and k.book.get("小林").refused
    k.book.sent("小林")
    k.after(H(30))
    assert not k.aims


def test_auto_sent_opener_is_not_stopped_by_our_own_last_line():
    said = []
    k = Kit("今天的云像棉花糖", auto=True)
    k.review._start = lambda text, **kw: said.append(text) or "r1"
    k.book.sent("小林")
    k.after(H(25))
    k.review.queue.update(k.items()[0].id, send_after="")
    k.review.tick()
    assert OPENER_LOOK in said[0]


def test_only_speaks_when_the_chat_was_read_recently():
    last = SimpleNamespace(ok=True, at="2026-12-09T19:30:00")
    mon = SimpleNamespace(paused=False, watch=SimpleNamespace(monitors=lambda: [SPEC]),
                          store=SimpleNamespace(last=lambda k: last))
    assert fresh_of(mon, lambda: T0)(SPEC.name) and not fresh_of(mon, lambda: T0 + H(3))(SPEC.name)
    assert not fresh_of(mon, lambda: T0)("别的")
    mon.paused = True
    assert not fresh_of(mon, lambda: T0)(SPEC.name)


def test_next_sunday_is_next_weeks_sunday():
    """周三说的「下周日」是下一周的，不是这个周日；模型写错了照原话改。"""
    assert "2026-12-20 下周日" in wingman_facts.calendar(T0.date())
    lines = ["小满：下周日我第一次跑半马！", "小满：周五交报告"]
    raw = [{"text": "跑半马", "said": "我第一次跑半马", "day": "2026-12-13", "ask": "过后"},
           {"text": "交报告", "said": "周五交报告", "day": "2026-12-11"}]
    assert [f["day"] for f in wingman_facts.picked(raw, "小满", lines, T0.date())] == ["2026-12-20", "2026-12-11"]


def test_the_opener_is_kept_for_a_day_that_is_coming():
    k = Kit("半马跑得怎么样")
    k.book.remember("小林", [fact("跑半马", "2026-12-14")])
    k.book.sent("小林")
    k.after(H(30))
    assert not k.items()                        # 过几天就有正经由头：先不随便补一句
    k.after(H(90))                              # 12-14 晚上
    assert "跑半马" in k.aims[0] and len(k.items()) == 1


def test_a_phone_number_or_account_is_never_made_up():
    from cyber_worker.engine.tone.generator import Item, made_up_contact
    asked = Item("微信", "和小林的聊天", "小林", "你微信多少，发你照片")
    for made in ("微信就是手机号，照片看情况吧", "我手机号是 13800000000", "和手机同号"):
        assert made_up_contact(made, asked)
    for fine in ("等下发你，先看照片哈哈", "我微信里好像还有张更丑的", "手机快没电了"):
        assert not made_up_contact(fine, asked)
    assert not made_up_contact("对，微信就是手机号", Item("微信", "x", "小林", "微信就是手机号吧？"))
