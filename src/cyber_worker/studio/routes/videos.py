"""视频页「下载的视频」接口：下载队列（一次贴好几个链接，一个接一个下）、列表、播放、缩略图、删除、在文件夹中显示。
文件在 user_data/videos/：每个视频一个文件夹（flow/media/library.py）：视频 + info.json + cover.jpg，
助手分析过的还有 shots/、grid.jpg、transcript.md、brief.json。视频的编号是「文件夹/文件名」。"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from cyber_worker.flow.media import library, parse_service
from cyber_worker.flow.media.cover import shot_cover
from cyber_worker.flow.media.download_queue import DownloadQueue
from cyber_worker.flow.media.library import MEDIA_EXT
from cyber_worker.studio.routes.edit import studio
from cyber_worker.studio.routes.recordings import reveal

router = APIRouter(prefix="/api/videos")


def root_of(request: Request) -> Path:
    return studio(request).user_data / "videos"


def queue_for(st) -> DownloadQueue:
    """视频页和助手共用的下载队列（第一次用时建）。"""
    q = getattr(st, "downloads", None)
    if q is None:
        q = st.downloads = DownloadQueue(st.user_data / "videos", lambda: st.hub.publish({"type": "video_queue"}),
                                         env=parse_service.env_for(st.user_data / parse_service.FILE))
    return q


def queue_of(request: Request) -> DownloadQueue:
    return queue_for(studio(request))


def _resolve(request: Request, name: str) -> Path:
    root = root_of(request).resolve()
    path = (root / name).resolve()
    if path.parent.parent != root or path.suffix.lower() not in MEDIA_EXT or not path.exists():
        raise HTTPException(404, "这个视频不在了，可能已经删掉")
    return path


def shots_of(video: Path) -> int:
    """助手把这个视频拆成了几个分镜（没拆过 = 0）。"""
    brief = video.parent / library.BRIEF
    try:
        shots = json.loads(brief.read_text(encoding="utf-8")).get("shots") or []
    except (OSError, ValueError):
        return 0
    return len([s for s in shots if not s.get("repeat")])


def _item(video: Path) -> dict:
    try:
        meta = json.loads(library.info_of(video).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    shots = shots_of(video)
    return {"id": f"{video.parent.name}/{video.name}", "title": meta.get("title") or video.stem, "url": meta.get("url") or "",
            "seconds": meta.get("seconds"), "height": meta.get("height"), "width": meta.get("width"),
            "at": meta.get("at") or "", "bytes": video.stat().st_size, "thumb": library.cover_of(video).exists() or shots > 0,
            "shots": shots}


@router.get("")
def list_videos(request: Request):
    root = root_of(request)
    # 只列下完、检查过的（有 info.json）：正在下的还在下载队列里
    items = [_item(v) for v in library.videos(root)]
    items.sort(key=lambda x: x["at"], reverse=True)
    return {"items": items, "queue": queue_of(request).snapshot()}


class DownloadBody(BaseModel):
    urls: list[str]


@router.post("/download")
def download(request: Request, body: DownloadBody):
    urls = [u.strip() for u in body.urls if u.strip()]
    bad = [u for u in urls if not u.lower().startswith(("http://", "https://"))]
    if not urls or bad:
        raise HTTPException(400, "每一行要是一个 http:// 或 https:// 开头的链接" if bad else "先贴一个视频链接")
    return {"added": queue_of(request).add(urls)}


class StopBody(BaseModel):
    id: str | None = None   # 空 = 全部停下


class PickBody(BaseModel):
    id: str
    urls: list[str]


@router.post("/pick")
def pick(request: Request, body: PickBody):
    """网页里找到好几个视频，用户挑好了：挑中的都开始下（视频页和助手聊天里的卡片都走这里）。"""
    try:
        return {"items": queue_of(request).pick(body.id, body.urls)}
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/sniff/{name}")
def sniff_thumb(request: Request, name: str):
    """挑视频时的缩略图（在视频目录的 .sniff 里）。"""
    from cyber_worker.flow.media.video_fetch import SNIFF_DIR
    if "/" in name or "\\" in name or not name.endswith(".jpg"):
        raise HTTPException(404, "没有这张图")
    path = root_of(request) / SNIFF_DIR / name
    if not path.is_file():
        raise HTTPException(404, "没有这张图")
    return FileResponse(path, media_type="image/jpeg")


@router.post("/stop")
def stop(request: Request, body: StopBody):
    queue_of(request).stop(body.id)
    return {"ok": True}


@router.get("/file/{name:path}")
def file(request: Request, name: str):
    return FileResponse(_resolve(request, name))


IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp")


def _inside(request: Request, rel: str) -> Path:
    """视频文件夹里的一个文件或文件夹（视频分析的分镜图、网格图）；跑到外面去的一律 404。"""
    root = root_of(request).resolve()
    path = (root / rel).resolve()
    if not path.is_relative_to(root) or path == root or not path.exists():
        raise HTTPException(404, "这个文件不在了，可能已经删掉")
    return path


@router.get("/brief/{rel:path}")
def brief_image(request: Request, rel: str):
    path = _inside(request, rel)
    if not path.is_file() or path.suffix.lower() not in IMAGE_EXT:
        raise HTTPException(404, "这个文件不在了，可能已经删掉")
    return FileResponse(path)


@router.get("/thumb/{name:path}")
def thumb(request: Request, name: str):
    """封面：拆过分镜的用第一个有画面的分镜图，否则用下载时存的 cover.jpg。"""
    video = _resolve(request, name)
    shot = shot_cover(video.parent)
    if shot is not None:
        return FileResponse(shot, media_type="image/jpeg")
    jpg = library.cover_of(video)
    if not jpg.exists():
        raise HTTPException(404, "没有缩略图")
    return FileResponse(jpg, media_type="image/jpeg")


class RenameBody(BaseModel):
    title: str


@router.patch("/{name:path}")
def rename(request: Request, name: str, body: RenameBody):
    """改视频名：文件夹、视频文件、标题一起改。返回新的视频编号（文件夹/文件名）。"""
    video = _resolve(request, name)
    title = " ".join(body.title.split())[:200]
    try:
        new = rename_video(root_of(request), video, title)
    except ValueError as e:
        raise HTTPException(409 if "下载" in str(e) else 400, str(e)) from e
    studio(request).hub.publish({"type": "video_queue"})  # 别的页面跟着刷新
    return {"id": f"{new.parent.name}/{new.name}", "title": title}


def rename_video(root: Path, video: Path, title: str) -> Path:
    """改一个下载的视频的名字（页面的重命名、助手的 video.rename 都走这里）。"""
    from cyber_worker.flow.media.video_fetch import safe_name
    title = " ".join(title.split())[:200]
    if not title:
        raise ValueError("名字不能是空的")
    if any(p.name.endswith((".part", ".hls", ".mux")) for p in video.parent.iterdir()):
        raise ValueError("这个视频还在下载，下完再改名")
    return library.rename(root, video, safe_name(title), title)


@router.delete("/{name:path}")
def delete(request: Request, name: str):
    """删掉视频：整个文件夹（视频、封面、信息、分析结果）挪进废纸篓。"""
    remove_video(_resolve(request, name))
    return {"ok": True}


def remove_video(video: Path) -> None:
    """删一个下载的视频和它的一切（页面的删除、助手的 video.delete 都走这里）：整个文件夹挪进废纸篓。"""
    library.trash(video.parent)


class RevealBody(BaseModel):
    id: str | None = None   # 空 = 打开「下载的视频」文件夹
    folder: str | None = None  # 视频分析的结果文件夹（相对视频文件夹）


@router.post("/reveal")
def reveal_route(request: Request, body: RevealBody):
    if body.folder:
        path = _inside(request, body.folder)
        if not path.is_dir():
            raise HTTPException(404, "这个文件夹不在了，可能已经删掉")
        reveal(path)
    elif body.id:
        reveal(_resolve(request, body.id).parent)  # 打开这个视频的文件夹
    else:
        root = root_of(request)
        root.mkdir(parents=True, exist_ok=True)
        reveal(root)
    return {"ok": True}
