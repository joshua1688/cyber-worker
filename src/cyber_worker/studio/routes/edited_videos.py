"""视频页「剪好的视频」接口：列表、播放、封面、剪辑计划（核对视图用）、原片（核对时切到原片）、删除、在文件夹中显示。
文件在 user_data/edits/：每个剪好的视频一个文件夹（automation/media/auto_edit）：<名字>.mp4 + cover.jpg + edit.json + info.json。
编号是文件夹名（相对 edits/）。"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from cyber_worker.automation.media import library, watch_stats
from cyber_worker.automation.media.auto_edit import covers, removals
from cyber_worker.automation.media.library import MEDIA_EXT
from cyber_worker.studio.routes.edit import studio
from cyber_worker.studio.routes.recordings import reveal

router = APIRouter(prefix="/api/edits")
PLAN = "edit.json"
COVER = "cover.jpg"


def root_of(request: Request) -> Path:
    return library.edits_root(studio(request).user_data / "videos")


def folder_of(request: Request, rid: str) -> Path:
    root = root_of(request).resolve()
    path = (root / rid).resolve()
    if not path.is_relative_to(root) or path == root or not path.is_dir():
        raise HTTPException(404, "这个剪好的视频不在了，可能已经删掉")
    return path


def video_in(folder: Path) -> Path:
    found = library.video_in(folder)
    if found is None:
        raise HTTPException(404, "这个剪好的视频不在了，可能已经删掉")
    return found


def _plan(folder: Path) -> dict:
    try:
        plan = json.loads((folder / PLAN).read_text(encoding="utf-8"))
        return {**plan, "removed": removals.of_plan(plan)}
    except (OSError, ValueError):
        return {}


def _source(request: Request, plan: dict) -> Path | None:
    """原片还在、而且在工作室的数据文件夹里（下载的视频、助手的录像）才给。"""
    src = Path(str(plan.get("source") or ""))
    data = studio(request).user_data.resolve()
    try:
        src = src.resolve()
    except OSError:
        return None
    if not src.is_file() or src.suffix.lower() not in MEDIA_EXT or not src.is_relative_to(data):
        return None
    return src


def _item(request: Request, folder: Path) -> dict | None:
    video = library.video_in(folder)
    if video is None:
        return None
    plan = _plan(folder)
    try:
        meta = json.loads(library.info_of(video).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    counts: dict[str, int] = {}
    for r in plan.get("removed") or []:
        counts[r.get("kind", "")] = counts.get(r.get("kind", ""), 0) + 1
    return {"id": folder.name, "title": meta.get("title") or folder.name, "at": meta.get("at", ""),
            "seconds": plan.get("kept", 0), "source_seconds": plan.get("duration", 0), "counts": counts,
            "bytes": video.stat().st_size, "thumb": (folder / COVER).is_file(),
            "cover_at": int(cover.stat().st_mtime) if (cover := folder / library.WIDE_COVER).is_file() else 0,
            "source": _source(request, plan) is not None,
            "cover_title": " ".join(covers.current(made).lines) if (made := covers.load(folder)) else "",
            "watch": watch_stats.summary(watch_stats.file_of(video), plan.get("kept"))}


@router.get("")
def list_edits(request: Request):
    root = root_of(request)
    folders = [p for p in root.iterdir() if p.is_dir()] if root.is_dir() else []
    folders.sort(key=lambda p: p.stat().st_mtime, reverse=True)  # 最新剪好的在前
    return {"items": [it for it in (_item(request, f) for f in folders) if it]}


@router.get("/file/{rid:path}")
def file(request: Request, rid: str):
    return FileResponse(video_in(folder_of(request, rid)))


@router.get("/thumb/{rid:path}")
def thumb(request: Request, rid: str):
    folder = folder_of(request, rid)
    cover = next((p for p in (folder / library.WIDE_COVER, folder / COVER) if p.is_file()), folder / COVER)
    if not cover.is_file():
        raise HTTPException(404, "没有封面")
    return FileResponse(cover, media_type="image/jpeg")


@router.get("/plan/{rid:path}")
def plan(request: Request, rid: str):
    """核对视图用：剪辑计划（每一处剪了什么、在剪后的第几秒）、标题、原片能不能放。"""
    folder = folder_of(request, rid)
    data = _plan(folder)
    item = _item(request, folder) or {}
    return {**data, "id": folder.name, "title": item.get("title", folder.name), "source_ok": item.get("source", False)}


@router.get("/source/{rid:path}")
def source(request: Request, rid: str):
    src = _source(request, _plan(folder_of(request, rid)))
    if src is None:
        raise HTTPException(404, "原片不在了，可能已经删掉")
    return FileResponse(src)


@router.delete("/{rid:path}")
def delete(request: Request, rid: str):
    """删掉剪好的视频：整个文件夹挪进回收站。原片不动。"""
    library.trash(folder_of(request, rid))
    return {"ok": True}


class RevealBody(BaseModel):
    id: str | None = None  # 空 = 打开「剪好的视频」文件夹


@router.post("/reveal")
def reveal_route(request: Request, body: RevealBody):
    if body.id:
        reveal(video_in(folder_of(request, body.id)))
    else:
        root = root_of(request)
        root.mkdir(parents=True, exist_ok=True)
        reveal(root)
    return {"ok": True}
