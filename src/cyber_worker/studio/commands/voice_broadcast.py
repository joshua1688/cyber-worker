"""语音播报有哪些声音可以换（换声音、语速、开关都走 setting.set）。"""
from __future__ import annotations

from cyber_worker.engine.voice_cast import VOICES
from cyber_worker.studio.commands import state
from cyber_worker.studio.routes.settings import voice_now


@state("voices", "语音播报能选的声音：名字、男女、风格")
def show(ctx) -> str:
    now = voice_now(ctx.st).name
    return "\n".join(f"- {v.name}（{v.sex}，{v.style}）{'，正在用' if v.name == now else ''}" for v in VOICES)
