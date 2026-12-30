"""审核页的接口：待审队列的列表、确认发送、不发。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from cyber_worker.automation.agent.tools.post import PostError, kind_of, preview_path
from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable
from cyber_worker.engine.review import meta_of
from cyber_worker.engine.style import guess_off
from cyber_worker.engine.wingman import STAGES

router = APIRouter(prefix="/api/review")
REPLY_PERSONA = "reply_persona.json"  # 人格页的设定里写回复要用的那几样（页面每次打开时送来）
TABS = {"todo": ("pending",), "sent": ("approved", "sending", "sent", "failed"), "no": ("rejected",)}


class Approve(BaseModel):
    text: str | None = None  # 不给就用卡片上改过的或原稿
    now: bool = False  # 代聊的条目：不等了，现在就发
    at: str = ""  # 定时发
    title: str | None = None
    tags: list[str] | None = None


class Edit(BaseModel):
    text: str | None = None
    title: str | None = None
    tags: list[str] | None = None


UPLOADS = "review_media"  # 审核页、聊天卡片上 ＋ 传上来的图和视频
UPLOAD_MAX = 500 << 20


class Reject(BaseModel):
    reason: str


class StyleGuess(BaseModel):
    draft: str
    style: dict = {}


def _service(request: Request):
    service = request.app.state.studio.review
    if service is None:
        raise HTTPException(503, "这里没有接审核")
    return service


def _item(item) -> dict:
    return {**asdict(item), "edited": item.edited, "meta": meta_of(item)}


@router.get("")
def items(request: Request):
    service = _service(request)
    out = {tab: [_item(i) for i in service.queue.items(statuses)] for tab, statuses in TABS.items()}
    return out


@router.get("/wingman")
def wingman_people(request: Request):
    """代聊的人：审核页「代聊」那一栏。"""
    book = getattr(request.app.state.studio, "wingman", None)
    people = book.people() if book else []
    service = request.app.state.studio.review
    held: dict[str, str] = {}  # 谁 → 留着的开头什么时候拿出来
    for item in (service.queue.items(("held",)) if service else []):
        m = meta_of(item)
        held.setdefault(str(m.get("wingman", "")), str(m.get("show_at", "")))
    return {"stages": list(STAGES), "people": [
        {"who": p.who, "app": p.app, "on": p.on, "stage": p.stage, "goal": p.goal, "since": p.since,
         "signals": p.last.get("signals", ""), "move": p.last.get("move", ""), "trend": p.last.get("trend", 0),
         "at": p.last.get("at", ""), "held": held.get(p.who, ""), "auto": p.auto, "aside": p.stepped_aside(),
         "notes": p.notes[::-1], "about": p.about} for p in people]}


@router.post("/{item_id}/approve")
def approve(item_id: int, body: Approve, request: Request):
    try:
        edits = {k: v for k, v in (("title", body.title), ("tags", body.tags)) if v is not None}
        return _item(_service(request).approve(item_id, body.text, at_once=body.now, at=body.at, edits=edits or None))
    except KeyError as e:
        raise HTTPException(404, "没有这一条") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/{item_id}/edit")
def edit(item_id: int, body: Edit, request: Request):
    """卡片上改的字、标题、话题：先存着（final），点发的时候用它。"""
    try:
        return _item(_service(request).edit(item_id, text=body.text, title=body.title, tags=body.tags))
    except KeyError as e:
        raise HTTPException(404, "没有这一条") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/{item_id}/file")
def item_file(item_id: int, request: Request, of: str = "media", n: int = 0):
    """这一条配的图 / 视频（of=media），或者评论的那条的配图（of=post）：只给条目里记着的文件。"""
    item = _service(request).queue.get(item_id)
    path = preview_path(meta_of(item), of, n) if item else None
    if path is None:
        raise HTTPException(404, "这个文件不在了")
    return FileResponse(path)


@router.post("/{item_id}/media")
async def add_media(item_id: int, request: Request):
    """＋ 加一张图或一段视频：原始字节，文件名在 X-Name 里。存进 user_data/review_media，接在这一条后面。"""
    service = _service(request)
    name = unquote(request.headers.get("x-name", ""))
    ext = Path(name).suffix.lower()
    try:
        kind = kind_of(Path(name))
    except PostError as e:
        raise HTTPException(400, str(e)) from e
    data = await request.body()
    if not data or len(data) > UPLOAD_MAX:
        raise HTTPException(400, f"文件是空的或太大（超过 {UPLOAD_MAX >> 20} MB）")
    folder = request.app.state.studio.user_data / UPLOADS
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{hashlib.sha1(data).hexdigest()[:16]}{ext}"
    path.write_bytes(data)
    try:
        item = service.queue.get(item_id)
        media = [*(meta_of(item).get("media") or []), {"kind": kind, "path": str(path)}] if item else []
        return _item(service.edit(item_id, media=media))
    except KeyError as e:
        raise HTTPException(404, "没有这一条") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/{item_id}/reject")
def reject(item_id: int, body: Reject, request: Request):
    try:
        return _item(_service(request).reject(item_id, body.reason))
    except KeyError as e:
        raise HTTPException(404, "没有这一条") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


class ReplyPersonaBody(BaseModel):
    name: str = ""
    style: str = ""
    interests: str = ""
    boundaries: str = ""
    never: list[str] = []
    max_chars: int = 30


@router.put("/persona")
def reply_persona(body: ReplyPersonaBody, request: Request):
    """人格页里写回复要用的几样（名字、说话方式、兴趣、雷区、不理的人）：页面打开时送来，自动拟回复时用。"""
    path = request.app.state.studio.user_data / REPLY_PERSONA
    data = {**body.model_dump(), "max_chars": max(10, min(120, body.max_chars))}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return {"ok": True}


@router.post("/style-guess")
def style_guess(body: StyleGuess, request: Request):
    """「不像我」又没改字：问模型是个性里哪一条不对。没接模型、连不上都当看不出来。"""
    llm = request.app.state.studio.app.llm
    if llm is None or not llm.model:
        return {"row": None}
    try:
        got = guess_off(llm, body.draft, body.style)
    except (LLMError, LLMUnavailable, LLMTooLong):
        got = None
    return {"row": got[0], "dir": got[1]} if got else {"row": None}
