"""审计页：一天做了哪些事、每一步、停在哪一步时的画面，和反馈用的打码截图。"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Request, Response

from cyber_worker.studio import feedback
from cyber_worker.studio.activity import Activity
from cyber_worker.studio.routes.edit import studio
from cyber_worker.studio.routes.settings import version_now

router = APIRouter(prefix="/api/tasks")
GONE = "这件事的记录已经不在了（可能被清掉了）：刷新一下页面"


def log_of(request: Request) -> Activity:
    return Activity(studio(request))


@router.get("/days")
def days(request: Request):
    return log_of(request).days()


@router.get("")
def tasks(request: Request, day: date):
    return {"tasks": log_of(request).day(day.isoformat())}


@router.get("/report")
def report(request: Request, id: str):
    """抹好隐私的报告（要问一次本机的模型，几秒到几十秒）。"""
    try:
        return feedback.report(studio(request), id, version_now())
    except KeyError as e:
        raise HTTPException(404, GONE) from e


@router.get("/group")
def group():
    """交流群的二维码和群号；还没设群是 {}。"""
    return feedback.group() or {}


@router.get("/{tid}")
def detail(request: Request, tid: str):
    try:
        return log_of(request).detail(tid)
    except KeyError as e:
        raise HTTPException(404, GONE) from e


@router.get("/{tid}/shot")
def shot(request: Request, tid: str, step: int, masked: bool = False):
    st = studio(request)
    try:
        jpg = feedback.frame(st, tid, step)
        if jpg is None:
            raise HTTPException(404, "这一步没有画面")
        if not masked:
            kind = "webp" if jpg[8:12] == b"WEBP" else "png" if jpg[1:4] == b"PNG" else "jpeg"
            return Response(jpg, media_type=f"image/{kind}")
        png, whole = feedback.masked(st, jpg, log_of(request).detail(tid)["steps"][step]["window"])
        return Response(png, media_type="image/png", headers={"X-Masked": "all" if whole else "private"})
    except KeyError as e:
        raise HTTPException(404, GONE) from e
    except (ValueError, RuntimeError) as e:
        raise HTTPException(409, str(e)) from e
