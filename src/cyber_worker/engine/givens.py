"""算之前先列条件（stated assumptions）：每个数是什么、从哪来。算式没错、数拿错了，结果一样是错的，光重算算不出来。

程序核对它真在用户的话里、真在那一条出处里；对不上的当场说，不带着错的数往下算。
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence

from cyber_worker.engine.bands import amount
from cyber_worker.engine.cite import Sources

SAID, GUESSED = "用户说的", "估的"
UNKNOWN_SHOWN = 6
_FIGURE = re.compile(r"\d+(?:\.\d+)?")
_CITED = re.compile(r"^\D{0,4}(\d{1,3})\D{0,2}$")
# 式子里本来就有的数：换算时间、百分比、取平均用的，不用问从哪来
_PLAIN = {float(x) for x in (*range(13), 24, 30, 31, 52, 60, 100, 365, 1000, 10000)}


def _numbers(text: str) -> set[float]:
    return {float(x) for x in _FIGURE.findall(re.sub(r"(?<=\d)[,，](?=\d{3})", "", text))}


def _written(value: str, text: str) -> bool:
    """这个数写在这段话里没有：60% 和 0.6、1.2 万和 12000 都算同一个。"""
    there = _numbers(text)
    return all(any(y in there for y in (x, round(x * 100, 6), round(x / 100, 8), round(x / 10000, 8), round(x * 10000, 6)))
               for x in _numbers(value))


def checked(givens: Sequence[Mapping] | None, said: str, sources: Sources) -> tuple[dict[str, str], list[str]]:
    """（名字 → 数，给模型看的每条一行）。对不上的不进算式：用到它的那几个式子自然算不了。"""
    known: dict[str, str] = {}
    lines = []
    for x in givens or []:
        name, value, origin = (str(x.get(k) or "").strip() for k in ("name", "value", "from"))
        if not name or not _FIGURE.search(value):
            continue
        cited = _CITED.match(origin)
        source = sources.get(int(cited[1])) if cited else None
        if source is not None:
            ok, whose = _written(value, f"{source.title} {source.text}"), f"[{source.n}]"
        elif "用户" in origin:
            ok, whose = _written(value, said), SAID
        else:  # 没说从哪来的一律当估的
            ok, whose = True, GUESSED
        if ok:
            known[name] = value if re.search(r"[%％]", value) else f"{amount(value):.10g}"
            lines.append(f"{name}：{value}（{whose}）")
        else:
            where = "用户的话" if whose == SAID else whose
            lines.append(f"{name}：{value} 没收，{where} 里没有这个数，没用它算。照原文改，或者 from 写「估的」")
    return known, lines


def unknown(exprs: Iterable[str], texts: Iterable[str]) -> list[str]:
    """式子里直接写的数，用户没说过、查到的里也没有：不知道从哪来的。"""
    read = " ".join(texts)
    seen = [x for e in exprs for x in _FIGURE.findall(str(e).replace(",", ""))]
    return [x for x in dict.fromkeys(seen) if float(x) not in _PLAIN and not _written(x, read)][:UNKNOWN_SHOWN]
