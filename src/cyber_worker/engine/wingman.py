"""代聊（conversation coaching）：替用户跟一个还没确定关系的人聊，看聊到哪一步、对方的反应，一步步推进。

每次对方来消息：模型读这段聊天，判断阶段（刚认识 → 聊熟了 → 有好感 → 约见面）和对方的信号，
先定这一条要做什么（接住 / 问回去 / 说说自己 / 收住 / 约 / 先不回），再交给写回复的那一步照人格去写。
这里从不发任何东西：写好的照旧进审核，用户点了才发；点了以后按对方回消息的快慢等一会儿再发，不秒回。
"""

from __future__ import annotations

import datetime
import statistics
from dataclasses import asdict, dataclass, field
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, Message
from cyber_worker.engine.ports.memory import RecordStore

PROMPT = Path(__file__).parent / "prompts" / "wingman.md"
STAGES = ("刚认识", "聊熟了", "有好感", "约见面")
MOVES = ("接住", "问回去", "说说自己", "收住", "约", "先不回")
HOLD = "先不回"
TRENDS = {"热": 1, "平": 0, "冷": -1}
WAIT_DEFAULT = 3.0  # 还不知道对方回得多快：确认后等几分钟再发
WAIT_MIN, WAIT_MAX = 1.0, 30.0
HOLD_HOURS = 24  # 「先不回」想好的开头：这么久她还没来找你，才拿给用户看
GAPS_KEPT = 8  # 记最近几次对方隔多久回你
CONTEXT = 20  # 判断时给模型看最近几句
SIGNALS_MAX = 80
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
    last_sent: str = ""  # 最近一次替用户发给对方的时间（等对方回，就知道她回得多快）


@dataclass(frozen=True)
class Assessment:
    stage: int
    signals: str
    trend: int  # 比前几天：1 变热、0 差不多、-1 变冷
    move: str
    plan: str

    @property
    def hold(self) -> bool:
        return self.move == HOLD


class WingmanBook:
    """代聊的人，存在 state.db（records 表，kind wingman）。"""

    def __init__(self, store: RecordStore, clock=_now) -> None:
        self._store, self._clock = store, clock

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

    def start(self, who: str, app: str = "", monitor: str = "", goal: str = "") -> Person:
        people = self.people()
        p = next((x for x in people if x.who.casefold() == who.strip().casefold()), None)
        if p is None:
            p = Person(who.strip(), since=self._clock().date().isoformat())
            people.append(p)
        p.app, p.monitor, p.on = app or p.app, monitor or p.monitor, True
        p.goal = goal or p.goal
        self._save(people)
        return p

    def update(self, who: str, **values) -> Person:
        people = self.people()
        p = next((x for x in people if x.who.casefold() == who.strip().casefold()), None)
        if p is None:
            raise KeyError(who)
        for k, v in values.items():
            setattr(p, k, v)
        self._save(people)
        return p

    def remove(self, who: str) -> Person:
        people = self.people()
        p = next((x for x in people if x.who.casefold() == who.strip().casefold()), None)
        if p is None:
            raise KeyError(who)
        self._save([x for x in people if x is not p])
        return p

    def restore(self, person: Person) -> None:
        self._save([*(x for x in self.people() if x.who != person.who), person])

    def heard(self, who: str) -> None:
        """对方来消息了：离上次替用户发出去隔了多久，就是她回你的快慢。"""
        p = self.get(who)
        if p is None or not p.last_sent:
            return
        gap = (self._clock() - datetime.datetime.fromisoformat(p.last_sent)).total_seconds() / 60
        if gap >= 0:
            self.update(who, gaps=[*p.gaps, round(gap, 1)][-GAPS_KEPT:], last_sent="")

    def sent(self, who: str) -> None:
        if self.get(who):
            self.update(who, last_sent=self._clock().isoformat(timespec="seconds"))

    def judged(self, who: str, a: Assessment) -> Person:
        p = self.get(who)
        if p is None:
            raise KeyError(who)
        now = self._clock().isoformat(timespec="seconds")
        steps = p.steps
        if a.stage != p.stage or not steps:
            steps = [*steps, {"stage": a.stage, "at": now, "why": a.signals}]
        return self.update(who, stage=a.stage, steps=steps,
                           last={"signals": a.signals, "trend": a.trend, "move": a.move, "plan": a.plan, "at": now})


def wait_minutes(p: Person) -> float:
    """确认后等几分钟再发：跟对方平时回你的快慢差不多（取中位数），不秒回、也不让人干等太久。"""
    if not p.gaps:
        return WAIT_DEFAULT
    return round(min(WAIT_MAX, max(WAIT_MIN, statistics.median(p.gaps))), 1)


def situation(p: Person, lines: tuple[str, ...], said: str, now: datetime.datetime) -> str:
    days = (now.date() - datetime.date.fromisoformat(p.since)).days if p.since else 0
    out = [f"对方：{p.who}（{p.app or '聊天软件'}）", f"用户想要：{p.goal or '慢慢熟起来'}",
           f"上次判断的阶段：{STAGES[p.stage]}（开始代聊 {days} 天）"]
    if p.gaps:
        out.append("她最近几次隔多久回你（分钟）：" + "、".join(f"{g:g}" for g in p.gaps))
    if p.last.get("move"):
        out.append(f"上一条你做的是：{p.last['move']}（{p.last.get('plan', '')}）")
    out.append("最近的聊天（「我」是用户）：")
    out += [f"- {x}" for x in lines[-CONTEXT:]]
    out.append(f"她刚说：{said}")
    out.append("只回 JSON。")
    return "\n".join(out)


def problem(raw: dict) -> str:
    if raw.get("stage") not in range(len(STAGES)):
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
            return None
        why = problem(raw)
        if not why:
            stage = int(raw["stage"])
            move = str(raw["move"])
            if move == "约" and stage < 2:  # 还没好感就约：太早，先接住
                move = "接住"
            return Assessment(stage, str(raw["signals"]).strip()[:SIGNALS_MAX], TRENDS[raw["trend"]], move,
                              str(raw["plan"]).strip()[:PLAN_MAX])
        if attempt < retries:
            messages = [*messages, Message("user", f"这个回答不能用：{why}。重新回答，只回 JSON。")]
    return None


def meta(p: Person, a: Assessment) -> dict:
    """放进审核条目的判断：审核页画成判断框，发的时候按 wait_min 等一会儿。"""
    days = (_now().date() - datetime.date.fromisoformat(p.since)).days if p.since else 0
    out = {"wingman": p.who, "stage": a.stage, "stages": list(STAGES), "signals": a.signals, "trend": a.trend,
           "move": a.move, "plan": a.plan, "hold": a.hold, "wait_min": 0 if a.hold else wait_minutes(p), "days": days}
    if a.hold:
        out["show_at"] = (_now() + datetime.timedelta(hours=HOLD_HOURS)).isoformat(timespec="seconds")
    return out


def aim(a: Assessment) -> str:
    """交给写回复那一步的话：这一条要做什么。先不回的写成「以后用的开头」。"""
    if a.hold:
        return f"这次先不发。写一个以后用的开头，到时候她还没来找你再用：{a.plan}"
    return f"这一条要做的：{a.move}。{a.plan}"
