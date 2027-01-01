"""设置：设置窗口里能用话改的那些开关和数（routes/settings.FIELDS 的名字）。"""
from __future__ import annotations

from cyber_worker.automation.io.hotkeys import LABELS
from cyber_worker.infra.speech.voice_service import supported
from cyber_worker.studio.commands import Done, command, page_command, route, state

# 设置里能改的 → 名字、怎么显示
SETTINGS = {
    "theme": ("主题", {"dark": "深色", "light": "浅色", "system": "跟随系统"}),
    "play_sounds": ("操作音效", None), "assistant_sounds": ("助手音效", None), "show_effects": ("显示操作效果", None),
    "voice_broadcast": ("语音播报", None),
    "voice_device": ("播报设备", {"computer": "电脑", "phone": "手机", "all": "电脑和手机"}),
    "voice_name": ("语音播报用哪个声音", None),
    "voice_speed": ("语音播报的语速", {"slow": "慢", "normal": "正常", "fast": "快"}),
    "record_chime": ("录制提示音", None), "run_chime": ("执行提示音", None),
    "quiet_hours": ("夜间免打扰", None), "quiet_from": ("夜间免打扰从几点开始", None), "quiet_to": ("夜间免打扰到几点结束", None),
    "open_browser": ("启动时打开浏览器", None), "update_check": ("自动检查更新", None),
    "keep_virtual_display": ("任务结束后保留虚拟显示器", None), "debug_mode": ("调试模式", None),
    "recording_enabled": ("自动录像", None), "recording_voice": ("录像里的语音播报", None),
    "recording_effects": ("录像里的操作音效", None),
    "recording_max_gb": ("录像最多占用（GB）", None), "audit_keep_days": ("审计记录保留天数", None),
    "pause_on_user_input": ("你动鼠标键盘时暂停", None), "record_append": ("重新录制时接在后面", None),
    "record_delays": ("录制延迟", None), "pack_screenshots": ("导出应用包带上截图", None),
    "run_idle_sec": ("开始执行前等你停手几秒", None), "resume_after_idle_sec": ("你停手几秒后接着做", None),
    "desktop_login": ("开机自动启动", None), "desktop_notify": ("做完、要你拿主意时弹系统通知", None),
    "desktop_menubar": ("显示常驻图标", None),
    "login_lan_https": ("手机上输密码用加密连接", None), "login_secrets_in_chat": ("出门时可以在聊天里回密码", None),
}


def shown(value) -> str:
    if isinstance(value, bool):
        return "开" if value else "关"
    return str(value)


def need_voice(st) -> None:
    """语音播报的组件在不在：不在就说怎么办。"""
    voice = getattr(st, "voice", None)
    if voice is None or not voice.available():
        raise ValueError("语音播报这个组件还没下载：先用 model.download 下载「语音播报」，下好再打开"
                         if supported() else "这台电脑暂时用不了语音播报（要 Apple 芯片、macOS 15 以上）")


@state("settings", "设置")
def show(ctx) -> str:
    from cyber_worker.studio.routes.settings import FIELDS
    cfg = ctx.st.app.config
    parts = []
    for k, (name, labels) in SETTINGS.items():
        sec, key = FIELDS[k]
        v = getattr(getattr(cfg, sec), key)
        parts.append(f"{k}（{name}）= {labels.get(v, v) if labels else shown(v)}")
    keys = "；".join(f"{n}（{LABELS[n]}）= {ctx.st.app.hotkeys.effective(n)}" for n in LABELS)
    return "；".join(parts) + f"\n全局快捷键：{keys}（改用 hotkey.set）"


@command("setting.set", "改设置", params={"properties": {
    "key": {"type": "string", "enum": list(SETTINGS), "enumNames": [v[0] for v in SETTINGS.values()]},
    "value": {"description": "开关写 true / false，主题写 dark / light / system，"
                             "声音写名字（先查 voices），语速写 slow / normal / fast，几点写 HH:MM，其余写数"}},
    "required": ["key"]})
def set_value(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes.settings import FIELDS, SettingsPatch, apply
    key = a["key"]
    name, labels = SETTINGS[key]
    value = a.get("value")
    if labels and value in labels.values():  # 「浅色」也认
        value = next(k for k, v in labels.items() if v == value)
    if isinstance(value, str) and value in ("开", "关", "true", "false", "on", "off"):
        value = value in ("开", "true", "on")
    try:
        checked = SettingsPatch(**{key: value}).model_dump(exclude_none=True)
    except Exception as e:  # pydantic 的校验错误：说清楚能填什么
        raise ValueError(f"{name}不能设成「{value}」") from e
    if key not in checked:
        raise ValueError(f"{name}要写一个值")
    if key == "voice_broadcast" and checked[key]:
        need_voice(ctx.st)
    sec, attr = FIELDS[key]
    old = getattr(getattr(ctx.st.app.config, sec), attr)
    new = checked[key]
    show_ = (lambda v: labels.get(v, v)) if labels else shown
    if old == new:
        return Done([], f"{name}已经是{show_(old)}，没改")
    apply(ctx.st, {key: new})
    return Done([{"label": name, "before": show_(old), "after": show_(new)}], f"{name}：{show_(old)} → {show_(new)}",
                lambda: apply(ctx.st, {key: old}))


@command("hotkey.set", "改一个全局快捷键；和别的程序、系统冲突会告诉原因", params={"properties": {
    "which": {"type": "string", "enum": list(LABELS), "enumNames": list(LABELS.values())},
    "combo": {"type": "string", "description": "新的组合键，如 alt+r、ctrl+alt+p"}}, "required": ["which", "combo"]})
def set_hotkey(ctx, a: dict) -> Done:
    from cyber_worker.studio.routes import hotkeys
    name = a["which"]
    old = hotkeys.configured(ctx.st.app.config)[name]
    route(hotkeys.save, {name: a["combo"]}, ctx.request)
    new = hotkeys.configured(ctx.st.app.config)[name]
    return Done([{"label": f"快捷键 · {LABELS[name]}", "before": old, "after": new}], f"{LABELS[name]}的快捷键改成 {new} 了",
                lambda: route(hotkeys.save, {name: old}, ctx.request))


page_command("app.reset_ask", "打开「恢复出厂设置」的确认窗口（清空所有数据，从头开始）；窗口里的最后一下只能由用户自己点",
             instant=True, done="确认窗口打开了：看清楚会清空什么，要重置就点「清空并重置」")


@command("app.reset", "恢复出厂设置：清空所有数据", agent=False, risk="delete")
def reset(ctx, a: dict) -> Done:
    ctx.st.factory_reset.ask()
    return Done([], "正在重置")
