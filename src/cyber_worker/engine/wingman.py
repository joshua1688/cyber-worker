"""代聊（conversation coaching）：替用户跟一个还没确定关系的人聊，看聊到哪一步、对方的反应，一步步推进。

每次对方来消息：模型读这段聊天，判断阶段（刚认识 → 聊熟了 → 有好感 → 约见面）和对方的信号，
先定这一条要做什么（接住 / 问回去 / 说说自己 / 收住 / 约 / 先不回），再交给写回复的那一步照人格去写。
这里从不发任何东西：写好的进审核，用户点了才发；给这个人开了「自动发」的不用点。都按对方回消息的快慢等一会儿再发，不秒回。
"""

from __future__ import annotations

import datetime
import json
import logging
import statistics
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

from cyber_worker.engine import wingman_facts
from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.ports.memory import RecordStore

PROMPT = Path(__file__).parent / "prompts" / "wingman.md"
log = logging.getLogger(__name__)
STAGES = ("刚认识", "聊熟了", "有好感", "约见面")
MOVES = ("接住", "问回去", "说说自己", "收住", "约", "先不回")
HOLD = "先不回"
TRENDS = {"热": 1, "平": 0, "冷": -1}
WAIT_DEFAULT = 3.0  # 还不知道对方回得多快：确认后等几分钟再发
WAIT_MIN, WAIT_MAX = 1.0, 30.0
LIVELY_WAIT = 0.3  # 正聊得来：写好二十秒左右就发，别让她干等（助手打开聊天、打字本身还要一会儿）
LIVELY_FOR = 10.0  # 她最近一句在这么多分钟以内
QUICK = 4.0  # 最近几次她都在这么多分钟以内回你
QUICK_LAST = 3  # 看最近几次
HOLD_HOURS = 24  # 「先不回」想好的开头：这么久她还没来找你，才拿给用户看
GAPS_KEPT = 8  # 记最近几次对方隔多久回你
CONTEXT = 20  # 判断时给模型看最近几句
SIGNALS_MAX = 80
NEED_MAX = 60
ASIDE_FOR = 20.0  # 用户自己在聊天里说话了：这么多分钟内不插话，也不自动发
TALK_KEPT = 80  # 这一段聊天最多留几句（写小结用）
NOTES_KEPT = 10
PLAN_MAX = 80


def _now() -> datetime.datetime:
    return datetime.datetime.now()


@dataclass
class Person:
    """代聊的一个人。who = 聊天里对方的名字（也是监控读出来的名字）；monitor = 盯着这段聊天的监控。"""

    who: str
    app: str = ""
    monitor: str = ""
    goal: str = ""
    on: bool = True
    stage: int = 0
    since: str = ""  # 开始代聊那天
    steps: list[dict] = field(default_factory=list)  # 阶段变了的时候：{stage, at, why}
    gaps: list[float] = field(default_factory=list)  # 最近几次对方隔几分钟回你
    last: dict = field(default_factory=dict)  # 最近一次判断：signals、trend、move、plan、at
    aloud: bool = False  # 聊天开在电脑上：用户同意了点开她的语音听（会从喇叭放出来）
    auto: bool = False  # 写好的不用用户确认，到点自己发
    last_heard: str = ""  # 她最近一次来消息的时间
    last_sent: str = ""  # 最近一次替用户发给对方的时间（等对方回，就知道她回得多快）
    own_at: str = ""  # 用户最近一次自己在聊天里说话的时间：他在聊，这边先让开
    talk: list[str] = field(default_factory=list)  # 上次小结以后聊的（「谁：说了什么」）
    talk_at: str = ""  # talk 里最后一句是什么时候读到的
    notes: list[dict] = field(default_factory=list)  # 每一段的小结：{at, talked, about, todo, done（要办的办好了）}
    facts: list[dict] = field(default_factory=list)  # 她说过的关于自己的事：{text, day, ask, at, asked}（wingman_facts）
    until: int = len(STAGES) - 1  # 用户想聊到哪一步：到了告诉他，不往后推
    reached: str = ""  # 什么时候聊到的
    refused: bool = False  # 她说了不想聊：不再主动找她
    nudged: str = ""  # 上次主动开口的时间；她说话了才清掉，没说话之前不再开口
    picked: int = 0  # talk 里前几句已经挑过「她说过的事」
    gave_up: str = ""  # 主动说过一句还是没回，停下来告诉用户的时间

    @property
    def open_notes(self) -> list[dict]:
        """还有事等用户办的那几段。"""
        return [n for n in self.notes if n.get("todo") and not n.get("done")]

    @property
    def about(self) -> str:
        """知道的对方是什么样的人（小结每次把以前知道的合在一起写）。"""
        return next((n["about"] for n in reversed(self.notes) if n.get("about")), "")

    def stepped_aside(self, now: datetime.datetime | None = None) -> bool:
        """用户自己正在跟对方聊（human takeover）：先不插话。"""
        return bool(self.own_at) and minutes_since(self.own_at, now) < ASIDE_FOR


