"""设置 › 功能组件：按功能列出要在这台电脑上跑的小模型，下载 / 停下 / 删掉。
助手做事时问过你再下的，也走同一个模型架子（infra/models.Shelf），所以这里看得到它正在下。"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Request

from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/models")


@dataclass(frozen=True)
class Feature:
    id: str
    icon: str
    title: str
    text: str           # 一句话：能干什么
    keys: tuple[str, ...]  # 要哪几个模型（infra/models.MODELS）


FEATURES = (  # 从上到下按重要程度排
    Feature("video", "🎬", "视频分析", "把视频切成镜头、把说的话转成文字、分出谁在说话", ("shots", "speech", "speakers")),
    Feature("see", "🖼️", "以图搜图", "看出两张图是不是同样的内容", ("dino",)),
    Feature("look", "🔍", "文字搜图", "在分析过的视频里，用一句话描述找画面", ("clip",)),
    Feature("stickers", "😏", "聊天发表情包", "按聊天的意思挑表情包", ("bge",)),
)


def _shelf(request: Request):
    shelf = getattr(studio(request), "models", None)
    if shelf is None:
        raise HTTPException(503, "模型架子还没准备好，过一会儿再试")
    return shelf


def _feature(fid: str) -> Feature:
    for f in FEATURES:
        if f.id == fid:
            return f
    raise HTTPException(404, "没有这个功能")


def _row(shelf, f: Feature) -> dict:
    return {"id": f.id, "icon": f.icon, "title": f.title, "text": f.text, **shelf.status(f.keys)}


@router.get("")
def list_models(request: Request):
    shelf = _shelf(request)
    return {"features": [_row(shelf, f) for f in FEATURES], "used": shelf.used()}


@router.post("/{fid}")
def download(fid: str, request: Request):
    shelf, f = _shelf(request), _feature(fid)
    shelf.start(f.keys)
    return _row(shelf, f)


@router.post("/{fid}/cancel")
def cancel(fid: str, request: Request):
    shelf, f = _shelf(request), _feature(fid)
    shelf.cancel(f.keys)
    return _row(shelf, f)


@router.delete("/{fid}")
def remove(fid: str, request: Request):
    shelf, f = _shelf(request), _feature(fid)
    shelf.remove(f.keys)
    return _row(shelf, f)
