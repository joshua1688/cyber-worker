"""观看数据接口：播放器（电脑、手机）报看了多久、看到哪；存法和算法在 automation/media/watch_stats.py。"""
from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from cyber_worker.automation.media import watch_stats
from cyber_worker.studio.routes import edited_videos, recordings, videos

router = APIRouter(prefix="/api/watching")
Seconds = Annotated[float, Field(ge=0, le=1e7, allow_inf_nan=False)]
IMPORT_MAX = 500  # 浏览器里最多也就留这么多条


class Position(BaseModel):
    kind: Literal["dl", "cut", "rec"]
    id: str
    position: Seconds
    length: Seconds
    at: int = Field(ge=0)  # 毫秒


class Report(Position):
    session: str = Field(min_length=1, max_length=64)
    seconds: Seconds
    media_seconds: Seconds
    device: Literal["computer", "phone"] = "computer"


def _file(request: Request, kind: str, vid: str) -> Path:
    if kind == "rec":
        return watch_stats.file_of(recordings.resolve(request, vid), recording=True)
    if kind == "cut":
        return watch_stats.file_of(edited_videos.video_in(edited_videos.folder_of(request, vid)))
    return watch_stats.file_of(videos.resolve(request, vid))


@router.post("")
def report(request: Request, body: Report):
    file = _file(request, body.kind, body.id)
    try:
        watch_stats.record(file, body.session, seconds=body.seconds, media_seconds=body.media_seconds,
                           position=body.position, length=body.length, at_ms=body.at, device=body.device)
    except FileNotFoundError as e:  # 正好在改名、删
        raise HTTPException(404, "这个视频不在了，可能已经删掉") from e
    return {"ok": True}


@router.post("/positions")
def import_positions(request: Request, body: Annotated[list[Position], Field(max_length=IMPORT_MAX)]):
    """浏览器里以前记的「看到哪」。视频已经不在的跳过。"""
    done = 0
    for p in body:
        try:
            done += watch_stats.import_position(_file(request, p.kind, p.id), p.position, p.length, p.at)
        except (HTTPException, FileNotFoundError):
            continue
    return {"imported": done}
