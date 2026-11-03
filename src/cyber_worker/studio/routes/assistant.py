"""助手窗 / 直播窗：现在只有音效（直播窗开着时才由页面发来）。接上模型和虚拟屏后，任务也从这里走。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/assistant")


class SoundEvent(BaseModel):
    kind: Literal["click", "key", "type"]
    label: str = ""
    text: str = ""


@router.post("/sound")
def sound(ev: SoundEvent, request: Request):
    """放现有的操作音效，跟「操作音效」设置走；只放声音，不画真实屏幕上的特效。"""
    effects = studio(request).app.effects
    if effects is None or not effects.sound_enabled:
        return {"played": False}
    effects.sound.play(ev.kind, label=ev.label, text=ev.text, button="left")
    return {"played": True}
