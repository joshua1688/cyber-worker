"""分享窗口要的平台清单，和聊天里那张「等你点发布」卡片现在的状态。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from cyber_worker.automation.agent.tools.post import preview_path
from cyber_worker.engine.review import card_of, meta_of
from cyber_worker.engine.voice import platforms
from cyber_worker.engine.voice.occasions import WRITTEN

router = APIRouter(prefix="/api/share")
CHATS = ("微信", "QQ")  # 发给人、发到群


@router.get("/platforms")
def listed():
    """视频、图片各能发到哪：先是发给人、发到群的聊天软件，再是平台。"""
    chats = [{"name": n, "short": n, "icon": n, "chat": True, "title": 0, "tags": False, "max": 500, "audiences": []}
             for n in CHATS]
    return {kind: [*chats, *({"name": p.name, "short": platforms.SHORT.get(p.name, p.name), "icon": p.app or p.name,
                    "title": p.title_max if p.title else 0, "tags": p.tags, "max": p.max_chars, "audiences": list(p.audiences)}
                   for p in (platforms.form(q.name, [kind]) for q in platforms.shareable(kind)))] for kind in ("video", "image")}


def _item(item_id: int, request: Request):
    service = request.app.state.studio.review
    item = service.queue.get(item_id) if service else None
    if item is None or meta_of(item).get("occasion") not in WRITTEN:
        raise HTTPException(404, "没有这一条")
    return item


@router.get("/card/{item_id}")
def card(item_id: int, request: Request):
    item = _item(item_id, request)
    where = platforms.find(str(meta_of(item).get("platform") or ""))
    return {**card_of(item), "status": item.status, "result": item.result, "icon": where.app or where.name,
            "short": platforms.SHORT.get(where.name, where.name)}


@router.get("/card/{item_id}/pic")
def picture(item_id: int, request: Request, n: int = 0):
    """卡片上的第 n 张图：图片自己，视频用封面。"""
    meta = meta_of(_item(item_id, request))
    media = meta.get("media") or []
    path = preview_path(meta, "cover" if 0 <= n < len(media) and media[n].get("kind") == "video" else "media", n)
    if path is None:
        raise HTTPException(404, "这个文件不在了")
    return FileResponse(path)
