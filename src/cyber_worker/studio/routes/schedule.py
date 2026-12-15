"""定时页的接口：列出定时任务（带待审核几条）、开关、删除、表单的「下次什么时候」；新建和改走命令。"""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from cyber_worker.engine.ports.schedule import Job
from cyber_worker.engine.schedule import check, describe, iso, next_after
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/schedule")


class Patch(BaseModel):
    on: bool


def _scheduler(request: Request):
    s = getattr(studio(request), "scheduler", None)
    if s is None:
        raise HTTPException(503, "这里没有接定时任务")
    return s


def job_json(job) -> dict:
    return {**asdict(job), "rule": describe(job)}


@router.get("")
def jobs(request: Request):
    s = _scheduler(request)
    review = studio(request).review
    pending = len(review.queue.items(("pending",))) if review is not None else 0
    return {"jobs": [job_json(j) for j in s.store.all()], "pending": pending}


@router.patch("/{job_id}")
def patch(job_id: int, body: Patch, request: Request):
    try:
        return job_json(_scheduler(request).change(job_id, on=body.on))
    except KeyError as e:
        raise HTTPException(404, "没有这个定时任务了") from e


@router.delete("/{job_id}")
def delete(job_id: int, request: Request):
    try:
        _scheduler(request).delete(job_id)
    except KeyError as e:
        raise HTTPException(404, "没有这个定时任务了") from e
    return {"ok": True}


class Preview(BaseModel):
    every_minutes: int = 0
    at: str = ""
    days: list[int] = []
    monthday: int = 0
    once: str = ""
    between: str = ""


@router.post("/preview")
def preview(body: Preview, request: Request):
    """表单还没建：照这样填，规则怎么念、下次什么时候。填得不对回 400 和一句怎么改。"""
    sched = _scheduler(request)
    try:
        rule = check(every=body.every_minutes, at=body.at, days=body.days, monthday=body.monthday,
                     once=body.once, between=body.between)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    job = Job(0, "", "", **rule)
    now = sched.now()
    nxt = next_after(job, now)
    if nxt is None or (rule["once"] and nxt <= now):
        raise HTTPException(400, "这个时间已经过了，选一个以后的时间")
    return {"rule": describe(job), "next_at": iso(nxt)}
