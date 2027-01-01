"""用户给的条件有没有都算进去（unused inputs）：「通勤 1 小时」给了、回答里没提，结论可能就反了。"""
from __future__ import annotations

import re

_CN = dict(zip("一二两三四五六七八九十半", (1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10, 0.5), strict=True))
_UNIT = r"小时|分钟|公里|千米|公斤|毫升|月|元|块|万|千|米|斤|克|吨|折|次|天|年|人|%"
_TERM = re.compile(rf"(?P<of>[\u4e00-\u9fff]{{0,4}})\s*"
                   r"(?P<n>\d+(?:\.\d+)?|[一二两三四五六七八九十半])\s*"
                   rf"(?P<unit>个?(?:{_UNIT}))(?P<more>\s*\d)?")
_WEIGH = re.compile(r"划算|哪(?:个|种|份|家)[^，。？?\n]{0,6}(?:便宜|好|省|值|高|多|快)|多少钱|要多久|"
                    r"几年|几天|算(?:一)?(?:下|算)|按每")
# 要的是一份写好的东西：数是背景，不是算式里的项
_PIECE = re.compile(r"计划|方案|安排|合同|食谱|通知|文案|写(?:一|份|封|段|个)|给我排")
_EVERY = ("天", "年", "月", "次", "人")
FEW = 3
WEIGH_ALL = "把用户给的每个条件都换成数、列成式子用 calc 算出来再比；没说的（一天几小时、单程还是来回）用常见的，写明是假设的"


def _number(said: str) -> float:
    return _CN[said] if said in _CN else float(said)


def unused(text: str, answer: str, sums: object = None) -> list[str]:
    """请它算、比的话里给了三个以上的数，哪几个在回答和算式里都没影子。"""
    if not _WEIGH.search(text) or _PIECE.search(text):
        return []
    terms = list(_TERM.finditer(text))
    if len(terms) < FEW:
        return []
    seen = f"{answer}\n{sums}"
    numbers = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", seen)}
    out = []
    for m in terms:
        if m["more"] or (m["n"] == "一" and m["unit"].lstrip("个") in _EVERY):  # 「1 万 5」换了写法对不上；「一天封顶」说的是每天
            continue
        n, of = _number(m["n"]), m["of"][-2:]
        if (of and of in seen) or (n in numbers and n > 1) or re.search(rf"{m['n']}\s*{m['unit']}", seen):
            continue
        if m["unit"] in ("万", "千") and ({n * 10000, n * 1000} & numbers):
            continue
        if m["unit"] in ("分钟", "小时") and ({round(n / 60, 2), n * 60, n * 2} & numbers):
            continue
        out.append(m[0].strip())
    return out
