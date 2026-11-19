"""定时任务的调度（scheduler）：到点把那句话交给助手去做，做完记下结果。

规则（和日历的重复规则 RRULE 同一路，只取常用的几种）：
- 每隔 N 分钟（every），可以只在一段时间里（between「09:00-18:00」）、只在一周里的某几天（days）；
- 每天 / 一周里某几天（days：「1,3,5」、工作日、周末）几点（at）；
- 每月几号几点（monthday + at；没有这天的月份在最后一天）；
- 只跑一次（once：哪天几点），跑完就关掉。
按调度器的通常做法处理三种情况：
- 到点时助手手上有活：等它空出来再跑，等超过 WAIT_BUSY 还没空就记一次「没跑」，等下一次；
- 上一次还没做完又到点了：这次跳过（不叠着跑）；
- 工作室关着时错过的：开起来以后只补跑一次，不把错过的几次都补上（misfire → run once）。
时间都从 now() 拿，测试传假时钟快进。
"""

from __future__ import annotations

import calendar
import logging
import re
import threading
from collections.abc import Callable
from datetime import date, datetime, time, timedelta

from cyber_worker.engine.ports.schedule import Job, ScheduleStore

log = logging.getLogger(__name__)
TICK = 15.0  # 多久看一次有没有到点的
WAIT_BUSY = timedelta(minutes=30)  # 到点了助手在忙，最多等多久
MIN_EVERY = 5  # 最短每 5 分钟一次
MAX_EVERY = 7 * 24 * 60
ACTIVE = ("running", "waiting", "starting", "queued")
WEEKDAYS = "一二三四五六日"
WORKDAYS, WEEKEND = (1, 2, 3, 4, 5), (6, 7)
RULE_KEYS = ("every", "at", "weekday", "days", "monthday", "once", "between")
_AT = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_CN_DAY = {c: i + 1 for i, c in enumerate(WEEKDAYS)} | {"天": 7, "末": 0}


def iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def _hm(text: str, what: str = "时间") -> str:
    m = _AT.match(str(text or "").strip())
    if not m:
        raise ValueError(f"{what}要写成几点几分，比如 09:30")
    return f"{int(m[1]):02d}:{m[2]}"


def parse_days(raw) -> tuple[int, ...]:
    """一周里哪几天：[1, 3, 5]、「1,3,5」「一三五」「工作日」「周末」「每天」都认；空 = 每天。"""
    if raw in (None, "", 0, [], ()):
        return ()
    if isinstance(raw, int):
        raw = [raw]
    if isinstance(raw, str):
        text = raw.strip()
        if text in ("每天", "天天"):
            return ()
        if "工作日" in text:
            return WORKDAYS
        if text in ("周末", "双休日"):
            return WEEKEND
        raw = [int(x) for x in re.findall(r"\d", text)] or [_CN_DAY[c] for c in text if _CN_DAY.get(c)]
    days = sorted({int(x) for x in raw})
    if not days or any(not 1 <= d <= 7 for d in days):
        raise ValueError("一周里的哪几天写 1（周一）到 7（周日），比如 [1, 3, 5]，或者「工作日」「周末」")
    return () if len(days) == 7 else tuple(days)


def check(every=0, at="", weekday=0, days="", monthday=0, once="", between="") -> dict:
    """规则对不对：返回整理好的规则（RULE_KEYS 全有），不对抛 ValueError（说人话、说怎么改）。"""
    every, monthday = int(every or 0), int(monthday or 0)
    picked = parse_days(days or weekday)
    out = {"every": 0, "at": "", "weekday": 0, "days": ",".join(map(str, picked)), "monthday": 0, "once": "", "between": ""}
    if once:
        if every or at or monthday or picked or between:
            raise ValueError("只跑一次的不用再写每隔几分钟、每天几点")
        try:
            when = datetime.fromisoformat(str(once).strip().replace(" ", "T"))
        except ValueError as e:
            raise ValueError("只跑一次要写哪天几点，比如 2026-11-19 15:00") from e
        return {**out, "days": "", "once": iso(when.replace(second=0, microsecond=0))}
    if every:
        if at or monthday:
            raise ValueError("每隔几分钟和每天几点只能选一种")
        if every < MIN_EVERY:
            raise ValueError(f"最短每 {MIN_EVERY} 分钟一次")
        if every > MAX_EVERY:
            raise ValueError("最长每周一次：更久的用「每周几几点」「每月几号」")
        if between:
            parts = re.split(r"\s*[-~到至—]\s*", str(between).strip())
            if len(parts) != 2:
                raise ValueError("时间段写成「09:00-18:00」")
            start, end = _hm(parts[0], "时间段"), _hm(parts[1], "时间段")
            if start >= end:
                raise ValueError("时间段要先早后晚，比如 09:00-18:00")
            out["between"] = f"{start}-{end}"
        return {**out, "every": every}
    if between:
        raise ValueError("时间段只能配「每隔几分钟」用")
    out["at"] = _hm(at)
    if monthday:
        if not 1 <= monthday <= 31:
            raise ValueError("每月几号写 1 到 31")
        if picked:
            raise ValueError("每月几号和一周里哪几天只能选一种")
        out["monthday"] = monthday
    return out


