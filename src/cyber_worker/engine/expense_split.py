"""几个人分摊费用（expense splitting）：每笔谁付的、多少、由谁分，算出每人应付、实付、差额，和次数最少的转账。

模型抄得对每一笔，合起来算、配谁给谁却常错（方向反、漏人、几个人的差额加起来不是 0）。
"""
from __future__ import annotations

import re
from collections import defaultdict

from cyber_worker.engine.voice.settlement import settle

PEOPLE_MAX = 30
_AMOUNT = re.compile(r"[-−–]?\d+(?:\.\d+)?")
_SHARE = re.compile(r"\s*(.+?)\s*(?:[*×xX]\s*(\d+(?:\.\d+)?))?\s*")
_BETWEEN = re.compile(r"[、,，;；/\n]+|(?<=[\u4e00-\u9fff\d])\s+(?=[\u4e00-\u9fff])")  # 中文名之间空一格的也算隔开
HOW = ("bills 每笔写：payer 掏钱的人，amount 多少钱（退款写负数），"
       "for 由哪些人分担（顿号隔开；份数不一样写「小李*2、小王」）")


def _amount(text: object) -> float:
    found = _AMOUNT.findall(re.sub(r"[,，\s]", "", str(text or "")))
    if len(found) != 1:
        raise ValueError(f"「{text}」不是一个金额。{HOW}")
    return float(found[0].replace("−", "-").replace("–", "-"))


def _shares(text: object) -> dict[str, float]:
    out: dict[str, float] = {}
    for one in _BETWEEN.split(str(text or "")):
        if one.strip() and (m := _SHARE.fullmatch(one)):
            out[m[1]] = out.get(m[1], 0) + float(m[2] or 1)
    if not out or sum(out.values()) <= 0:
        raise ValueError(f"有一笔没写由谁分。{HOW}")
    return out


def balances(items: object) -> dict[str, tuple[float, float]]:
    """每个人（应付, 实付）。"""
    if not isinstance(items, list) or not items:
        raise ValueError(HOW)
    due: dict[str, float] = defaultdict(float)
    paid: dict[str, float] = defaultdict(float)
    for x in items:
        x = x if isinstance(x, dict) else {}
        who = str(x.get("payer") or "").strip()
        if not who:
            raise ValueError(f"有一笔没写掏钱的人。{HOW}")
        amount, shares = _amount(x.get("amount")), _shares(x.get("for"))
        paid[who] += amount
        whole = sum(shares.values())
        for name, part in shares.items():
            due[name] += amount * part / whole
    if len(paid) > 1 and not set(paid) & set(due):
        raise ValueError(f"掏钱的（{'、'.join(paid)}）没有一个在分担的人里：payer 要写人名，不是买了什么。{HOW}")
    people = list(dict.fromkeys([*paid, *due]))
    if len(people) > PEOPLE_MAX:
        raise ValueError(f"一共 {len(people)} 个人，太多了：看看是不是把事项写成了人名")
    return {p: (due[p], paid[p]) for p in people}


def report(items: object) -> str:
    """写给模型看的结果：照着写进回答就行。"""
    each = balances(items)
    gaps = {p: round(paid - due, 2) for p, (due, paid) in each.items()}
    if off := round(sum(gaps.values()), 2):  # 各人四舍五入剩下的一两分钱：算给差得最多的那个
        most = max(gaps, key=lambda p: abs(gaps[p]))
        gaps[most] = round(gaps[most] - off, 2)
    lines = [f"{p}：应付 {due:.2f}，实付 {paid:.2f}，"
             + (f"多付 {gaps[p]:.2f}，该收钱" if gaps[p] > 0 else f"少付 {-gaps[p]:.2f}，该给钱" if gaps[p] < 0 else "正好")
             for p, (due, paid) in each.items()]
    moves = [f"{a} 给 {b} {n:.2f}" for a, b, n in settle(gaps)]
    how = f"{'；'.join(moves)}（{len(moves)} 笔，转完都两清）" if moves else "不用转，已经两清"
    return "\n".join([*lines, f"转账：{how}"])
