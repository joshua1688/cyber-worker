"""合并给模型看的工具（tool surface）：做同一类事的几个动作只露一个名字，模型要读的、要挑的都少。

程序里照旧是一个个单独的动作（执行、录工作流、守卫都按它们来）：进门时 split 换成对应的那个。
原来的名字也还认：以前存下的、模型记错写出来的照样能做。
"""
from __future__ import annotations

from cyber_worker.engine.planner.situation import Rejected

_STR = {"type": "string"}
NAVIGATE = {"back": "go_back", "forward": "go_forward", "reload": "reload"}
TABS = {"list": "list_tabs", "switch": "switch_tab", "close": "close_tab"}

# 露给模型的：名字 → （参数, 必填）
MERGED: dict[str, tuple[dict, list[str]]] = {
    "navigate": ({"to": {"type": "string", "enum": list(NAVIGATE)}}, ["to"]),
    "tabs": ({"action": {"type": "string", "enum": list(TABS)},
              "tab": {"type": "string", "description": "标签页的名字（包含就算）或第几个（从 1 数）；关正在看的不写"}},
             ["action"]),
    "dropdown": ({"target": _STR, "option": {"type": "string", "description": "选哪一项（选项上的字）；不写就先列出有哪些"}},
                 ["target"]),
    "clipboard": ({"text": {"type": "string", "description": "要放进去的字；不写就是读剪贴板"}}, []),
}
# 不再单独露出来的
HIDDEN = frozenset({*NAVIGATE.values(), *TABS.values(), "get_dropdown_options", "select_option",
                    "read_clipboard", "write_clipboard", "hold_key", "list_files", "hover_look"})
IN_STEPS = ("navigate", "tabs", "dropdown")  # 能放进 steps 连着做的


def _pick(args: dict, key: str, table: dict[str, str], name: str) -> tuple[str, dict]:
    tool = table.get(str(args.get(key) or "").strip().lower())
    if tool is None:
        raise Rejected(f"{name} 的 {key} 只能写 {' / '.join(table)}")
    return tool, {k: v for k, v in args.items() if k != key}


def split(tool: object, args: dict) -> tuple[object, dict]:
    """模型写的合并后的工具 → 程序里真正的那个动作；别的原样。"""
    if tool == "navigate":
        return _pick(args, "to", NAVIGATE, "navigate")
    if tool == "tabs":
        tool, args = _pick(args, "action", TABS, "tabs")
        if tool == "switch_tab" and not str(args.get("tab") or "").strip():
            raise Rejected("tabs 切换要写 tab：标签页的名字或第几个")
        return tool, args
    if tool == "dropdown":
        if str(args.get("option") or "").strip():
            return "select_option", args
        return "get_dropdown_options", {k: v for k, v in args.items() if k != "option"}
    if tool == "clipboard":
        return ("write_clipboard", args) if str(args.get("text") or "") else ("read_clipboard", {})
    if tool == "hover" and str(args.get("look") or "").strip() and not str(args.get("target") or "").strip():
        return "hover_look", args
    if tool == "press_key":
        rest = {k: v for k, v in args.items() if k != "seconds"}
        return ("hold_key", args) if args.get("seconds") else (tool, rest)
    if tool == "read_file" and str(args.get("pattern") or "").strip():
        return "list_files", args
    return tool, args


def offered(params: dict[str, tuple[dict, list[str]]]) -> dict[str, tuple[dict, list[str]]]:
    """给模型看的那一份工具参数表。"""
    return {**{k: v for k, v in params.items() if k not in HIDDEN}, **MERGED}
