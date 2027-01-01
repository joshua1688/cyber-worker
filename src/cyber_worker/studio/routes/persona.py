"""人格（存在 state.db）和助手改设置的撤销。

人格页、每个页面的 growth.js 都读它：打开页面拉一次，人格页改了整份存回来；助手改了推 persona 事件，页面再拉。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from cyber_worker.engine import own_words
from cyber_worker.engine.ports.llm import LLMError, LLMTooLong, LLMUnavailable
from cyber_worker.studio.routes.edit import studio

router = APIRouter()
log = logging.getLogger(__name__)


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


class AskedQuestion(BaseModel):
    id: str
    q: str
    options: list[str]


class OwnWords(BaseModel):
    text: str = Field(max_length=20_000)
    questions: list[AskedQuestion] = Field(max_length=20)
    likes: list[str] = Field(max_length=40)


@router.post("/api/persona/own-words")
def own_words_read(body: OwnWords, request: Request):
    """人格测试「贴几句你说过的话」：接着的模型从话里看出来的选项。没接模型、太慢、出错是 seen: null，页面用自己的简单办法。"""
    llm = getattr(studio(request).app, "llm", None)
    got = None
    if llm is not None and body.text.strip():
        try:
            got = own_words.read(llm, body.text, [own_words.Question(x.id, x.q, tuple(x.options)) for x in body.questions],
                                 body.likes)
        except (LLMTooLong, LLMUnavailable, LLMError) as e:
            log.warning("own words not read: %s", e)
    return {"seen": None if got is None else {"answers": got.answers, "likes": got.likes, "child": got.child}}


@router.post("/api/growth/claim")
def claim_xp(request: Request, sound: bool = False):
    """做成的事给的修为：页面领走（只给一个页面），加进人格、放动画。sound：这个页面现在放得出声音。
    rang：提示音刚由工作室放过，动画就不再响一次。"""
    book = getattr(studio(request), "growth", None)
    if book is None:
        return {"gains": [], "rang": False}
    gains = book.claim()
    if gains and sound and book.sound is not None:
        book.sound.hold()
    return {"gains": gains, "rang": book.sound is not None and book.sound.just_rang()}


@router.post("/api/growth/quiet")
def quiet(request: Request):
    """有页面正在放视频：这次做完不响。"""
    book = getattr(studio(request), "growth", None)
    if book is not None and book.sound is not None:
        book.sound.hold()
    return {"ok": True}


@router.post("/api/actions/undo/{change_id}")
def undo(change_id: str, request: Request):
    """「设置改了」卡片上的「撤销」：改回去，卡片标成已撤销。"""
    st = studio(request)
    try:
        undone = st.actions.undo(change_id)
    except (OSError, ValueError) as e:  # 比如删掉的视频在回收站里已经没有了
        raise HTTPException(409, str(e)) from e
    if not undone:
        raise HTTPException(404, "这一次已经撤销过了，或者工作室重启过、撤销不了了")
    st.live.mark_card(change_id, undone=True)
    return {"ok": True}
