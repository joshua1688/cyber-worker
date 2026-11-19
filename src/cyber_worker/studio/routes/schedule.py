"""定时页的接口：列出定时任务（带待审核几条）、开关、删除。新建和改规则走助手（在聊天里说一句）。"""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from cyber_worker.engine.schedule import describe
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
