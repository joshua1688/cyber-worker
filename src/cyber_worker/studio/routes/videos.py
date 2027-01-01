"""视频页「下载的视频」接口：下载队列（一次贴好几个链接，一个接一个下）、列表、播放、缩略图、删除、在文件夹中显示。
文件在 user_data/videos/：每个视频一个文件夹（automation/media/library.py）：视频 + info.json + cover.jpg，
助手分析过的还有 shots/、grid.jpg、transcript.md、brief.json。视频的编号是「文件夹/文件名」。"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from cyber_worker.automation.agent.tools.media import video_card
from cyber_worker.automation.media import disk, library, parse_service, watch_stats
from cyber_worker.automation.media.cover import shot_cover
from cyber_worker.automation.media.download_queue import DownloadQueue
from cyber_worker.automation.media.episodes import numbers_of
from cyber_worker.automation.media.library import MEDIA_EXT
from cyber_worker.studio.routes.edit import studio
from cyber_worker.studio.routes.recordings import downloads_dir, open_default, reveal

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


def resolve(request: Request, name: str) -> Path:
    root = root_of(request).resolve()
    path = (root / name).resolve()
    if not library.in_library(root, path) or path.suffix.lower() not in MEDIA_EXT or not path.exists():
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
    series = library.series_of(video)
    return {"id": library.video_id(video), "title": meta.get("title") or video.stem, "url": meta.get("url") or "",
            "series": series.name if series else "", "series_title": library.series_title(series) if series else "",
            "seconds": meta.get("seconds"), "height": meta.get("height"), "width": meta.get("width"),
            "at": meta.get("at") or "", "bytes": video.stat().st_size, "thumb": library.cover_of(video).exists() or shots > 0,
            "shots": shots, "path": str(video), "origin": meta.get("origin") or {},
            "watch": watch_stats.summary(watch_stats.file_of(video), meta.get("seconds")),
            "cover_at": int(library.cover_of(video).stat().st_mtime) if library.picked_cover(video) else 0}


@router.get("")
def list_videos(request: Request):
    root = root_of(request)
    # 只列下完、检查过的（有 info.json）：正在下的还在下载队列里
    items = []
    for v in library.videos(root):
        try:
            items.append(_item(v))
        except FileNotFoundError:  # 列的同时正被删掉 / 挪走（删除、改名、撤销）：这一条跳过
            continue
    items.sort(key=lambda x: x["at"], reverse=True)
    series: dict[str, list[dict]] = {}
    for it in items:
        if it["series"]:
            series.setdefault(it["series"], []).append(it)
    for eps in series.values():  # 第几集：电脑和手机的选集、下一集都照这个排
        for it, n in zip(eps, numbers_of([(x["title"], x["at"]) for x in eps]), strict=True):
            it["ep"] = n
    return {"items": items, "queue": queue_of(request).snapshot()}


@router.get("/storage")
def storage(request: Request):
    """视频放的那块磁盘还剩多少：level ok / low / full（页面上露出磁盘那一段、快满时提醒）。"""
    left, total = disk.usage(root_of(request))
    return {"free": left, "total": total, "level": disk.level(left)}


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
    from cyber_worker.automation.media.video_fetch import SNIFF_DIR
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
    return FileResponse(resolve(request, name))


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


@router.get("/card/{name:path}")
def analysis_card(request: Request, name: str):
    """分析过的视频：分镜和文字稿的卡片数据（和助手聊天里那张一样），视频页 ⋯「看分镜和文字稿」直接打开，不重新分析。"""
    video = resolve(request, name)
    brief = library.load_json(video.parent, library.BRIEF)
    if not brief or not brief.get("shots"):
        raise HTTPException(404, "这个视频还没做过视频分析")
    done = {**brief, "speech_ok": bool(brief.get("speech", True))}
    return video_card(done, video.parent, root_of(request), library.load_json(video.parent, library.SUMMARY) or None)


@router.get("/thumb/{name:path}")
def thumb(request: Request, name: str):
    """封面：拆过分镜的用第一个有画面的分镜图，否则用下载时存的 cover.jpg。"""
    video = resolve(request, name)
    if library.picked_cover(video):
        return FileResponse(library.cover_of(video), media_type="image/jpeg")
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
    video = resolve(request, name)
    title = " ".join(body.title.split())[:200]
    try:
        new = rename_video(root_of(request), video, title)
        tell_moved(studio(request), video, new)
    except ValueError as e:
        raise HTTPException(409 if "下载" in str(e) else 400, str(e)) from e
    studio(request).hub.publish({"type": "video_queue"})  # 别的页面跟着刷新
    return {"id": library.video_id(new), "title": title}


def tell_moved(st, old: Path, new: Path) -> None:
    """视频改了名、换了文件夹：聊天记录里的卡片和开着的页面跟着换成新位置。"""
    old, new = old.resolve(), new.resolve()
    if old == new:
        return
    st.live.video_moved(old, new)
    root = (st.user_data / "videos").resolve()
    st.hub.publish({"type": "video_moved", "from": old.parent.relative_to(root).as_posix(),
                    "to": new.parent.relative_to(root).as_posix(), "name": new.stem})


def rename_video(root: Path, video: Path, title: str) -> Path:
    """改一个下载的视频的名字（页面的重命名、助手的 video.rename 都走这里）。"""
    from cyber_worker.automation.media.video_fetch import safe_name
    title = " ".join(title.split())[:200]
    if not title:
        raise ValueError("名字不能是空的")
    if any(p.name.endswith((".part", ".hls", ".mux")) for p in video.parent.iterdir()):
        raise ValueError("这个视频还在下载，下完再改名")
    return library.rename(root, video, safe_name(title), title)


@router.delete("/{name:path}")
def delete(request: Request, name: str):
    """删掉视频：整个文件夹（视频、封面、信息、分析结果）挪进回收站。"""
    remove_video(resolve(request, name))
    return {"ok": True}


def remove_video(video: Path) -> tuple[Path | None, Path]:
    """删一个下载的视频和它的一切（页面的删除、助手的 video.delete 都走这里）：整个文件夹挪进回收站；
    剧集里的最后一集连空了的剧集文件夹一起。返回（它在回收站里的位置，原来的位置），撤销用；
    没有回收站、直接删了 = (None, 原来的位置)。"""
    folder = library.holder_of(video)
    return library.trash(folder), folder


class RevealBody(BaseModel):
    id: str | None = None   # 空 = 打开「下载的视频」文件夹
    folder: str | None = None  # 视频分析的结果文件夹（相对视频文件夹）
    file: str | None = None    # 视频文件夹里的一个文件（分镜图、网格图）：在文件夹里选中它


@router.post("/reveal")
def reveal_route(request: Request, body: RevealBody):
    if body.file:
        reveal(_image(request, body.file))
    elif body.folder:
        path = _inside(request, body.folder)
        if not path.is_dir():
            raise HTTPException(404, "这个文件夹不在了，可能已经删掉")
        reveal(path)
    elif body.id:
        reveal(resolve(request, body.id).parent)  # 打开这个视频的文件夹
    else:
        root = root_of(request)
        root.mkdir(parents=True, exist_ok=True)
        reveal(root)
    return {"ok": True}


def _image(request: Request, rel: str) -> Path:
    """视频文件夹里的一张图（分镜图、网格图）。"""
    path = _inside(request, rel)
    if not path.is_file() or path.suffix.lower() not in IMAGE_EXT:
        raise HTTPException(404, "这张图不在了，可能已经删掉")
    return path


def _video_of(request: Request, rel: str) -> Path:
    """一张图所在的视频：视频库里「名字/……」那个文件夹里的视频文件。"""
    root = root_of(request).resolve()
    parts = Path(rel).parts
    folder = root / parts[0] if parts else root
    if parts[1:] and library.is_series(folder):  # 剧集里的一集：再往里一层
        folder = folder / parts[1]
    video = library.video_in(folder)
    if video is None:
        raise HTTPException(404, "这个视频不在视频库里了，可能已经删掉")
    return video


class FileBody(BaseModel):
    file: str


@router.post("/open-file")
def open_file(request: Request, body: FileBody):
    """用默认程序打开一张图（图片查看器的「用默认程序打开」）。"""
    open_default(_image(request, body.file))
    return {"ok": True}


@router.post("/cover")
def set_cover(request: Request, body: FileBody):
    """把一张分镜图设为视频封面。"""
    image = _image(request, body.file)
    library.set_cover(_video_of(request, body.file), image)
    studio(request).hub.publish({"type": "video_queue"})  # 视频页的卡片跟着换
    return {"ok": True}


class SaveItem(BaseModel):
    file: str
    name: str  # 存出来叫什么（不带扩展名）


class SaveBody(BaseModel):
    items: list[SaveItem]


@router.post("/save-copy")
def save_copy(request: Request, body: SaveBody):
    """把几张图另存一份到「下载」文件夹；重名的加 -2、-3。返回存下的文件名。"""
    import shutil

    from cyber_worker.automation.media.video_fetch import safe_name
    out = downloads_dir()
    sources = [_image(request, it.file) for it in body.items]
    saved = []
    try:
        out.mkdir(parents=True, exist_ok=True)
        for src, it in zip(sources, body.items, strict=True):
            stem = safe_name(it.name) or src.stem
            dest = out / f"{stem}{src.suffix}"
            k = 2
            while dest.exists():
                dest = out / f"{stem}-{k}{src.suffix}"
                k += 1
            shutil.copyfile(src, dest)
            saved.append(dest.name)
    except PermissionError as e:
        raise HTTPException(403, "没有权限写「下载」文件夹：在系统的隐私设置里允许本程序访问「下载」文件夹") from e
    return {"saved": saved}