def days_of(job: Job) -> tuple[int, ...]:
    return parse_days(job.days or job.weekday)


def _clock(at: str) -> str:
    """09:30 → 早上 9 点半；18:00 → 下午 6 点。"""
    h, m = (int(x) for x in at.split(":"))
    part = "凌晨" if h < 6 else "早上" if h < 11 else "中午" if h < 13 else "下午" if h < 19 else "晚上"
    shown = h if h <= 12 else h - 12
    tail = "" if m == 0 else "半" if m == 30 else f" {m} 分"
    return f"{part} {shown} 点{tail}"


def _days_text(days: tuple[int, ...]) -> str:
    if not days:
        return "每天"
    if days == WORKDAYS:
        return "工作日"
    if days == WEEKEND:
        return "周末"
    return "每周" + "、".join(WEEKDAYS[d - 1] for d in days)


def _every_text(n: int) -> str:
    if n % 60 == 0:
        h = n // 60
        return "每小时" if h == 1 else f"每 {h} 小时" if h % 24 else ("每天" if h == 24 else f"每 {h // 24} 天")
    return f"每 {n} 分钟"


def describe(job: Job) -> str:
    """给人看的规则：每 30 分钟 / 工作日早上 9 点 / 每周一、三、五下午 6 点 / 每月 1 号早上 9 点 /
    11 月 19 日下午 3 点（只跑一次）/ 每天早上 9 点到下午 6 点，每小时。"""
    if job.once:
        t = datetime.fromisoformat(job.once)
        return f"{t.month} 月 {t.day} 日{_clock(t.strftime('%H:%M'))}（只跑一次）"
    days = days_of(job)
    if job.every:
        if job.between:
            start, end = job.between.split("-")
            return f"{_days_text(days)}{_clock(start)}到{_clock(end)}，{_every_text(job.every)}"
        return f"{_days_text(days)}，{_every_text(job.every)}" if days else _every_text(job.every)
    if job.monthday:
        return f"每月 {job.monthday} 号{_clock(job.at)}"
    return f"{_days_text(days)}{_clock(job.at)}"


def _on_day(d: date, at: str) -> datetime:
    return datetime.combine(d, time(*(int(x) for x in at.split(":"))))


def next_after(job: Job, t: datetime) -> datetime | None:
    """t 以后第一次该跑的时候；只跑一次的已经过了是 None。"""
    if job.once:
        when = datetime.fromisoformat(job.once)
        return when if when > t else None
    days = days_of(job)

    def allowed(d: date) -> bool:
        return not days or d.isoweekday() in days
    if job.every:
        at = t + timedelta(minutes=job.every)
        if not job.between and not days:
            return at
        start, end = (job.between or "00:00-24:00").split("-")
        for k in range(9):
            d = at.date() + timedelta(days=k)
            if not allowed(d):
                continue
            lo = _on_day(d, start)
            hi = _on_day(d, end) if end != "24:00" else datetime.combine(d + timedelta(days=1), time())
            if k == 0 and lo <= at < hi:
                return at
            if at < lo:
                return lo
        return None
    if job.monthday:
        y, m = t.year, t.month
        for _ in range(14):
            day = min(job.monthday, calendar.monthrange(y, m)[1])
            at = _on_day(date(y, m, day), job.at)
            if at > t:
                return at
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return None
    for k in range(9):
        d = t.date() + timedelta(days=k)
        if allowed(d) and (at := _on_day(d, job.at)) > t:
            return at
    return None