def minutes_since(at: str, now: datetime.datetime | None = None) -> float:
    return ((now or _now()) - datetime.datetime.fromisoformat(at)).total_seconds() / 60


def days_since(p: Person, now: datetime.datetime | None = None) -> int:
    return ((now or _now()).date() - datetime.date.fromisoformat(p.since)).days if p.since else 0


@dataclass(frozen=True)
class Assessment:
    stage: int
    signals: str
    trend: int  # 比前几天：1 变热、0 差不多、-1 变冷
    move: str
    plan: str
    need: str = ""  # 要用户自己拿主意的事（她约见面、要联系方式、问只有用户知道的）；没有是空的
    refused: bool = False  # 她说了不想聊、别打扰

    @property
    def hold(self) -> bool:
        return self.move == HOLD


class WingmanBook:
    """代聊的人，存在 state.db（records 表，kind wingman）。"""

    def __init__(self, store: RecordStore, clock=_now) -> None:
        self._store, self._clock = store, clock
        self._lock = threading.RLock()  # 读监控、写小结、点按钮在不同线程里改同一份名单

    def people(self) -> list[Person]:
        return [Person(**x) for x in self._store.load()]

    def _save(self, people: list[Person]) -> None:
        self._store.save([asdict(p) for p in people])

    def get(self, who: str) -> Person | None:
        want = who.strip().casefold()
        return next((p for p in self.people() if p.who.casefold() == want), None)

    def match(self, monitor: str, who: str) -> Person | None:
        """监控读到的这一句是不是代聊的人说的（没暂停的）：说话的人就是她；或者这个监控是盯她的
        （私聊里名字常读不出来，只写「对方」）。"""
        who, monitor = who.strip().casefold(), monitor.strip().casefold()
        for p in self.people():
            name = p.who.casefold()
            if p.on and (who == name or (monitor and (p.monitor.casefold() == monitor or name in monitor))):
                return p
        return None

    def start(self, who: str, app: str = "", monitor: str = "", goal: str = "", until: int | None = None) -> Person:
        with self._lock:
            people = self.people()
            p = next((x for x in people if x.who.casefold() == who.strip().casefold()), None)
            if p is None:
                p = Person(who.strip(), since=self._clock().date().isoformat())
                people.append(p)
            p.app, p.monitor, p.on = app or p.app, monitor or p.monitor, True
            p.goal, p.refused = goal or p.goal, False
            if until is not None and until != p.until:
                p.until, p.reached = until, ""
            self._save(people)
            return p

    def update(self, who: str, **values) -> Person:
        with self._lock:
            people = self.people()
            p = next((x for x in people if x.who.casefold() == who.strip().casefold()), None)
            if p is None:
                raise KeyError(who)
            for k, v in values.items():
                setattr(p, k, v)
            self._save(people)
            return p

    def remove(self, who: str) -> Person:
        with self._lock:
            people = self.people()
            p = next((x for x in people if x.who.casefold() == who.strip().casefold()), None)
            if p is None:
                raise KeyError(who)
            self._save([x for x in people if x is not p])
            return p

    def restore(self, person: Person) -> None:
        with self._lock:
            self._save([*(x for x in self.people() if x.who != person.who), person])

    def heard(self, who: str) -> None:
        """对方来消息了：离上次替用户发出去隔了多久，就是她回你的快慢。"""
        p = self.get(who)
        if p is None:
            return
        p = self.update(who, last_heard=self._clock().isoformat(timespec="seconds"), nudged="", gave_up="")
        if not p.last_sent:
            return
        gap = (self._clock() - datetime.datetime.fromisoformat(p.last_sent)).total_seconds() / 60
        if gap >= 0:
            self.update(who, gaps=[*p.gaps, round(gap, 1)][-GAPS_KEPT:], last_sent="")

    def sent(self, who: str, opener: bool = False) -> None:
        """替用户发出去了一句。opener：对方没找我们，是我们先开的口。"""
        at = self._clock().isoformat(timespec="seconds")
        if p := self.get(who):
            self.update(who, last_sent=at, nudged=(p.nudged or at) if opener else p.nudged)

    def remember(self, who: str, new: list[dict]) -> None:
        with self._lock:
            if p := self.get(who):
                self.update(who, facts=wingman_facts.merge(p.facts, new, self._clock().isoformat(timespec="seconds")))

    def talked(self, who: str, lines: list[str]) -> None:
        """这次读到的新的几句：攒着，聊完一段写小结。重新读整屏时又读到的不重复记。"""
        p = self.get(who)
        fresh = [x for x in lines if p is not None and x not in p.talk[-len(lines) - CONTEXT:]]
        if p is not None and fresh:
            self.update(who, talk=[*p.talk, *fresh][-TALK_KEPT:],
                        talk_at=self._clock().isoformat(timespec="seconds"))

    def took_over(self, who: str) -> None:
        """用户自己在聊天里说话了。"""
        self.update(who, own_at=self._clock().isoformat(timespec="seconds"))

    def noted(self, who: str, note: dict) -> None:
        """这一段的小结写好了：留着，从头攒下一段。"""
        p = self.get(who)
        if p is not None:
            at = self._clock().isoformat(timespec="seconds")
            notes = [*p.notes, {"at": at, **note}]
            waiting = [n for n in notes[:-NOTES_KEPT] if n.get("todo") and not n.get("done")]  # 太早的不留，没办的还留着
            self.update(who, talk=[], picked=0, notes=[*waiting, *notes[-NOTES_KEPT:]])

    def settled(self, who: str, at: str, done: bool = True) -> None:
        """at 那一段里要用户办的事办好了（done=False：撤销）。"""
        with self._lock:
            p = self.get(who)
            if p is not None:
                self.update(who, notes=[{**n, "done": done} if n["at"] == at else n for n in p.notes])

    def judged(self, who: str, a: Assessment) -> Person:
        p = self.get(who)
        if p is None:
            raise KeyError(who)
        now = self._clock().isoformat(timespec="seconds")
        steps = p.steps
        if a.stage != p.stage or not steps:
            steps = [*steps, {"stage": a.stage, "at": now, "why": a.signals}]
        return self.update(who, stage=a.stage, steps=steps, refused=a.refused,
                           reached=p.reached or (now if a.stage >= p.until else ""),
                           last={"signals": a.signals, "trend": a.trend, "move": a.move, "plan": a.plan, "need": a.need,
                                 "at": now})


