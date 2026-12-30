"""工作流的一步写成一句给人看的话：点「签到」、输入「早上好」、按 Enter。执行时记进审计，以后改了工作流也对得上当时做的。"""
from __future__ import annotations

from collections.abc import Callable

from cyber_worker.automation.schema import Ai, Click, Drag, End, Hover, If, Key, Read, Repeat, Scroll, TypeText, Wait, WaitPage

TEXT_MAX = 30  # 一句话里引用的字最多这么长
_KEYS = {"enter": "回车", "esc": "Esc", "tab": "Tab", "space": "空格", "backspace": "退格", "delete": "删除",
         "up": "↑", "down": "↓", "left": "←", "right": "→", "cmd": "⌘", "ctrl": "Ctrl", "alt": "Alt", "shift": "Shift"}
_BUTTONS = {"right": "右键", "middle": "中键"}


def _quoted(text: str) -> str:
    line = " ".join(text.split())
    return f"「{line[:TEXT_MAX] + '…' if len(line) > TEXT_MAX else line}」"


def _keys(combo: str) -> str:
    return " + ".join(_KEYS.get(k.lower(), k.upper() if len(k) == 1 else k) for k in combo.split("+") if k)


def step_label(step, render: Callable[[str], str] = str) -> str:
    """render：把文字里的 {变量} 换成这次填的值。"""
    where = ""
    if isinstance(step, (Click, Hover)) and step.finds_text and step.text_target is not None:
        where = _quoted(render(step.text_target.text))
    match step:
        case _ if step.note.strip():
            return step.note.strip()
        case Click():
            how = "长按" if step.hold > 0 else "双击" if step.count == 2 else "点" if where else "点一下"
            return _BUTTONS.get(step.button, "") + how + where
        case Hover():
            return f"把鼠标停在{where}上" if where else "把鼠标停一会儿"
        case Drag():
            return "拖动"
        case TypeText():
            return f"输入{_quoted(render(step.text))}" if step.text.strip() else "输入文字"
        case Key():
            return f"按 {_keys(step.combo)}" + (f"，{step.times} 下" if step.times > 1 else "")
        case Scroll():
            way = "往下" if step.dy > 0 else "往上" if step.dy < 0 else "往右" if step.dx > 0 else "往左"
            return f"{way}滚动"
        case Wait():
            return f"等 {step.seconds:g} 秒"
        case WaitPage():
            return f"等{_quoted(step.page)}这个画面出现"
        case Read():
            return f"看{_quoted(render(step.find))}有没有新消息" if step.find else "看有没有新内容"
        case If():
            return f"看画面上{'有没有' if step.cond.has else '是不是没有'}{_quoted(render(step.cond.text))}"
        case Repeat():
            return "重复做"
        case End():
            return "结束"
        case Ai():
            return _quoted(step.goal)[1:-1] or "交给助手做"
    return "做一步"
