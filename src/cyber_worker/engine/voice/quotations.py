"""引文核对（quote attribution）：回答写了「《某书》"原句"」「某人"原句"」，原句和出处都要在这次读到的内容里对得上。

模型凭记忆写诗文、法条、名人的话，常把原句记错、安到别的书或别的人头上。没查过资料的闲聊不走这里。
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import NamedTuple

QUOTE_MIN = 4    # 引的话至少几个字才核对：太短的多半是词，不是原句
CLAUSE_MIN = 4   # 整句对不上时按标点拆开，这么长的小句才逐个找
NEAR = 600       # 出处离原句这么多字以内，才算说的是它
SHOWN = 6

_QUOTED = r"[“\"「『]([^”\"」』\n]{4,80})[”\"」』]"
_WORK = re.compile(r"《([^》\n]{1,30})》[^“\"「『《\n，,。；;！？说喊叫想]{0,12}" + _QUOTED)  # 隔着逗号、「他说」的不是引这本书
_PERSON = re.compile(r"(?:出处[：:]|出自|语出|源自|取自)[*\s]*([\u4e00-\u9fff]{2,4}?)(?:的|写的|说的)?[：:\s]*" + _QUOTED)
_KIND = re.compile(r"(?:诗|词|曲|文|赋|典|句|语|书|古籍|成语|俗语|民歌|网络)$")  # 「宋词」「古诗」是哪一类，不是人名
_SKIP = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]+")
_CLAUSE = re.compile(r"[，,。；;！!？?、：:…\s]+")


class Quote(NamedTuple):
    origin: str  # 说是出自哪里：书名、篇名或人名
    words: str


def _plain(text: str) -> str:
    return _SKIP.sub("", text)


def quotes(answer: str) -> list[Quote]:
    """回答里带出处的引文，按先后、不重复。"""
    found = [(m.start(), Quote(m[1], m[2])) for m in _WORK.finditer(answer)]
    found += [(m.start(), Quote(m[1], m[2])) for m in _PERSON.finditer(answer) if not _KIND.search(m[1])]
    return list(dict.fromkeys(q for _, q in sorted(found) if len(_plain(q.words)) >= QUOTE_MIN))


def _places(words: str, text: str) -> list[int]:
    """原句在这份内容里的位置；整句没有，就要每个小句都有。"""
    if (whole := _plain(words)) in text:
        return [m.start() for m in re.finditer(re.escape(whole), text)]
    parts = [p for x in _CLAUSE.split(words) if len(p := _plain(x)) >= CLAUSE_MIN]
    if len(parts) < 2 or not all(p in text for p in parts):
        return []
    return [m.start() for m in re.finditer(re.escape(parts[0]), text)]


def _names(origin: str) -> list[str]:
    """《诗经·郑风·野有蔓草》：哪一段对上都行。"""
    return [p for x in re.split(r"[·・•.\-—\s]+", origin) if len(p := _plain(x)) >= 2] or [_plain(origin)]


def unproved(answer: str, read: Iterable[str]) -> tuple[list[Quote], list[Quote]]:
    """（读到的内容里没有这句的，有这句、可旁边没提这个出处的）。"""
    asked = quotes(answer)
    if not asked:
        return [], []
    texts = [t for x in read if (t := _plain(x))]
    unseen, elsewhere = [], []
    for q in asked:
        at = [(t, i) for t in texts for i in _places(q.words, t)]
        if not at:
            unseen.append(q)
        elif not any(name in t[max(0, i - NEAR):i + NEAR] for t, i in at for name in _names(q.origin)):
            elsewhere.append(q)
    return unseen, elsewhere


def flaw(answer: str, read: Sequence[str]) -> tuple[str, str] | None:
    """（要模型改的话，没改成时告诉用户的话）；都对得上是 None。"""
    unseen, elsewhere = unproved(answer, read)
    if not unseen and not elsewhere:
        return None
    told = []
    if unseen:
        told.append("这几句在查到的内容里没有：" + "；".join(f"「{q.words}」" for q in unseen[:SHOWN]))
    if elsewhere:
        told.append("这几句查到了，可那里没说出自你写的地方："
                    + "；".join(f"「{q.words}」（你写的是{q.origin}）" for q in elsewhere[:SHOWN]))
    names = "」「".join(q.words for q in [*unseen, *elsewhere][:SHOWN])
    return ("引的原话和出处要核对。" + "。".join(told) + "。把这几句各加「出处」写进同一次 web_search 的 queries 一起搜，"
            "照搜到的改原句、书名和作者；搜不到的换一条有依据的，或者写明「出处没核实」",
            f"「{names}」的出处没核实")
