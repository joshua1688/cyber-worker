"""用户给的预算（硬条件）：开头先把上限算好给模型，写完核对，改不下来的由程序照实写明。"""
from __future__ import annotations

import re

from cyber_worker.engine.voice import limits

_BUDGET = re.compile(r"预算|\d+\s*[元块]?\s*(?:以内|之内|以下)")
_OVER = re.compile(r"(?<![不没未别])(?<!没有)(?<!不会)(?<!避免)(?:超(?:出|过|了)?(?:一点|一些)?预算|预算超(?!过)|"
                   r"超(?:出|过|了)?\s*\d+(?:\.\d+)?\s*[元块]\s*的?预算|"
                   r"超(?:了|出)\s*\d+(?:\.\d+)?\s*[元块])[^。！？\n]{0,12}")
_A_DAY = re.compile(r"(?:一天|每天|每日|日均)\D{0,6}(\d+)\s*[元块]")
_DAY_COST = re.compile(r"(?:花费|花|合计|共|总计)[^\d\n]{0,6}(\d+(?:\.\d+)?)\s*[元块]")
_WHOLE_TRIP = re.compile(r"[周月]|\d\s*天|全程|省|日均|平均|总花费")  # 这一行说的是好几天加起来的
_DAY_HEAD = re.compile(r"day\s*\d+|第\s*[一二三四五六七八九十\d]+\s*天|(?:周|星期)[一二三四五六日天]", re.I)
_TO_PLAN = re.compile(r"预算|食谱|餐|怎么吃|行程|攻略|安排|计划|搭配|采购")
ROOM = 0.9  # 开头给模型的上限留一成：它估的价常常往上飘


def hint(text: str) -> str:
    """每天有预算的：按几成来排（程序算好）。没说一天多少的，给别的上限（limits）；都没有是空的。"""
    day = _A_DAY.search(text)
    if not day or not _TO_PLAN.search(text):
        return limits.hint(text) if not day else ""
    limit = float(day[1])
    return (f"预算是硬条件：一天 {day[1]} 元。每天先把几样的价钱加起来，控制在 {limit * ROOM:g} 元左右、"
            f"一天都不能超过 {day[1]} 元；超了就换便宜的，换好了再写")


def days_over(text: str, answer: str) -> list[tuple[str, float]]:
    """（哪一天, 超了多少）：用户说了一天多少钱，回答里写着花得更多的那几天。"""
    day = _A_DAY.search(text)
    if not day:
        return []
    limit, name, over = float(day[1]), "", []
    for line in answer.splitlines():
        if head := _DAY_HEAD.search(line):
            name = head[0]
        if _WHOLE_TRIP.search(_DAY_HEAD.sub("", line)):
            continue
        over += [(name or "有一天", float(m[1]) - limit) for m in _DAY_COST.finditer(line) if float(m[1]) > limit]
    return over


def over_budget(text: str, answer: str) -> str:
    """用户给了预算，回答自己写着超了：哪几天超多少，或者写着超了的那半句；没有是空的。"""
    if len(over := days_over(text, answer)) > 1 and (day := _A_DAY.search(text)):
        limit = float(day[1])
        return f"一天 {day[1]} 元的预算，这几天超了：" + "；".join(
            f"{name} {limit + more:g} 元，要减 {more:g} 元" for name, more in over[:10])
    if total := limits.total_over(text, answer):
        return total
    if not _BUDGET.search(text):
        return ""
    # 说的是整份方案的合计才算；比较表里写着哪一家超预算，是如实说
    return next((m[0] for m in _OVER.finditer(answer)
                 if re.search(r"(?:总|一共|合计|加起来|共计|≈|=)[^|。！？\n]{0,40}$", answer[:m.start()])
                 and not re.search(r"(?:如果|要是|别|不能|会|就|容易|千万|小心)[^，。；\n]{0,8}$", answer[:m.start()])), "")


def confess(text: str, answer: str) -> str:
    """改过还是超的：接在回答最后的一句，写明哪几天、超多少。没超、回答自己说明了的是空的。"""
    over = days_over(text, answer)
    if len(over) < 2 or re.search(r"超(?:了|出|过)?[^，。\n]{0,6}预算|预算[^，。\n]{0,6}超", answer):
        return ""
    low, high = min(m for _, m in over), max(m for _, m in over)
    much = f"{low:g} 元" if low == high else f"{low:g}–{high:g} 元"
    return (f"\n\n**预算没压住**：{'、'.join(dict.fromkeys(n for n, _ in over))}比你说的多了 {much}。"
            "想卡死在预算里就说一声，我把这几天最贵的一样换掉。")
