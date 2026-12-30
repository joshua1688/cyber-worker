"""代聊接到监控和审核上：对方来消息时先判断局面（engine/wingman），替用户发出去以后记下时间。"""

from __future__ import annotations

import datetime
import logging
import threading
from collections.abc import Callable
from difflib import SequenceMatcher

from cyber_worker.engine import fuzzy, online_hours, wingman, wingman_recap
from cyber_worker.engine.ports.llm import LLMError, LLMUnavailable
from cyber_worker.engine.ports.monitor import MonitorRun, MonitorSpec, Piece
from cyber_worker.engine.ports.review import ReviewItem
from cyber_worker.engine.review import meta_of

log = logging.getLogger(__name__)
ME = "我"
SAME_LINE = 0.7  # 画面上认出来的字和发出去的对上这么多，就是替用户发的那句（认字会错一两个）
LATER = 30.0  # 要等这么多分钟以上才发得出去：写的时候照那时候说
RECAP_LINES = 6  # 一段至少聊了这么多句才值得写小结
RECAP_AFTER = 40.0  # 这么多分钟两边都没再说话：这一段聊完了
TICK = 60.0

Online = Callable[[datetime.datetime], "datetime.datetime | None"]


def sent_by_us(text: str, sent: list[str]) -> bool:
    """画面上「我」说的这句是不是替用户发出去的（长的会被拆开、认错几个字）。"""
    said = fuzzy.normalize(text)
    for line in map(fuzzy.normalize, sent):
        if said and (said in line or line in said):
            return True
        same = sum(m.size for m in SequenceMatcher(None, said, line, autojunk=False).get_matching_blocks())
        if said and same / max(len(said), 1) >= SAME_LINE:
            return True
    return False


class Coach:
    """给 ReplyDrafter 用：这段聊天是不是在代聊的人、现在聊到哪一步。"""

    def __init__(self, book: wingman.WingmanBook, publish: Callable[[dict], None],
                 drop_held: Callable[[str], None], supersede: Callable[[str], None],
                 sent: Callable[[str], list[str]] = lambda who: [], tell: Callable[[str, str], None] = lambda who, text: None,
                 online: Online = lambda at: at) -> None:
        """sent(谁) → 替用户发给她的话；tell(标题, 话) → 聊天里说一声、推到手机；online → 作息里最早什么时候在线。"""
        self.book, self.publish, self.drop_held, self.supersede = book, publish, drop_held, supersede
        self._sent, self._tell, self._online = sent, tell, online

    def covers(self, spec: MonitorSpec, screen: list[Piece]) -> str:
        """画面上和用户说话的只有一个人，而且是没暂停的代聊对象：返回她的名字；不是就空。"""
        others = {p.who for p in screen if p.who and p.who != "我"}
        person = self.book.match(spec.name, others.pop()) if len(others) == 1 else None
        return person.who if person else ""

    def moved_on(self, who: str) -> None:
        """聊天往下走了：给她写的、还没点的旧草稿不用了。"""
        self.supersede(who)

    def taken_over(self, who: str, run: MonitorRun) -> bool:
        """用户自己在跟她聊（human takeover）：画面上新冒出「我」说的、又不是替他发的那句。过一阵没动静再接着。"""
        mine = [] if run.first or run.gap else [p for p in run.new if p.who == ME]
        sent = self._sent(who) if mine else []
        if any(not sent_by_us(p.text, sent) for p in mine):
            self.book.took_over(who)
            self.publish({"type": "wingman"})
            return True
        person = self.book.get(who)
        return person is not None and person.stepped_aside()

    def keep(self, who: str, screen: list[Piece], run: MonitorRun) -> None:
        """这次新读到的几句攒起来，聊完一段写小结。听过的语音记听出来的话。第一次读整屏都算旧的，不记。"""
        heard = {(p.who, p.text, p.pics): p for p in screen}
        self.book.talked(who, [] if run.first else [
            p.line() if p.who == ME else f"{who}：{heard.get((p.who, p.text, p.pics), p).said}"
            for p in run.new if p.who])

    def call_user(self, who: str, need: str, said: str) -> None:
        self._tell(f"「{who}」要你拿主意：{need}", f"「{who}」说：{said}\n要你自己拿主意：{need}")

    def __call__(self, llm, spec: MonitorSpec, piece: Piece, lines: tuple[str, ...]) -> tuple[str, dict] | None:
        person = self.book.match(spec.name, piece.who or "")
        if person is None:
            return None
        self.book.heard(person.who)
        self.drop_held(person.who)  # 她先来找你了：留着的开头不用了
        person = self.book.get(person.who) or person
        got = wingman.assess(llm, person, lines, piece.text.strip())
        if got is None:
            return None
        before, person = person, self.book.judged(person.who, got)
        if person.reached and not before.reached:
            goal = wingman.STAGES[person.until]
            now = datetime.datetime.now()
            self._tell(f"和「{person.who}」聊到「{goal}」了" if self._online(now) in (now, None) else "",  # 免打扰：不推手机
                       f"和「{person.who}」聊到「{goal}」了，是你定的目标。我就照这个程度接着聊，不再往下推"
                       + ("；想再进一步，跟我说一声就行" if person.until < len(wingman.STAGES) - 1 else ""))
        self.publish({"type": "wingman"})
        meta = wingman.meta(person, got)
        return wingman.aim(got) + self._later(person, got, meta), meta

    def _later(self, person: wingman.Person, got: wingman.Assessment, meta: dict) -> str:
        """现在是免打扰时段、要等上线才自动发的：告诉写回复那一步，照发出去的那个时候说。"""
        if not person.auto or got.hold or got.need:
            return ""
        now = datetime.datetime.now()
        at = self._online(now + datetime.timedelta(minutes=meta["wait_min"]))
        if at is None or (at - now).total_seconds() / 60 < LATER:
            return ""
        return f"。这句要到{online_hours.day_word(at, now)}才发出去，照那时候说（像刚看到对方的消息），别写成现在这会儿的话"


