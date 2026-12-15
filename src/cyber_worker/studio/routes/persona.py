"""人格（存在 state.db）和助手改设置的撤销。

人格页、每个页面的 growth.js 都读它：打开页面拉一次，人格页改了整份存回来；助手改了推 persona 事件，页面再拉。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from cyber_worker.studio.routes.edit import studio

router = APIRouter()


class PersonaBody(BaseModel):
    persona: dict | None = None
    origin: str = ""  # 哪个页面存的：推回来的事件里带着，那个页面自己不用再拉


@router.get("/api/persona")
def get_persona(request: Request):
    return {"persona": studio(request).persona.get()}


@router.put("/api/persona")
def put_persona(body: PersonaBody, request: Request):
    book = studio(request).persona
    if body.persona is None:
        book.store.save([])
        book._publish({"type": "persona", "origin": body.origin})
    else:
        book.put(body.persona, body.origin)
    return {"ok": True}


@router.post("/api/growth/claim")
def claim_xp(request: Request):
    """做成的事给的修为：页面领走（只给一个页面），加进人格、放动画。"""
    book = getattr(studio(request), "growth", None)
    return {"gains": book.claim() if book is not None else []}


@router.post("/api/actions/undo/{change_id}")
def undo(change_id: str, request: Request):
    """「设置改了」卡片上的「撤销」：改回去，卡片标成已撤销。"""
    st = studio(request)
    try:
        undone = st.actions.undo(change_id)
    except (OSError, ValueError) as e:  # 比如删掉的视频在废纸篓里已经没有了
        raise HTTPException(409, str(e)) from e
    if not undone:
        raise HTTPException(404, "这一次已经撤销过了，或者工作室重启过、撤销不了了")
    st.live.mark_card(change_id, undone=True)
    return {"ok": True}