class Scheduler:
    """start(那句话) → 任务 id（助手正忙就抛异常）；status(任务 id) → 那次任务现在怎样（没有了是 None）；
    busy() → 助手手上有没有活。on_change：有任务变了（页面刷新用）。"""

    def __init__(self, store: ScheduleStore, start: Callable[[str], str], status: Callable[[str], dict | None],
                 busy: Callable[[], bool], *, now: Callable[[], datetime] = datetime.now,
                 on_change: Callable[[], None] | None = None) -> None:
        self.store, self._start, self._status, self._busy, self.now = store, start, status, busy, now
        self.on_change = on_change
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def _changed(self) -> None:
        if self.on_change:
            try:
                self.on_change()
            except Exception:  # 通知页面失败不影响调度
                log.exception("通知定时任务变化出错")

    # ---------- 增删改 ----------
    def _next(self, job: Job, now: datetime) -> str:
        nxt = next_after(job, now)
        return iso(nxt) if nxt is not None else ""

    def add(self, name: str, say: str, on: bool = True, **rule) -> Job:
        """rule：every / at / weekday / days / monthday / once / between（见 check）。"""
        name, say = name.strip(), say.strip()
        if not say:
            raise ValueError("要写清楚到点让助手做什么")
        rule = check(**rule)
        now = self.now()
        if rule["once"] and datetime.fromisoformat(rule["once"]) <= now:
            raise ValueError("只跑一次的时间已经过了，写一个以后的时间")
        job = Job(0, name or say[:20], say, on=on, created_at=iso(now), **rule)
        job.next_at = self._next(job, now) if on else ""
        job.id = self.store.add(job)
        self._changed()
        return job

    @staticmethod
    def merge_rule(job: Job, given: dict) -> dict:
        """改规则：说了的几项盖上去，和它冲突的旧项清掉（改成每隔几分钟就不再是几点；改成只跑一次就只剩那个时间）。"""
        rule = {k: getattr(job, k) for k in RULE_KEYS}
        if given.get("once"):
            return {"once": given["once"]}
        rule["once"] = ""
        if given.get("every"):
            rule.update(at="", monthday=0)
        if given.get("at") and not given.get("every"):
            rule.update(every=0, between="")
        if given.get("monthday"):
            rule.update(days="", weekday=0, every=0, between="")
        if given.get("days") not in (None, "") or given.get("weekday"):
            rule.update(monthday=0, weekday=0)
        rule.update({k: v for k, v in given.items() if v not in (None,)})
        return rule

    def change(self, job_id: int, **values) -> Job:
        job = self._get(job_id)
        given = {k: values[k] for k in RULE_KEYS if k in values}
        if given:
            rule = check(**self.merge_rule(job, given))
            if rule["once"] and datetime.fromisoformat(rule["once"]) <= self.now():
                raise ValueError("只跑一次的时间已经过了，写一个以后的时间")
            values.update(rule)
        for k in ("name", "say"):
            if k in values:
                values[k] = str(values[k]).strip() or getattr(job, k)
        values = {k: v for k, v in values.items() if k in ("name", "say", "on", *RULE_KEYS)}
        for k, v in values.items():
            setattr(job, k, v)
        if given or "on" in values:  # 规则改了、重新打开：从现在起算下一次
            values["next_at"] = self._next(job, self.now()) if job.on else ""
            values["due_since"] = ""
        self.store.update(job_id, **values)
        self._changed()
        return self._get(job_id)

    def delete(self, job_id: int) -> None:
        self._get(job_id)
        self.store.delete(job_id)
        self._changed()

    def _get(self, job_id: int) -> Job:
        job = self.store.get(job_id)
        if job is None:
            raise KeyError(job_id)
        return job

    def find(self, name: str) -> Job | None:
        """按名字找（助手说「把查快递停了」）：先完全一样，再包含。"""
        name = name.strip()
        jobs = self.store.all()
        return (next((j for j in jobs if j.name == name), None)
                or next((j for j in jobs if name and (name in j.name or j.name in name)), None))

    # ---------- 到点就跑 ----------
    def tick(self) -> None:
        with self._lock:
            changed = False
            now = self.now()
            for job in self.store.all():
                changed |= self._settle(job)
                if job.on and job.next_at and now >= datetime.fromisoformat(job.next_at):
                    changed |= self._due(job, now)
            if changed:
                self._changed()

    def _settle(self, job: Job) -> bool:
        """上次交出去的那件做完没有：做完了记结果。"""
        if not job.run_id:
            return False
        st = self._status(job.run_id)
        if st is not None and st.get("status") in ACTIVE:
            return False
        if st is None:
            status, note = "failed", "那次任务没了（工作室重启过）"
        elif st.get("status") == "done":
            status, note = "ok", str(st.get("result") or st.get("note") or "")
        else:
            status, note = "failed", str(st.get("error") or st.get("note") or "没做完")
        job.run_id, job.last_status, job.last_note = "", status, note[:300]
        self.store.update(job.id, run_id="", last_status=status, last_note=job.last_note)
        return True

    def _due(self, job: Job, now: datetime) -> bool:
        nxt = self._next(job, now)
        done = {"on": False} if job.once else {}  # 只跑一次的：这次跑了（或没跑成）就关掉
        if job.run_id:  # 上一次还没做完：这次跳过，不叠着跑
            self.store.update(job.id, next_at=nxt, due_since="", **done)
            return True
        if self._busy():
            since = datetime.fromisoformat(job.due_since) if job.due_since else now
            if now - since >= WAIT_BUSY:
                self.store.update(job.id, next_at=nxt, due_since="", last_at=iso(now), last_status="skipped",
                                  last_note="那会儿助手一直在忙，这次没跑", **done)
                return True
            if not job.due_since:
                self.store.update(job.id, due_since=iso(now))
            return False
        try:
            run_id = self._start(job.say)
        except Exception:  # noqa: BLE001 —— 刚好有人先开了一件：下一轮再试
            if not job.due_since:
                self.store.update(job.id, due_since=iso(now))
            return False
        self.store.update(job.id, run_id=run_id, next_at=nxt, due_since="", last_at=iso(now), last_status="running",
                          last_note="", **done)
        return True

    def run_forever(self) -> None:
        while not self._stop.wait(TICK):
            try:
                self.tick()
            except Exception:
                log.exception("定时任务这一轮出错了")

    def stop(self) -> None:
        self._stop.set()
