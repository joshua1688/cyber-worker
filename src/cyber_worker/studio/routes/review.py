"""审核页的接口：待审队列的列表、确认发送、不发。"""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable
from cyber_worker.engine.style import guess_off

router = APIRouter(prefix="/api/review")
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
