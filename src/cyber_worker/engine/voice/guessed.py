"""没查到，却接着写了个猜的数（fabricated estimate）：「河南的分数没查到，大概率 575–586 分」，写在下一个分点里的也算。

用户会拿这个数去做决定。算出来的、用户自己说的数不算猜。
"""
from __future__ import annotations

import re
from collections.abc import Collection

_MISSING = re.compile(r"(?:没有?|未)(?:能)?(?:查|搜|找|读)到|查不到|搜不到|找不到")
_GUESS = re.compile(r"大概率|多半|估计|应该(?:在|是|有)"
                    r"|(?:一般|通常|普遍)(?:在|是|要)|参考[^，。；\n]{0,24}(?:水平|情况|行情)|推测|猜")
# 带单位的数和范围：「575–586 分」「2–3 万」「200-400 元」
_FIGURE = re.compile(r"\d+(?:\.\d+)?(?:\s*[-–—~～至到]\s*\d+(?:\.\d+)?)?\s*"
                     r"(?:万|亿|%|％|分|元|块|名|人|个月|年|公里|千米)")
_DIGITS = re.compile(r"\d+(?:\.\d+)?")


def digits(text: str) -> set[str]:
    """一段话里的数，和 after_not_found 的 known 同一种写法。"""
    return set(_DIGITS.findall(text.replace(",", "")))


_BULLET = re.compile(r"\s*[-*•]\s")
SHOWN = 4


def after_not_found(answer: str, known: Collection[str]) -> list[str]:
    """先说没查到、同一条里后面又给了猜的数的那几处。known：用户话里的、算出来的数。"""
    out = []
    missing = False  # 这一条里前面说过没查到
    for line in answer.splitlines():
        if not _BULLET.match(line):  # 只有同一条下面的分点才连着看：另起一行的话说的多半是别的事
            missing = False
        said = _MISSING.search(line)
        if not said and not missing:
            continue
        rest = line[said.end():] if said else line
        missing = True
        if not (guess := _GUESS.search(rest)):
            continue
        for m in _FIGURE.finditer(rest, guess.start()):
            if any(n not in known for n in _DIGITS.findall(m[0])):
                out.append(re.sub(r"[*`]", "", rest[guess.start():m.end()]).strip())
                break
    return list(dict.fromkeys(out))


def flaw(answer: str, known: Collection[str]) -> tuple[str, str] | None:
    """（要模型改的话，没改成时告诉用户的话）；没毛病是 None。"""
    found = after_not_found(answer, known)
    if not found:
        return None
    named = "」「".join(found[:SHOWN])
    more = f"等 {len(found)} 处" if len(found) > SHOWN else ""
    return (f"「{named}」{more}：前面刚说没查到，后面又写了个猜的数，用户会当真。这些数全去掉，只写没查到、去哪能查到；"
            "靠它分的档、下的结论也照实说没有依据，分不了就别硬分",
            f"「{named}」{more}是猜的，不是查到的")


_FROM_NAME = re.compile(r"(?:根据|按照?|依据|凭|从|看)[^，。；\n]{0,16}?(?:片名|书名|剧名|歌名|标题|名字|名称|阵容)"
                        r"[^。；\n]{0,16}?(?:推断|推测|猜|来?看(?:应该|像|大概|多半|是))")
_ASKED = re.compile(r"猜|推测|推断|标题|名字|片名")


def by_name(request: str, answer: str) -> tuple[str, str] | None:
    """没看过内容，照名字、标题、演员猜它讲什么。用户要的就是猜、说的就是名字时不算。"""
    if _ASKED.search(request) or not (found := [m[0].strip() for m in _FROM_NAME.finditer(answer)]):
        return None
    named = "」「".join(dict.fromkeys(found[:SHOWN]))
    return (f"「{named}」：内容是照名字猜的，用户会当真。去查清楚再写：几样一起写进一次 web_search 的 queries；"
            "真查不到的写没查到，不要猜",
            f"「{named}」是照名字猜的，没查过")
