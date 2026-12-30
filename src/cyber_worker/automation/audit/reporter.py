"""一条审计记录算什么结果。纯逻辑，输入是审计记录（dict）。"""

from __future__ import annotations

from collections.abc import Mapping

USER_INTERRUPT = "检测到你在用电脑"  # runner 里 UserInterrupted 的中止原因


def outcome(entry: Mapping) -> str:
    """执行时你动了鼠标或键盘、程序让给你（记成 aborted）和急停一样是人为打断，不是工作流失败，按 cancelled 算。"""
    if entry["status"] == "aborted" and USER_INTERRUPT in (entry.get("detail") or ""):
        return "cancelled"
    return entry["status"]
