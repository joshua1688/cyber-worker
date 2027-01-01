"""要输入的内容靠不靠得住：用户中途改过口、数字是不是自己编的。"""

from __future__ import annotations

import re
from datetime import date

from cyber_worker.automation.agent.guards.finish import (
    unseen_numbers,
)

_YEAR_OF_DATE = re.compile(r"(?<!\d)(\d{4})(?=\s*[-/.年]\s*\d{1,2})")
_CHANGED = re.compile(r"改成|换成|改为|换为|不要.{0,6}要")


def typed_stale(one: dict, variables: dict, task: str, steers: list[str]) -> str:
    """用户中途说了「改成……」，要输入的却还是一开始说的内容：返回那段旧内容，没有就返回空。"""
    if not isinstance(one, dict) or one.get("tool") != "type" or not any(_CHANGED.search(x) for x in steers):
        return ""
    args = one.get("args") or {}
    values = {**variables, **(args.get("inputs") if isinstance(args.get("inputs"), dict) else {})}
    text = re.sub(r"\{([^{}]+)\}", lambda m: str(values.get(m.group(1), m.group(0))), str(args.get("text", ""))).strip()
    if len(text) < 2 or text not in task or any(text in x for x in steers):
        return ""
    return text


def typed_unseen(one: dict, variables: dict, read: list[str]) -> list[str]:
    """要打进去的数（单号、金额）在这次读到 / 用户说过的内容里没有：多半是模型自己编的。"""
    if not isinstance(one, dict) or one.get("tool") != "type":
        return []
    args = one.get("args") or {}
    values = {**variables, **(args.get("inputs") if isinstance(args.get("inputs"), dict) else {})}
    text = re.sub(r"\{([^{}]+)\}", lambda m: str(values.get(m.group(1), m.group(0))), str(args.get("text", "")))
    # 「1 月 9 日」填成 2027-01-09：补的零、照今天补上的年份（今年、明年）不算没见过
    this = date.today().year
    years = {y for y in _YEAR_OF_DATE.findall(text) if int(y) in (this, this + 1)}
    return [n for n in unseen_numbers(text, read)
            if n not in years and not (n.startswith("0") and n.strip("0") and not unseen_numbers(n.lstrip("0"), read))]
