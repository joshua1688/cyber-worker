"""审核页的接口：待审队列的列表、确认发送、不发。"""

from __future__ import annotations

import json
from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable
from cyber_worker.engine.style import guess_off

router = APIRouter(prefix="/api/review")
REPLY_PERSONA = "reply_persona.json"  # 人格页的设定里写回复要用的那几样（页面每次打开时送来）
TABS = {"todo": ("pending",), "sent": ("approved", "sending", "sent", "failed"), "no": ("rejected",)}


class Approve(BaseModel):
    text: str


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
    return {**asdict(item), "edited": item.edited}


@router.get("")
def items(request: Request):
    service = _service(request)
    out = {tab: [_item(i) for i in service.queue.items(statuses)] for tab, statuses in TABS.items()}
    return out


@router.post("/{item_id}/approve")
def approve(item_id: int, body: Approve, request: Request):
    try:
        return _item(_service(request).approve(item_id, body.text))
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
