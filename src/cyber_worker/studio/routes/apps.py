"""应用总览、应用首页：每个应用（QQ、微信…）和它的流程；删除 / 撤销删除整个应用。流程的增删改走 edit / record。"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Request
from pydantic import BaseModel

from cyber_worker.studio.routes.edit import studio
from cyber_worker.studio.routes.monitors import app_monitors

router = APIRouter(prefix="/api")


class Restore(BaseModel):
    trash: str


@router.get("/apps")
def list_apps(request: Request):
    """每个应用带上它的监控；流程带上有几个监控在用它读（卡片上的「N 个监控在用」）。"""
    st = studio(request)
    apps = st.apps(date.today())
    for a in apps:
        a["monitors"] = app_monitors(st, a["platform"], date.today())
        for f in a["flows"]:
            f["monitors"] = sum(m["flow"] == f["stem"] for m in a["monitors"])
    return apps


@router.delete("/apps/{platform}")
def delete_app(platform: str, request: Request):
    """删除整个应用：挪进回收站，返回回收站里的名字（撤销用）。"""
    return studio(request).delete_app(platform)


@router.post("/apps/restore")
def restore_app(body: Restore, request: Request):
    return {"platform": studio(request).restore_app(body.trash)}
