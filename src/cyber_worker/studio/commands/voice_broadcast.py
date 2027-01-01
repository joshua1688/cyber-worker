"""语音播报：有哪些声音可以换（声音、语速走 setting.set）；电脑、手机哪边念。"""
from __future__ import annotations

from cyber_worker.engine.voice_cast import VOICES
from cyber_worker.studio.commands import Done, command, state
from cyber_worker.studio.commands.setting import SETTINGS, need_voice
from cyber_worker.studio.routes.settings import apply, voice_now

BOTH = frozenset({"computer", "phone"})
NAMES = SETTINGS["voice_device"][1] or {}


@state("voices", "语音播报能选的声音：名字、男女、风格")
def show(ctx) -> str:
    now = voice_now(ctx.st).name
    return "\n".join(f"- {v.name}（{v.sex}，{v.style}）{'，正在用' if v.name == now else ''}" for v in VOICES)


def key_of(devices: frozenset[str]) -> str:
    """哪几台在念 → 设置里的写法；一台都没有是空的。"""
    return "all" if devices == BOTH else next(iter(devices), "")


def said_on(ctx) -> str:
    """这句话是在哪边说的。"""
    where = getattr(getattr(ctx.st, "live", None), "said_on", "computer")
    if where not in BOTH:
        raise ValueError("这句话是从聊天软件发来的，不知道说的是哪一台：问用户是电脑、手机，还是都要")
    return where


@command("voice.device", "语音播报在哪台设备念、哪台不念（嫌吵、别念了、小声点怕吵到人、改用手机听，都是它）。"
         "没说哪台就是说话的这台；所有设备都关、都开用 all", params={"properties": {
             "device": {"type": "string", "enum": ["here", "computer", "phone", "all"],
                        "enumNames": ["说话的这台", "电脑", "手机", "电脑和手机"]},
             "mode": {"type": "string", "enum": ["on", "off", "only"],
                      "enumNames": ["这台也念", "这台不念", "只在这台念"]}},
             "required": ["device", "mode"]}, instant=True)
def set_device(ctx, a: dict) -> Done:
    cfg = ctx.st.app.config.studio
    old = {"voice_broadcast": cfg.voice_broadcast, "voice_device": cfg.voice_device}
    now = (BOTH if cfg.voice_device == "all" else frozenset({cfg.voice_device})) if cfg.voice_broadcast else frozenset()
    which = said_on(ctx) if a["device"] == "here" else a["device"]
    picked = BOTH if which == "all" else frozenset({which})
    then = {"on": now | picked, "off": now - picked, "only": picked}[a["mode"]]
    word = {True: lambda d: NAMES[key_of(d)], False: lambda d: "关"}
    before, after = word[bool(now)](now), word[bool(then)](then)
    if then == now:
        return Done([], f"语音播报本来就是{after}，没改")
    if then:
        need_voice(ctx.st)
    # 一台都不念就是关掉总开关；播报设备留着原来选的，下次打开还是它
    apply(ctx.st, {"voice_broadcast": True, "voice_device": key_of(then)} if then else {"voice_broadcast": False})
    return Done([{"label": "语音播报", "before": before, "after": after}], f"语音播报：{before} → {after}",
                lambda: apply(ctx.st, old))
