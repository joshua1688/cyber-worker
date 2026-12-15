"""设置：设置窗口里能用话改的那些开关和数（routes/settings.FIELDS 的名字）。"""
from __future__ import annotations

from cyber_worker.studio.commands import Done, command, state

# 设置里能改的 → 名字、怎么显示
SETTINGS = {
    "theme": ("主题", {"dark": "深色", "light": "浅色", "system": "跟随系统"}),
    "play_sounds": ("操作音效", None), "assistant_sounds": ("助手音效", None), "show_effects": ("显示操作效果", None),
    "record_chime": ("录制提示音", None), "run_chime": ("执行提示音", None),
    "open_browser": ("启动时打开浏览器", None), "update_check": ("自动检查更新", None),
    "keep_virtual_display": ("任务结束后保留虚拟显示器", None), "debug_mode": ("调试模式", None),
    "recording_enabled": ("自动录像", None),
    "recording_max_gb": ("录像最多占用（GB）", None), "audit_keep_days": ("审计记录保留天数", None),
    "pause_on_user_input": ("你动鼠标键盘时暂停", None), "record_append": ("重新录制时接在后面", None),
    "record_delays": ("录制延迟", None),
    "login_lan_https": ("手机上输密码用加密连接", None), "login_secrets_in_chat": ("出门时可以在聊天里回密码", None),
}


def shown(value) -> str:
    if isinstance(value, bool):
        return "开" if value else "关"
    return str(value)


@state("settings", "设置")
def show(ctx) -> str:
    from cyber_worker.studio.routes.settings import FIELDS
    cfg = ctx.st.app.config
    parts = []
    for k, (name, labels) in SETTINGS.items():
        sec, key = FIELDS[k]
        v = getattr(getattr(cfg, sec), key)
        parts.append(f"{k}（{name}）= {labels.get(v, v) if labels else shown(v)}")
    return "；".join(parts)


@command("setting.set", "改设置", params={"properties": {
    "key": {"type": "string", "enum": list(SETTINGS), "enumNames": [v[0] for v in SETTINGS.values()]},
    "value": {"description": "开关写 true / false，主题写 dark / light / system，其余写数"}},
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
    sec, attr = FIELDS[key]
    old = getattr(getattr(ctx.st.app.config, sec), attr)
    new = checked[key]
    show_ = (lambda v: labels.get(v, v)) if labels else shown
    if old == new:
        return Done([], f"{name}已经是{show_(old)}，没改")
    apply(ctx.st, {key: new})
    return Done([{"label": name, "before": show_(old), "after": show_(new)}], f"{name}：{show_(old)} → {show_(new)}",
                lambda: apply(ctx.st, {key: old}))
