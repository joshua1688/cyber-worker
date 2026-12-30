"""开发者用的检查，调试模式（设置 › 通用 › 开发者）开着才能用。"""
from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from cyber_worker.engine import attribution
from cyber_worker.engine.cite import Sources
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/debug")


class SourceIn(BaseModel):
    title: str = ""
    url: str
    text: str = ""


class Replay(BaseModel):
    answer: str
    own: str = ""
    sources: list[SourceIn] = Field(max_length=50)


@router.post("/attribution")
async def replay_attribution(body: Replay, request: Request):
    """拿存下来的回答和网页重做一次出处核对：只回结果，不改聊天记录。"""
    if not studio(request).app.config.studio.debug_mode:
        raise HTTPException(404, "先打开调试模式")
    sources = Sources()
    for s in body.sources:
        sources.add(s.title, s.url, s.text)
    began = time.monotonic()
    check = studio(request).live.check_sources
    if check is None:
        raise HTTPException(503, "出处核对没接上")
    found, fixed = await asyncio.to_thread(check, body.answer, sources, body.own)
    return {"sec": round(time.monotonic() - began, 1), "checked": [c.text for c in attribution.checkable(body.answer, body.own)],
            "found": [{"kind": f.kind, "text": f.claim.text, "fix": f.fix} for f in found], "answer": fixed}
