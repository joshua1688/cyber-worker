"""聊天里发的表情包：后台换好字的图（或者原图）。页面先发字，再来这里取图；没做好就等一会儿，等不到就不发。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

router = APIRouter(prefix="/api/stickers")
MADE_WAIT = 6.0  # 秒：页面自己只等 3 秒，这里多给一点，免得两边差一点点对不上


@router.get("/made/{key}")
async def made(key: str, request: Request):
    jobs = getattr(request.app.state.studio, "sticker_jobs", None)
    path = await run_in_threadpool(jobs.wait, key, MADE_WAIT) if jobs is not None else None
    if path is None or not path.is_file():
        raise HTTPException(404, "这张表情包没做出来")
    return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})
