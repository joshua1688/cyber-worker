"""应用总览、应用首页：每个应用（QQ、微信…）和它的工作流；删除 / 撤销删除整个应用。工作流的增删改走 edit / record。"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from cyber_worker.automation.schema import Workflow
from cyber_worker.studio.app_icons import MAX_BYTES
from cyber_worker.studio.routes.edit import studio
from cyber_worker.studio.routes.monitors import auto_summary

router = APIRouter(prefix="/api")


class Restore(BaseModel):
    trash: str


@router.get("/apps")
def list_apps(request: Request):
    """工作流带上自动运行的情况（卡片上的「新 N 条」、筛选「自动运行」）。"""
    st = studio(request)
    apps = st.apps(date.today())
    for a in apps:
        for f in a["workflows"]:
            path = st.workflow_path(f["id"])
            try:
                f["auto"] = auto_summary(st, path, Workflow.load(path), date.today())
            except Exception:  # noqa: BLE001 —— 读不出来的工作流不显示自动运行
                f["auto"] = None
    return apps


@router.get("/app-icon/{platform}")
def app_icon(platform: str, request: Request):
    """没有图标就 404，页面上留着文字头像。"""
    data = studio(request).app_icon(platform)
    if data is None:
        raise HTTPException(404, "这个应用还没有图标")
    return Response(data, media_type="image/png", headers={"Cache-Control": "no-cache"})


@router.get("/brand-icon/{name}")
def brand_icon(name: str, request: Request):
    """图标库里按名字找的官方图标（直播平台、聊天软件）；找不到 404，页面上换成通用图标。
    每次向服务端确认（ETag = 文件修改时间）：图标库换了图，页面刷新就是新的。"""
    from cyber_worker.studio import app_icons
    found = app_icons.find([name])
    if found is None:
        raise HTTPException(404, "图标库里没有")
    tag = f'"{found.stat().st_mtime_ns:x}"'
    headers = {"Cache-Control": "no-cache", "ETag": tag}
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers=headers)
    return Response(app_icons.bundled(found), media_type="image/png", headers=headers)


@router.put("/app-icon/{platform}")
async def set_app_icon(platform: str, request: Request):
    """请求体就是图片文件（和导入应用包一样，不用 multipart）。"""
    data = await request.body()
    if len(data) > MAX_BYTES:
        raise HTTPException(400, "图片太大了：换一张 5 MB 以内的")
    try:
        studio(request).set_app_icon(platform, data)
    except ValueError as e:
        raise HTTPException(400, "这个文件打不开：换一张 PNG 或 JPG 图片") from e
    return {"ok": True}


@router.delete("/app-icon/{platform}")
def reset_app_icon(platform: str, request: Request):
    studio(request).reset_app_icon(platform)
    return {"ok": True}


@router.delete("/apps/{platform}")
def delete_app(platform: str, request: Request):
    """删除整个应用：挪进回收站，返回回收站里的名字（撤销用）。"""
    return studio(request).delete_app(platform)


@router.post("/apps/restore")
def restore_app(body: Restore, request: Request):
    return {"platform": studio(request).restore_app(body.trash)}
