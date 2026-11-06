"""审核页的接口：待审队列的列表、确认发送、不发。"""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter(prefix="/api/review")
TABS = {"todo": ("pending",), "sent": ("approved", "sending", "sent", "failed"), "no": ("rejected",)}


class Approve(BaseModel):
    text: str


class Reject(BaseModel):
    reason: str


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
