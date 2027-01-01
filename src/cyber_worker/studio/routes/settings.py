"""设置（快捷键以外的）：外观、录制与执行。改了立即生效，并写回 config.toml。"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, field_validator

from cyber_worker.config import CLOCK, save_value
from cyber_worker.engine.voice_cast import BY_NAME, Voice, default_for, voice_for
from cyber_worker.infra.speech.voice_service import supported
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/settings")

# 设置项 → config.toml 里的位置
FIELDS = {
    "theme": ("studio", "theme"),
    "record_delays": ("studio", "record_delays"),
    "record_append": ("studio", "record_append"),
    "run_idle_sec": ("studio", "run_idle_sec"),
    "pack_screenshots": ("studio", "pack_screenshots"),
    "record_chime": ("studio", "record_chime"),
    "assistant_sounds": ("studio", "assistant_sounds"),
    "voice_broadcast": ("studio", "voice_broadcast"),
    "voice_device": ("studio", "voice_device"),
    "voice_name": ("studio", "voice_name"),
    "voice_speed": ("studio", "voice_speed"),
    "run_chime": ("studio", "run_chime"),
    "quiet_hours": ("studio", "quiet_hours"),
    "quiet_from": ("studio", "quiet_from"),
    "quiet_to": ("studio", "quiet_to"),
    "open_browser": ("studio", "open_browser"),
    "update_check": ("studio", "update_check"),
    "pause_on_user_input": ("executor", "pause_on_user_input"),
    "resume_after_idle_sec": ("executor", "resume_after_idle_sec"),
    "audit_keep_days": ("audit", "keep_days"),
    "show_effects": ("executor", "show_effects"),
    "play_sounds": ("executor", "play_sounds"),
    "keep_virtual_display": ("assistant", "keep_virtual_display"),
    "debug_mode": ("studio", "debug_mode"),
    "recording_enabled": ("recording", "enabled"),
    "recording_max_gb": ("recording", "max_gb"),
    "recording_voice": ("recording", "voice"),
    "recording_effects": ("recording", "effects"),
    "desktop_login": ("desktop", "login"),
    "desktop_notify": ("desktop", "notify"),
    "desktop_menubar": ("desktop", "menubar"),
    "login_lan_https": ("login", "lan_https"),
    "login_secrets_in_chat": ("login", "secrets_in_chat"),
}


class SettingsPatch(BaseModel):
    theme: Literal["dark", "light", "system"] | None = None
    record_delays: bool | None = None
    record_append: bool | None = None
    run_idle_sec: float | None = Field(None, ge=0, le=60)
    pack_screenshots: bool | None = None
    record_chime: bool | None = None
    assistant_sounds: bool | None = None
    voice_broadcast: bool | None = None
    voice_device: Literal["computer", "phone", "all"] | None = None
    voice_name: str | None = None
    voice_speed: Literal["slow", "normal", "fast"] | None = None
    run_chime: bool | None = None
    quiet_hours: bool | None = None
    quiet_from: str | None = Field(None, pattern=CLOCK)
    quiet_to: str | None = Field(None, pattern=CLOCK)
    open_browser: bool | None = None
    update_check: bool | None = None
    pause_on_user_input: bool | None = None
    resume_after_idle_sec: float | None = Field(None, ge=0, le=3600)
    audit_keep_days: int | None = Field(None, ge=1, le=3650)
    show_effects: bool | None = None
    play_sounds: bool | None = None
    keep_virtual_display: bool | None = None
    debug_mode: bool | None = None
    recording_enabled: bool | None = None
    recording_max_gb: float | None = Field(None, ge=1, le=2000)
    recording_voice: bool | None = None
    recording_effects: bool | None = None
    desktop_login: bool | None = None
    desktop_notify: bool | None = None
    desktop_menubar: bool | None = None
    login_lan_https: bool | None = None
    login_secrets_in_chat: bool | None = None


    @field_validator("voice_name")
    @classmethod
    def _known_voice(cls, v):
        if v is not None and v not in BY_NAME:
            raise ValueError("没有这个声音")
        return v

    @field_validator("quiet_from", "quiet_to", mode="before")
    @classmethod
    def _two_digits(cls, v):  # 「8:00」也认
        return v.strip().replace("：", ":").zfill(5) if isinstance(v, str) else v


def version_now() -> str:
    try:
        return version("cyber-worker")
    except PackageNotFoundError:
        return "dev"


def persona_sex(st) -> str:
    store = st.app.persona_store
    return str(((store.load() if store is not None else None) or [{}])[0].get("gender") or "")


def voice_now(st) -> Voice:
    return voice_for(st.app.config.studio.voice_name, persona_sex(st))


def payload(st) -> dict:
    cfg = st.app.config
    data = {name: getattr(getattr(cfg, sec), key) for name, (sec, key) in FIELDS.items()}
    data["voice_name"] = voice_now(st).name
    data["run_idle_sec"] = st.run_idle_sec
    data["record_delays"] = st.record_delays
    data["record_append"] = st.record_append
    path = st.app.config_path
    data["quiet_now"] = st.app.quiet.active()  # 现在正在免打扰：页面上的声音跟着停
    voice = getattr(st, "voice", None)
    data["voice_supported"] = supported()
    data["voice_ready"] = voice is not None and voice.available()  # 组件下好没有：没下好时小喇叭点了去下载
    data["config_path"] = str(path.resolve()) if path else None
    data["user_data"] = str(st.user_data)
    data["version"] = version_now()
    data["can_reset"] = st.factory_reset.possible()  # 恢复出厂设置要桌面外壳来做
    data["update"] = st.update  # 查到的新版本（updates.Release），没有 None
    return data


@router.get("")
def get_settings(request: Request):
    return payload(studio(request))


@router.patch("")
def update(body: SettingsPatch, request: Request):
    return apply(studio(request), body.model_dump(exclude_none=True))


def apply(st, values: dict) -> dict:
    """改设置：写回 config.toml、立即生效、推给页面。values 的键是 FIELDS 里的名字（已经校验过）。"""
    cfg = st.app.config
    for name, value in values.items():
        if name == "voice_name" and value == default_for(persona_sex(st)):
            value = ""  # 挑的就是默认的：以后改了性别接着跟
        sec, key = FIELDS[name]
        if name in ("voice_broadcast", "voice_device") and value:
            st.voice_turns.reset()
        setattr(getattr(cfg, sec), key, value)
        if st.app.config_path is not None:
            save_value(st.app.config_path, sec, key, value)
    if values.get("recording_voice"):
        st.narration.again()
    # 立即生效：不用重启
    st.run_idle_sec = cfg.studio.run_idle_sec
    st.record_delays = cfg.studio.record_delays
    st.record_append = cfg.studio.record_append
    st.app.executor.pause_on_user_input = cfg.executor.pause_on_user_input
    st.app.executor.resume_after_idle_sec = cfg.executor.resume_after_idle_sec
    if st.app.effects is not None:
        st.app.effects.enabled = cfg.executor.show_effects
        st.app.effects.sound_enabled = cfg.executor.play_sounds
    live = getattr(st, "live", None)
    if live is not None:
        live.keep_display = cfg.assistant.keep_virtual_display
        from cyber_worker.studio.server import recording_of
        live.recording = recording_of(st.app)
        if not live.keep_display:
            live.release()  # 关掉保留：留着的虚拟显示器现在就关
    return publish(st)


def publish(st) -> dict:
    data = payload(st)
    st.hub.publish({"type": "settings", **data})  # 另一个标签页也跟着换
    return data
