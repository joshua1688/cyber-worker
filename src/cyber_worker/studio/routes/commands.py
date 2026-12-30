"""命令的两个接口：页面按钮调后台命令（data-command）、页面做完页面命令后的回执。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/commands")


class RunBody(BaseModel):
    id: str
    args: dict = {}


class AckBody(BaseModel):
    key: str
    ok: bool = True
    error: str = ""
    say: str = ""


@router.post("/run")
def run(body: RunBody, request: Request):
    """按钮点的：你自己点的就是确认，不再问。页面命令平时由页面自己做；手机上点的（「在电脑上放」）
    从这里转给电脑上开着的页面做。"""
    reg = studio(request).actions
    action = reg.actions.get(body.id)
    if action is None:
        raise HTTPException(404, f"没有「{body.id}」这条命令")
    try:
        got = reg.run(body.id, body.args, clicked=True)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    card = got.get("card") or {}
    return {"say": got["say"], **({"data": got["data"]} if got.get("data") else {}),
            **({"undo": card["id"]} if card.get("undo") else {})}


@router.get("")
def catalog(request: Request):
    """有哪些命令（编号、说明、参数、风险、在哪做）：页面的契约检查和以后的命令面板用。"""
    reg = studio(request).actions
    return {"commands": [{"id": a.name, "title": a.title, "risk": a.risk, "scope": a.scope, "params": a.params,
                          "page": a.page}
                         for a in reg.actions.values()]}


class MissBody(BaseModel):
    key: str


@router.post("/miss")
def miss(body: MissBody, request: Request):
    """标签页收到了页面命令，但这一页做不了（不是那一页）：后台不用干等到超时。"""
    studio(request).actions.bridge.miss(body.key)
    return {"ok": True}


@router.post("/moving")
def moving(body: MissBody, request: Request):
    """标签页接下了页面命令，正在跳到能做的那一页，加载完再做。"""
    studio(request).actions.bridge.moving(body.key)
    return {"ok": True}


@router.post("/ack")
def ack(body: AckBody, request: Request):
    return {"ok": studio(request).actions.bridge.ack(body.key, body.ok, body.error, body.say)}