def coach(book: wingman.WingmanBook, publish: Callable[[dict], None], drop_held: Callable[[str], None] = lambda who: None,
          supersede: Callable[[str], None] = lambda who: None, **kw) -> Coach:
    return Coach(book, publish, drop_held, supersede, **kw)


class Upkeep:
    """后台照看（每 TICK 秒）：一段聊完了写小结告诉用户；用户自己聊完、过了一阵，接着替他盯。"""

    def __init__(self, book: wingman.WingmanBook, llm: Callable, tell: Callable[[str, str], None],
                 again: Callable[[str], None], publish: Callable[[dict], None], busy: Callable[[], bool],
                 online: Online = lambda at: at, clock: Callable[[], datetime.datetime] = datetime.datetime.now,
                 openers: Callable[[datetime.datetime], None] = lambda now: None) -> None:
        """tell(标题, 话)：标题空 = 只在聊天里说，不推手机；again(监控名)：把这段聊天重新读一遍；
        openers(现在)：该不该主动开口（wingman_openers）。"""
        self._openers = openers
        self.book, self._llm, self._tell, self._again = book, llm, tell, again
        self._publish, self._busy, self._online, self._clock = publish, busy, online, clock

    def tick(self) -> None:
        now = self._clock()
        for p in self.book.people():
            if p.own_at and not p.stepped_aside(now):  # 用户那边没动静了：她还有话没人回就接着写
                self.book.update(p.who, own_at="")
                if p.on:
                    self._again(p.monitor)
                self._publish({"type": "wingman"})
            if (len(p.talk) > p.picked and p.talk_at and wingman.minutes_since(p.talk_at, now) >= RECAP_AFTER
                    and self._online(now) in (now, None) and not self._busy()):  # 免打扰时段不吵，等上线再说
                self._recap(p)
        if not self._busy():
            self._openers(now)

    def _recap(self, p: wingman.Person) -> None:
        """聊了几句就停的不写小结，只记下她说过的事；几句几句攒够一段了再写。"""
        short = len(p.talk) < RECAP_LINES
        if short and not any(x.startswith(f"{p.who}：") for x in p.talk[p.picked:]):
            return
        llm = self._llm()
        if llm is None or not getattr(llm, "model", ""):
            return
        try:
            got = wingman_recap.recap(llm, p.who, p.talk, p.about, p.facts,
                                      datetime.date.fromisoformat(p.talk_at[:10]), p.picked)
        except (LLMUnavailable, LLMError) as e:  # 连不上：下一轮再写
            log.warning("代聊小结：%s", e)
            return
        if short:
            self.book.remember(p.who, got.facts if got else [])
            self.book.update(p.who, picked=len(p.talk))
            return
        if got is None:
            self.book.update(p.who, talk=[], picked=0)
            return
        self.book.noted(p.who, {"talked": got.talked, "about": got.about, "todo": got.todo})
        self.book.remember(p.who, got.facts)
        self._publish({"type": "wingman"})
        self._tell(f"和「{p.who}」聊完一段，有事要你办" if got.todo else "", got.text(p.who))

    def run_forever(self, stop: threading.Event) -> None:
        while not stop.wait(TICK):
            try:
                self.tick()
            except Exception:
                log.exception("代聊的后台照看出错了")


def still(book: wingman.WingmanBook) -> Callable[[ReviewItem], bool]:
    """留着的开头到点时：还在代聊她（没暂停、没拿掉）才拿给用户看。"""

    def check(item: ReviewItem) -> bool:
        who = meta_of(item).get("wingman")
        p = book.get(str(who)) if who else None
        return p is not None and p.on

    return check


def auto(book: wingman.WingmanBook) -> Callable[[ReviewItem], bool]:
    """这一条不用用户确认：给她开了自动发，而且没有只有用户才知道的事要核对（去不去、借不借钱这类仍然先问）。"""

    def check(item: ReviewItem) -> bool:
        meta = meta_of(item)
        p = book.get(str(meta["wingman"])) if meta.get("wingman") else None
        return p is not None and p.on and p.auto and not meta.get("check")

    return check


def on_sent(book: wingman.WingmanBook) -> Callable[[ReviewItem], None]:
    """审核里代聊的那条真发出去了：记下时间，等对方回就知道她回得多快。"""

    def sent(item: ReviewItem) -> None:
        who = meta_of(item).get("wingman")
        if who:
            book.sent(str(who), opener=bool(meta_of(item).get("opener") or meta_of(item).get("hold")))

    return sent
