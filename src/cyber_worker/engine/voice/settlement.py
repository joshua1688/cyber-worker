"""几个人分账（expense settlement）：回答里写的「谁给谁多少」照着走一遍，每个人多付、少付的是不是都平了。

模型算得出每个人差多少，转账却常配错。只查写明白的：每个人写着多付 / 少付多少，下面又写着谁给谁多少。
"""
from __future__ import annotations

import re
from collections import defaultdict

NEAR = 1.0        # 一个人差这么多以内算平：取整的零头
PEOPLE_MAX = 12
_NAME = r"[\u4e00-\u9fffA-Za-z]{1,6}?"
_SUM = r"(\d+(?:\.\d+)?)"
_DUE = re.compile(rf"(?:^|[\s，,；;、。:：|])({_NAME})\s*(?:一共|总共|还)?"
                  rf"(多付|多出|多垫|应收|该收|少付|少出|应付|该付|欠)了?\s*(?:约)?{_SUM}")
_OWED = ("多付", "多出", "多垫", "应收", "该收")
_CELL_DUE = re.compile(rf"^(?:{'|'.join(_OWED)}|少付|少出|应付|该付|欠)了?\s*{_SUM}")


# 「+436（多付）」「−227 元（少付）」：说法挪到数的前面，和「多付 436」一样认
_LABEL_AFTER = re.compile(rf"[+＋−–-]?\s*{_SUM}\s*元?\s*"
                          rf"[（(]\s*(多付|多出|多垫|应收|该收|少付|少出|应付|该付|欠)了?[^）)\d]{{0,8}}[）)]")


def _dues(text: str) -> dict[str, float]:
    """每个人：正的是多付了、该收回来，负的是少付了。"""
    out: dict[str, float] = {}
    for line in text.split("\n"):
        if line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            for cell in cells[1:]:
                if (m := _CELL_DUE.match(cell)) and re.fullmatch(r"[\u4e00-\u9fffA-Za-z]{1,6}", cells[0]):
                    out[cells[0]] = float(m[1]) * (1 if cell.startswith(_OWED) else -1)
            continue
        for m in _DUE.finditer(line):
            out.setdefault(m[1], float(m[3]) * (1 if m[2] in _OWED else -1))
    return out


def _transfers(text: str, people: list[str]) -> list[tuple[str, str, float]]:
    who = "|".join(map(re.escape, sorted(people, key=len, reverse=True)))
    return [(m[1], m[2], float(m[3])) for m in re.finditer(
        rf"({who})\s*(?:→|->|➜|再?(?:转|付|还)?给|转|付)\s*({who})(?:转|付)?[\s:：¥￥]*{_SUM}", text) if m[1] != m[2]]


def settle(dues: dict[str, float]) -> list[tuple[str, str, float]]:
    """谁给谁多少，次数尽量少：先配数目正好的，再拿差得最多的两个配。"""
    left = {k: round(v, 2) for k, v in dues.items() if abs(v) >= 0.005}
    out = []
    while (owe := [k for k in left if left[k] < 0]) and (due := [k for k in left if left[k] > 0]):
        pair = next(((a, b) for a in owe for b in due if abs(left[a] + left[b]) < 0.005),
                    (min(owe, key=lambda k: left[k]), max(due, key=lambda k: left[k])))
        paid = min(-left[pair[0]], left[pair[1]])
        out.append((*pair, paid))
        for k, step in zip(pair, (paid, -paid), strict=True):
            left[k] = round(left[k] + step, 2)
        left = {k: v for k, v in left.items() if abs(v) >= 0.005}
    return out


def wrong(answer: str) -> str:
    """转完没平：说清谁没平、该怎么转；看不全、都平了返回空的。"""
    text = re.sub(r"[*`]|(?<=\d),(?=\d{3})", "", answer)
    dues = _dues(_LABEL_AFTER.sub(r"\2 \1", text))
    if not 2 <= len(dues) <= PEOPLE_MAX:
        return ""
    paid = _transfers(text, list(dues))
    if not paid:
        return ""
    if abs(off_by := sum(dues.values())) > NEAR:  # 每个人的都写了，多付的和少付的却对不上
        whole = len(dues) >= 3 and {x for a, b, _ in paid for x in (a, b)} == set(dues)
        return (f"几个人多付、少付的加起来差 {abs(off_by):g}，应该正好抵掉：有人的数算错了，"
                "用 calc 的 bills 把每一笔重新算一遍") if whole else ""
    left: dict[str, float] = defaultdict(float, dues)
    for giver, taker, amount in paid:
        left[giver] += amount
        left[taker] -= amount
    off = [k for k in dues if abs(left[k]) > NEAR]
    if not off:
        return ""
    return (f"照写的转完，{'、'.join(off)}没有两清：多付的该收钱，少付的该给钱。应该是"
            + "，".join(f"{a}给{b} {n:g}" for a, b, n in settle(dues)))
