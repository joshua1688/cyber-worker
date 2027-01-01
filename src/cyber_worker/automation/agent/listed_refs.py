"""模型用了前面列过、已经翻过去的编号：规矩照样看得到它的名字，动手时由程序认回来、滚过去。"""
from __future__ import annotations

from cyber_worker.engine.planner.checks import named_refs

Shown = tuple[tuple[str, str], ...]


def with_listed(args: dict, seen: Shown, driver) -> Shown:
    """画面加上这一步点了名、翻过去了的那几个：付钱、发布、提交这些关卡按名字判断。"""
    listed: dict[str, str] = getattr(driver, "listed", dict)()
    here = {r for r, _ in seen}
    return (*seen, *((r, listed[r]) for r in named_refs(args) if r in listed and r not in here))


def recall(args: dict, now: dict[str, str], driver) -> dict[str, str]:
    """动手前：不在当前画面上的，程序核对还是原来那个就接着用；认不回来就照旧当成不在了。"""
    bring = getattr(driver, "recall", None)
    if bring is None:
        return now
    back = {r: label for r in named_refs({**args, "list": None}) if r not in now and (label := bring(r)) is not None}
    return {**now, **back}