def lively(p: Person, now: datetime.datetime | None = None) -> bool:
    """正和她一来一回聊着：她刚来过消息，最近几次都回得快，也没在变冷。这时候接着聊：看得勤、回得快。"""
    if not p.on or not p.last_heard or not p.gaps or p.last.get("trend") == -1 or p.last.get("move") == HOLD:
        return False
    quiet = ((now or _now()) - datetime.datetime.fromisoformat(p.last_heard)).total_seconds() / 60
    return quiet <= LIVELY_FOR and statistics.median(p.gaps[-QUICK_LAST:]) <= QUICK


def wait_minutes(p: Person, now: datetime.datetime | None = None) -> float:
    """确认后等几分钟再发：正聊得来就很快接上；平时跟对方回你的快慢差不多（取中位数），不秒回、也不让人干等太久。"""
    if lively(p, now):
        return LIVELY_WAIT
    if not p.gaps:
        return WAIT_DEFAULT
    return round(min(WAIT_MAX, max(WAIT_MIN, statistics.median(p.gaps))), 1)


def situation(p: Person, lines: tuple[str, ...], said: str, now: datetime.datetime) -> str:
    out = [f"对方：{p.who}（{p.app or '聊天软件'}）", f"用户想要：{p.goal or '慢慢熟起来'}",
           f"聊到「{STAGES[p.until]}」就够了" + ("，已经到了" if p.reached else ""),
           f"上次判断的阶段：{STAGES[p.stage]}（开始代聊 {days_since(p, now)} 天）"]
    out.append(f"现在：{now:%H:%M}" + ("，你们正一来一回聊着" if lively(p, now) else ""))
    if p.gaps:
        out.append("对方最近几次隔多久回你（分钟）：" + "、".join(f"{g:g}" for g in p.gaps))
    if p.last.get("move"):
        out.append(f"上一条你做的是：{p.last['move']}（{p.last.get('plan', '')}）")
    if p.facts:
        out.append("对方以前说过的关于自己的事：")
        out += [f"- {wingman_facts.shown(f, now.date())}" for f in p.facts]
    out.append("最近的聊天（「我」是用户）：")
    out += [f"- {x}" for x in lines[-CONTEXT:]]
    out.append(f"对方刚说：{said}")
    out.append("只回 JSON。")
    return "\n".join(out)


