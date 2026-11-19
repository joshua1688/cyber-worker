"""定时任务：规则怎么写、下一次什么时候、到点交给助手、做完记结果、忙的时候等、上次没完跳过、关着时错过的只补一次。"""
from datetime import datetime, timedelta

import pytest

from cyber_worker.engine.ports.schedule import Job
from cyber_worker.engine.schedule import WAIT_BUSY, Scheduler, check, describe, next_after
from cyber_worker.infra.sqlite.db import connect
from cyber_worker.infra.sqlite.schedule_store import SqliteScheduleStore


class Clock:
    def __init__(self, t: datetime) -> None:
        self.t = t

    def __call__(self) -> datetime:
        return self.t

    def go(self, **kw) -> None:
        self.t += timedelta(**kw)


class Assistant:
    """假助手：start 记下说了什么，返回任务 id；status 由测试改。"""

    def __init__(self) -> None:
        self.said: list[str] = []
        self.runs: dict[str, dict] = {}
        self.busy = False

    def start(self, text: str) -> str:
        if self.busy:
            raise RuntimeError("忙")
        rid = f"r{len(self.said)}"
        self.said.append(text)
        self.runs[rid] = {"status": "running"}
        return rid

    def finish(self, rid: str, ok: bool = True, text: str = "好了") -> None:
        self.runs[rid] = {"status": "done", "result": text} if ok else {"status": "failed", "error": text}


@pytest.fixture
def setup():
    clock = Clock(datetime(2026, 11, 18, 8, 0))   # 周三早上 8 点
    a = Assistant()
    s = Scheduler(SqliteScheduleStore(connect(":memory:")), a.start, a.runs.get, lambda: a.busy, now=clock)
    return s, a, clock


def test_rules_read_like_people_say_them():
    assert describe(Job(0, "", "", every=30)) == "每 30 分钟"
    assert describe(Job(0, "", "", every=120)) == "每 2 小时"
    assert describe(Job(0, "", "", every=60)) == "每小时"
    assert describe(Job(0, "", "", at="12:00")) == "每天中午 12 点"
    assert describe(Job(0, "", "", at="09:30")) == "每天早上 9 点半"
    assert describe(Job(0, "", "", at="18:00", weekday=1)) == "每周一下午 6 点"
    with pytest.raises(ValueError, match="最短"):
        check(every=1)
    with pytest.raises(ValueError, match="几点几分"):
        check(at="25:00")
    with pytest.raises(ValueError, match="只能选一种"):
        check(every=30, at="09:00")


def test_next_time_for_each_rule():
    t = datetime(2026, 11, 18, 8, 0)   # 周三
    assert next_after(Job(0, "", "", at="09:00"), t) == datetime(2026, 11, 18, 9, 0)
    assert next_after(Job(0, "", "", at="07:00"), t) == datetime(2026, 11, 19, 7, 0)      # 今天已过：明天
    assert next_after(Job(0, "", "", at="18:00", weekday=1), t) == datetime(2026, 11, 23, 18, 0)   # 下周一
    assert next_after(Job(0, "", "", at="18:00", weekday=3), t) == datetime(2026, 11, 18, 18, 0)   # 今天就是周三
    assert next_after(Job(0, "", "", every=30), t) == datetime(2026, 11, 18, 8, 30)


def test_a_day_of_ticks_runs_each_job_on_time(setup):
    s, a, clock = setup
    s.add("看家庭群", "看一下家庭群有没有新消息", every=30)
    s.add("查价格", "查一下机械键盘的价格", at="12:00")
    for _ in range(24 * 4):        # 快进一整天，每 15 分钟看一次；每次交出去的马上做完
        clock.go(minutes=15)
        s.tick()
        for rid, st in a.runs.items():
            if st["status"] == "running":
                a.finish(rid)
    assert a.said.count("看一下家庭群有没有新消息") == 48
    assert a.said.count("查一下机械键盘的价格") == 1
    job = s.find("查价格")
    assert job.last_status == "ok" and job.next_at == "2026-11-19T12:00:00"


def test_result_is_recorded_when_the_run_ends(setup):
    s, a, clock = setup
    job = s.add("导出周报", "导出周报", at="08:10")
    clock.go(minutes=10)
    s.tick()
    assert s.store.get(job.id).last_status == "running"
    a.finish("r0", ok=False, text="窗口没打开")
    s.tick()
    got = s.store.get(job.id)
    assert (got.last_status, got.last_note, got.run_id) == ("failed", "窗口没打开", "")


def test_busy_assistant_waits_then_gives_up(setup):
    s, a, clock = setup
    job = s.add("看群", "看群", at="08:10")
    a.busy = True
    clock.go(minutes=10)
    s.tick()
    assert a.said == [] and s.store.get(job.id).due_since
    a.busy = False
    clock.go(minutes=5)
    s.tick()                          # 空出来了：接着跑
    assert a.said == ["看群"]
    job2 = s.add("看别的", "看别的", at="08:20")
    a.busy = True
    clock.go(minutes=5)
    s.tick()
    clock.go(seconds=WAIT_BUSY.total_seconds())
    s.tick()                          # 等太久：这次记「没跑」
    got = s.store.get(job2.id)
    assert got.last_status == "skipped" and got.next_at.startswith("2026-11-19")


def test_a_run_still_going_is_not_doubled(setup):
    s, a, clock = setup
    job = s.add("看群", "看群", every=30)
    clock.go(minutes=30)
    s.tick()
    clock.go(minutes=30)
    s.tick()                          # 上一次还在做：这次跳过
    assert a.said == ["看群"] and s.store.get(job.id).run_id == "r0"


