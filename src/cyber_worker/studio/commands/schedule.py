"""定时任务：新建、改、暂停、恢复、删。"""
from __future__ import annotations

from cyber_worker.engine.schedule import RULE_KEYS
from cyber_worker.engine.schedule import describe as describe_rule
from cyber_worker.studio.commands import Done, command, state


def scheduler(ctx):
    sched = getattr(ctx.st, "scheduler", None)
    if sched is None:
        raise ValueError("这里没有接定时任务")
    return sched


@state("schedule", "定时任务")
def show(ctx) -> str:
    jobs = scheduler(ctx).store.all()
    return "\n".join(f"- #{j.id}「{j.name}」{describe_rule(j)}{'' if j.on else '（暂停中）'}：{j.say}" for j in jobs) \
        or "还没有定时任务"


def _rule(a: dict) -> dict:
    from cyber_worker.engine.planner import SCHEDULE_RULE
    return {mine: a[src] for src, mine in SCHEDULE_RULE.items() if a.get(src) not in (None, "", [])}


def _job_id(a: dict) -> int:
    try:
        return int(a.get("id"))  # type: ignore[arg-type]
    except (TypeError, ValueError) as e:
        raise ValueError("写定时任务的编号 id（先查 schedule）") from e


def _job(ctx, a: dict):
    sched = scheduler(ctx)
    job_id = _job_id(a)
    old = sched.store.get(job_id)
    if old is None:
        raise ValueError("没有这个编号的定时任务")
    return sched, job_id, old


ID = {"type": "integer", "description": "定时任务的编号（先查 schedule）"}
RULE = {
    "every_minutes": {"type": "integer", "description": "每隔几分钟，最短 5"},
    "between": {"type": "string", "description": "「09:00-18:00」：每隔几分钟时只在这段时间里"},
    "at": {"type": "string", "description": "HH:MM，每天几点"},
    "days": {"description": "和 at 一起：一周里哪几天，[1,3,5]、「工作日」「周末」"},
    "weekday": {"type": "integer", "description": "老写法：每周几（1–7），新的用 days"},
    "monthday": {"type": "integer", "description": "和 at 一起：每月几号"},
    "once": {"type": "string", "description": "只跑一次：「2026-11-19 15:00」，照「现在」那一行算日期"},
}
NAME = {"type": "string", "description": "名字"}
SAY = {"type": "string", "description":
       "到点对你自己说的那句话，用户也看得到：照用户的口气写，要告诉他的写「告诉我」，不写「告诉用户」"}


@command("schedule.add", "新建定时任务（时间写 every_minutes，或 at，或 at + days / monthday，或 once）",
         params={"properties": {"name": NAME, "say": SAY, **RULE}, "required": ["say"]})
def add(ctx, a: dict) -> Done:
    sched = scheduler(ctx)
    job = sched.add(str(a.get("name") or ""), str(a.get("say") or ""), **_rule(a))
    when = job.next_at[5:16].replace("T", " ")
    return Done([{"label": "新定时", "before": "", "after": f"{job.name} · {describe_rule(job)}"}],
                f"新建了定时任务 #{job.id}「{job.name}」：{describe_rule(job)}，下次 {when}",
                lambda: sched.delete(job.id) if sched.store.get(job.id) else None)


WHOLE = {"type": "boolean", "description": "给的是整条时间规则：没写的时间项都清掉（页面表单用）"}


@command("schedule.change", "改定时任务：写要改的那几项（时间的写法同 schedule.add）",
         params={"properties": {"id": ID, "name": NAME, "say": SAY, **RULE, "whole": WHOLE}, "required": ["id"]})
def change(ctx, a: dict) -> Done:
    sched, job_id, old = _job(ctx, a)
    rule = _rule(a)
    if a.get("whole") and rule:
        rule = {"every": 0, "at": "", "weekday": 0, "days": "", "monthday": 0, "once": "", "between": "", **rule}
    extra = {k: a[k] for k in ("name", "say") if str(a.get(k) or "").strip()}
    if not rule and not extra:
        raise ValueError("写要改成什么：every_minutes / at / weekday / name / say")
    new = sched.change(job_id, **rule, **extra)
    rows = []
    if describe_rule(old) != describe_rule(new):
        rows.append({"label": old.name, "before": describe_rule(old), "after": describe_rule(new)})
    if old.name != new.name:
        rows.append({"label": "定时名字", "before": old.name, "after": new.name})
    if old.say != new.say:
        rows.append({"label": f"{new.name}要做的", "before": old.say, "after": new.say})
    back = {k: getattr(old, k) for k in ("every", "at", "weekday", "days", "monthday", "once", "between", "name", "say")}
    return Done(rows, f"改好了定时任务 #{new.id}「{new.name}」：{describe_rule(new)}",
                lambda: sched.change(job_id, **back) if sched.store.get(job_id) else None)


def _switch(ctx, a: dict, on: bool) -> Done:
    sched, job_id, old = _job(ctx, a)
    if old.on == on:
        return Done([], f"「{old.name}」已经{'开着' if on else '暂停'}了")
    sched.change(job_id, on=on)
    return Done([{"label": old.name, "before": "开着" if old.on else "暂停", "after": "开着" if on else "暂停"}],
                f"{'恢复' if on else '暂停'}了定时任务 #{job_id}「{old.name}」",
                lambda: sched.change(job_id, on=old.on) if sched.store.get(job_id) else None)


ONLY_ID = {"properties": {"id": ID}, "required": ["id"]}


@command("schedule.pause", "暂停定时任务", params=ONLY_ID)
def pause(ctx, a: dict) -> Done:
    return _switch(ctx, a, False)


@command("schedule.resume", "恢复定时任务", params=ONLY_ID)
def resume(ctx, a: dict) -> Done:
    return _switch(ctx, a, True)


@command("schedule.delete", "删掉定时任务", risk="delete", params=ONLY_ID)
def delete(ctx, a: dict) -> Done:
    sched, job_id, old = _job(ctx, a)
    sched.delete(job_id)
    return Done([{"label": "删掉定时", "before": old.name, "after": ""}], f"删掉了定时任务 #{job_id}「{old.name}」",
                lambda: sched.add(old.name, old.say, old.on, **{k: getattr(old, k) for k in RULE_KEYS}))
