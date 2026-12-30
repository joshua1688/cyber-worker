"""图片库（截下来的图、show 卡片里的本机图片）：给页面看图，图片查看器的复制 / 另存 / 打开 / 在文件夹中显示。"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from cyber_worker.automation.media import captures
from cyber_worker.automation.media.video_fetch import safe_name
from cyber_worker.studio.routes.edit import studio
from cyber_worker.studio.routes.recordings import downloads_dir, open_default, reveal

router = APIRouter(prefix="/api/images")


def root_of(request: Request) -> Path:
    return studio(request).user_data / "captures"


def image(request: Request, rel: str) -> Path:
    """图片库里的一张图；跑到外面去的、不在了的一律 404。"""
    try:
        return captures.resolve(root_of(request), rel)
    except captures.CaptureError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/file/{rel:path}")
def file(request: Request, rel: str):
    return FileResponse(image(request, rel))


class FileBody(BaseModel):
    file: str


@router.post("/open-file")
def open_file(request: Request, body: FileBody):
    """用默认程序打开（预览 / 照片）。"""
    open_default(image(request, body.file))
    return {"ok": True}


@router.post("/reveal")
def reveal_route(request: Request, body: FileBody):
    """在文件夹中显示（访达 / 资源管理器里选中它）。"""
    reveal(image(request, body.file))
    return {"ok": True}


class SaveItem(BaseModel):
    file: str
    name: str  # 存出来叫什么（不带扩展名）


class SaveBody(BaseModel):
    items: list[SaveItem]


@router.post("/save-copy")
def save_copy(request: Request, body: SaveBody):
    """另存一份到「下载」文件夹；重名的加 -2、-3。返回存下的文件名。"""
    sources = [image(request, it.file) for it in body.items]
    try:
        saved = [captures.copy_to(src, downloads_dir(), safe_name(it.name) or src.stem).name
                 for src, it in zip(sources, body.items, strict=True)]
    except PermissionError as e:
        raise HTTPException(403, "没有权限写「下载」文件夹：在系统的隐私设置里允许本程序访问「下载」文件夹") from e
    return {"saved": saved}