def test_missed_runs_while_closed_run_only_once(setup):
    s, a, clock = setup
    s.add("看群", "看群", every=30)
    clock.go(hours=10)                 # 工作室关了 10 小时
    s.tick()
    s.tick()
    assert a.said == ["看群"]


def test_paused_jobs_do_not_run_and_resume_from_now(setup):
    s, a, clock = setup
    job = s.add("看群", "看群", every=30)
    s.change(job.id, on=False)
    clock.go(hours=2)
    s.tick()
    assert a.said == [] and s.store.get(job.id).next_at == ""
    s.change(job.id, on=True)
    assert s.store.get(job.id).next_at == "2026-11-18T10:30:00"
    s.change(job.id, every=120)
    assert describe(s.store.get(job.id)) == "每 2 小时"
    s.change(job.id, at="09:00")
    assert s.store.get(job.id).every == 0 and describe(s.store.get(job.id)) == "每天早上 9 点"


def test_more_kinds_of_rules_read_like_people_say_them():
    assert describe(Job(0, "", "", at="09:00", days="1,2,3,4,5")) == "工作日早上 9 点"
    assert describe(Job(0, "", "", at="10:00", days="6,7")) == "周末早上 10 点"
    assert describe(Job(0, "", "", at="18:00", days="1,3,5")) == "每周一、三、五下午 6 点"
    assert describe(Job(0, "", "", at="18:00", weekday=1)) == "每周一下午 6 点"          # 旧的一天写法照样认
    assert describe(Job(0, "", "", at="09:00", monthday=1)) == "每月 1 号早上 9 点"
    assert describe(Job(0, "", "", once="2026-11-19T15:00:00")) == "11 月 19 日下午 3 点（只跑一次）"
    assert describe(Job(0, "", "", every=60, between="09:00-18:00")) == "每天早上 9 点到下午 6 点，每小时"
    assert describe(Job(0, "", "", every=30, days="1,2,3,4,5")) == "工作日，每 30 分钟"
    assert check(at="9:00", days="工作日")["days"] == "1,2,3,4,5"
    assert check(at="9:00", days="一三五")["days"] == "1,3,5"
    assert check(at="9:00", days=[1, 2, 3, 4, 5, 6, 7])["days"] == ""                    # 七天都写 = 每天
    for bad, msg in (({"every": 30, "between": "18:00-09:00"}, "先早后晚"),
                     ({"at": "9:00", "between": "09:00-18:00"}, "每隔几分钟"),
                     ({"at": "9:00", "monthday": 32}, "1 到 31"), ({"once": "明天"}, "哪天几点"),
                     ({"at": "9:00", "days": [8]}, "1（周一）到 7")):
        with pytest.raises(ValueError, match=msg):
            check(**bad)


def test_next_time_for_the_new_rules():
    wed = datetime(2026, 11, 18, 8, 0)     # 周三早上 8 点
    assert next_after(Job(0, "", "", at="09:00", days="6,7"), wed) == datetime(2026, 11, 21, 9, 0)
    assert next_after(Job(0, "", "", at="07:00", days="1,3,5"), wed) == datetime(2026, 11, 20, 7, 0)     # 今天 7 点过了：周五
    end_of_month = Job(0, "", "", at="09:00", monthday=31)
    assert next_after(end_of_month, datetime(2026, 11, 18)) == datetime(2026, 11, 30, 9, 0)   # 11 月没有 31 号
    assert next_after(Job(0, "", "", at="09:00", monthday=1), wed) == datetime(2026, 12, 1, 9, 0)
    window = Job(0, "", "", every=60, between="09:00-18:00")
    assert next_after(window, wed) == datetime(2026, 11, 18, 9, 0)                    # 还没到时间段：等到 9 点
    assert next_after(window, datetime(2026, 11, 18, 12, 0)) == datetime(2026, 11, 18, 13, 0)
    assert next_after(window, datetime(2026, 11, 18, 17, 30)) == datetime(2026, 11, 19, 9, 0)   # 过了 6 点：明天 9 点
    fri = Job(0, "", "", every=60, between="09:00-18:00", days="1,2,3,4,5")
    assert next_after(fri, datetime(2026, 11, 20, 17, 30)) == datetime(2026, 11, 23, 9, 0)      # 周五晚上：下周一
    once = Job(0, "", "", once="2026-11-19T15:00:00")
    assert next_after(once, wed) == datetime(2026, 11, 19, 15, 0) and next_after(once, datetime(2026, 11, 20)) is None


def test_a_one_off_job_runs_once_then_turns_off(setup):
    s, a, clock = setup
    job = s.add("提醒开会", "提醒我三点开会", once="2026-11-18 15:00")
    with pytest.raises(ValueError, match="已经过了"):
        s.add("过去的", "x", once="2026-11-18 07:00")
    clock.go(hours=7)
    s.tick()
    a.finish("r0")
    clock.go(days=2)
    s.tick()
    got = s.store.get(job.id)
    assert a.said == ["提醒我三点开会"] and got.on is False and got.next_at == "" and got.last_status == "ok"


def test_changing_a_rule_keeps_what_was_not_mentioned(setup):
    s, _, _ = setup
    job = s.add("周报", "导出周报", at="18:00", days="1")
    assert describe(s.change(job.id, at="17:00")) == "每周一下午 5 点"              # 只改时间：还是周一
    assert describe(s.change(job.id, days="1,3,5")) == "每周一、三、五下午 5 点"
    assert describe(s.change(job.id, every=60)) == "每周一、三、五，每小时"          # 改成每隔：不再是几点
    assert describe(s.change(job.id, once="2026-11-20 10:00")) == "11 月 20 日早上 10 点（只跑一次）"