def problem(raw: dict) -> str:
    if str(raw.get("stage")) not in map(str, range(len(STAGES))):  # 「"0"」也认
        return f"stage 要写 0–{len(STAGES) - 1} 的数字"
    if raw.get("trend") not in TRENDS:
        return "trend 只能是 热 / 平 / 冷"
    if raw.get("move") not in MOVES:
        return f"move 只能是：{'、'.join(MOVES)}"
    if not str(raw.get("signals") or "").strip() or not str(raw.get("plan") or "").strip():
        return "signals 和 plan 都要写一句"
    return ""


def assess(llm: LLM, p: Person, lines: tuple[str, ...], said: str, *, now: datetime.datetime | None = None,
           retries: int = 1) -> Assessment | None:
    """None = 看不出来：这条照普通回复处理。"""
    messages = [Message("system", PROMPT.read_text(encoding="utf-8")),
                Message("user", situation(p, lines, said, now or _now()))]
    for attempt in range(retries + 1):
        raw = ask_json(llm, messages, temperature=0.3)
        if raw is None:
            log.warning("代聊判断：模型的回答读不懂")
            return None
        why = problem(raw)
        if not why:
            stage = int(raw["stage"])
            move = str(raw["move"])
            if move == "约" and (stage < 2 or p.until < STAGES.index("约见面")):  # 还没好感、或者用户没想约：先接住
                move = "接住"
            refused = raw.get("refused") is True
            need = str(raw.get("need") or "").strip() or ("对方说不想聊了，要不要就到这" if refused else "")
            if need and move == HOLD:  # 等用户拿主意的事不压着
                move = "接住"
            return Assessment(stage, str(raw["signals"]).strip()[:SIGNALS_MAX], TRENDS[raw["trend"]], move,
                              str(raw["plan"]).strip()[:PLAN_MAX], need[:NEED_MAX], refused)
        log.warning("代聊判断不能用（第 %d 次）：%s：%s", attempt + 1, why, raw)
        if attempt < retries:
            messages = [*messages, Message("assistant", json.dumps(raw, ensure_ascii=False)),
                        Message("user", f"这个回答不能用：{why}。重新回答，只回 JSON。")]
    return None


def meta(p: Person, a: Assessment) -> dict:
    """放进审核条目的判断：审核页画成判断框，发的时候按 wait_min 等一会儿。"""
    out = {"wingman": p.who, "stage": a.stage, "stages": list(STAGES), "signals": a.signals, "trend": a.trend,
           "move": a.move, "plan": a.plan, "hold": a.hold, "wait_min": 0 if a.hold else wait_minutes(p),
           "lively": not a.hold and lively(p), "days": days_since(p)}
    if a.need:
        out["need"] = out["check"] = a.need
    if a.hold:
        out["show_at"] = (_now() + datetime.timedelta(hours=HOLD_HOURS)).isoformat(timespec="seconds")
    return out


def aim(a: Assessment) -> str:
    """交给写回复那一步的话：这一条要做什么。先不回的写成「以后用的开头」。"""
    if a.need:
        return (f"这件事要用户自己拿主意：{a.need}。写一句先接住对方的话，不替他答应、不替他拒绝，"
                "也不编时间、地点、号码这些你不知道的")
    if a.hold:
        return f"这次先不发。写一个以后用的开头，到时候对方还没来找你再用：{a.plan}"
    if a.move == "收住":
        return f"这一条要做的：收住。{a.plan}。顺着对方的话说，自然交代一句今天先到这、下次再聊，别突然没下文，也别编借口"
    return f"这一条要做的：{a.move}。{a.plan}"
