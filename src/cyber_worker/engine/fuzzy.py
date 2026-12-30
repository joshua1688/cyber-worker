"""模糊找名字（fuzzy name matching）：用户说的和名单上的对不上时，按包含、读音、字形、首字母找最像的几个。

拿用户的说法和一份真实存在的名单（本地视频、程序、工作流、定时任务……）比，只给名单上真有的，不硬凑：
- 包含：「肖申克」→「肖申克的救赎」
- 读音一样：「萧申克」→「肖申克的救赎」、「牧神記」→「牧神记」（拼音一样，繁简体也一样）
- 读音接近：前后鼻音、平翘舌这类差一点的（「牧神级」→「牧神记」）
- 字形接近：错一两个字、多一两个字
- 首字母：「msj」→「牧神记」
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

from pypinyin import Style, lazy_pinyin
from rapidfuzz import fuzz

from cyber_worker.engine.shown import to_model

THRESHOLD = 80  # 低于这个分不算像
SOUND_NEAR = 88  # 拼音相似度到这个才算读音接近（拼音字母少，太低就什么都像）
SHAPE_NEAR = 80  # 字相似度到这个才算字形接近
SURE_GAP = 8  # 第一名比第二名高出这么多分才算「只可能是这一个」
_DROP = re.compile(r"[\s\W_]+", re.UNICODE)
_NUMBERED = re.compile(r"第?[\d一二三四五六七八九十百]+[集期话回季部篇]?")  # 一集、一期、一季的编号


@dataclass(frozen=True)
class Match:
    name: str
    score: float  # 0–100
    why: str  # 一样 / 包含 / 读音一样 / 读音接近 / 字形接近 / 首字母


def normalize(text: str) -> str:
    """比较用的样子：全角半角统一、不分大小写、去掉空格和标点。"""
    return _DROP.sub("", unicodedata.normalize("NFKC", str(text)).casefold())


@lru_cache(maxsize=4096)
def syllables(text: str) -> tuple[str, ...]:
    """一个字一个拼音（不带声调）；字母、数字原样一段。"""
    return tuple(p for p in lazy_pinyin(normalize(text), style=Style.NORMAL, errors="default") if p)


def initials(text: str) -> str:
    """每个拼音的首字母：「牧神记」→ msj。"""
    return "".join(p[0] for p in syllables(text) if p)


def _contains(small: tuple[str, ...], big: tuple[str, ...]) -> bool:
    n = len(small)
    return n > 0 and any(big[i:i + n] == small for i in range(len(big) - n + 1))


def _split_pinyin(text: str, like: tuple[str, ...]) -> tuple[str, ...]:
    """一串连着打的拼音按名字的拼音切开：「weixin」照着（wei, xin）切；切不开回空。"""
    for i in range(len(like)):
        out, rest = [], text
        for p in like[i:]:
            if not rest:
                break
            if not rest.startswith(p):
                break
            out.append(p)
            rest = rest[len(p):]
        if out and not rest:
            return tuple(out)
    return ()


def score(query: str, name: str) -> Match | None:
    """一个说法和一个名字有多像；不像回 None。"""
    q, n = normalize(query), normalize(name)
    if len(q) < 2 or not n:
        return None
    if q == n:
        return Match(name, 100, "一样")
    if q in n or (len(n) >= 2 and n in q):
        return Match(name, 95 - min(5, abs(len(n) - len(q)) / 2), "包含")
    qs, ns = syllables(q), syllables(n)
    if qs == ns or _contains(qs, ns):
        return Match(name, 92 - min(4, (len(ns) - len(qs)) / 2), "读音一样")
    if q.isascii() and q.isalpha() and len(q) >= 3 and _contains(_split_pinyin(q, ns), ns):
        return Match(name, 90, "读音一样")  # 打的全拼：「weixin」→「微信」
    if q.isascii() and q.isalpha() and len(q) >= 2 and q in initials(n):
        return Match(name, 85 if q == initials(n) else 82, "首字母")
    best: Match | None = None
    sound = fuzz.partial_ratio(" ".join(qs), " ".join(ns)) if len(qs) >= 2 else 0
    if sound >= SOUND_NEAR:
        best = Match(name, 0.9 * sound, "读音接近")
    shape = fuzz.partial_ratio(q, n) if len(q) >= 3 else fuzz.ratio(q, n)
    if shape >= SHAPE_NEAR and (best is None or 0.88 * shape > best.score):
        best = Match(name, 0.88 * shape, "字形接近")
    return best if best and best.score >= THRESHOLD - 10 else None


def rank(query: str, names: Iterable[str], limit: int = 5) -> list[Match]:
    """名单里和这个说法最像的几个，从像到不像；都不像回空。"""
    seen: dict[str, Match] = {}
    for name in names:
        m = score(query, name)
        if m and m.score >= THRESHOLD - 10 and (name not in seen or m.score > seen[name].score):
            seen[name] = m
    return sorted(seen.values(), key=lambda m: (-m.score, len(m.name)))[:limit]


def sure(matches: list[Match]) -> Match | None:
    """只可能是这一个：第一名够像，而且明显比第二名像。"""
    if not matches or matches[0].score < THRESHOLD:
        return None
    top = matches[0]
    rivals = [m for m in matches[1:] if top.score - m.score < SURE_GAP]
    # 接近的那几个只是它再加个编号（「牧神记」和「牧神记 第112集」）：还是它；多了别的字（「…4：终局之战」）就是另一个
    base = normalize(top.name)
    if any(not (base in normalize(m.name) and _NUMBERED.fullmatch(normalize(m.name).replace(base, "", 1)))
           for m in rivals):
        return None
    return top


def hint(query: str, matches: list[Match]) -> str:
    """给模型看的一句：没对上「X」，接近的有哪些、为什么像；没有就空。"""
    if not matches:
        return ""
    parts = "、".join(f"「{m.name}」（{m.why}）" for m in matches)
    one = sure(matches)
    tail = (f"多半就是「{one.name}」：用它，告诉用户你当成了它" if one
            else "拿不准是哪个就 ask_user 把这几个列成选项")
    return f"接近「{query}」的有：{parts}{to_model(tail)}"
