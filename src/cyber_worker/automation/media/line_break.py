"""字幕折行（line breaking）：一个长分句折成几行，在词和词之间断，不把一个词拆在两行。

分词用系统自带的（macOS）；没有的平台一个字一个词，只靠下面几条规则。
"""
from __future__ import annotations

import re
from itertools import pairwise

NO_END = set("一二两三几这那每第不很最太把被和跟在我你他她")   # 这些字后面断开就不成话
NO_START = set("个多的了们么吗呢吧啊呀着过地得儿")            # 这些字不放在一行开头
LOOSE = NO_START | set("我你他她它就也都还又再说是有要会能去来")  # 单用很常见的字：旁边可以断
# 数量名词组（numeral-classifier phrase）：「一句话」「两块钱」「那个人」当一个词。名词只认单字的，常单用的字、数字不算
COUNTED = re.compile(r"[一二两三四五六七八九十几半每某这那]+[个句件条张块位次天年月口家只本份种场顿碗杯段样群点间道片篇首名辈]"
                     rf"(?![一二两三四五六七八九十几{''.join(sorted(LOOSE | NO_END))}])[^\W\d_a-zA-Z]")
PHRASE = re.compile(r"就是说|也就是|是不是|有没有|能不能|会不会|要不要")   # 口语里连着说的
LONE = 2   # 断出来这么短的一行，孤零零的不好看
IN_WORD, IN_RUN, AWKWARD = 9.0, 6.0, 4.0   # 断在词中间、断在一串单字中间（多半是没认出来的词）、断得不成话，各扣多少


def words(text: str) -> list[str]:
    """分成一个个词，标点跟在前一个词后面；连起来还是原文。"""
    try:
        from Foundation import NSString
    except ImportError:
        return re.findall(r"[A-Za-z0-9]+|.", text, re.S)
    whole = NSString.stringWithString_(text)
    starts: list[int] = []
    by_words = 3  # NSStringEnumerationByWords
    whole.enumerateSubstringsInRange_options_usingBlock_(
        (0, whole.length()), by_words, lambda sub, span, around, stop: starts.append(span[0]))
    if whole.length() != len(text):  # 有表情这种占两位的字：位置对不上，照一个字一个词
        return list(text)
    edges = [0, *(s for s in starts if s), len(text)]
    for m in [*COUNTED.finditer(text), *PHRASE.finditer(text)]:
        if m.end() in edges:  # 后面那个字自己就是一个词；是「一个朋友」的「朋」就不并
            edges = [e for e in edges if not m.start() < e < m.end()]
    return [text[a:b] for a, b in pairwise(edges) if b > a]


def _room(text: str) -> int:
    return len(re.sub(r"[\W_]+", "", text))


def width(text: str) -> float:
    """看起来有几个字宽：英文字母、数字算半个。"""
    return sum(0.5 if c.isascii() else 1.0 for c in re.sub(r"[\W_]+", "", text))


def _costs(text: str) -> dict[int, float]:
    """词和词之间的每个位置断开要扣多少；不在里面的位置是词中间。"""
    cost: dict[int, float] = {}
    at, cut = 0, words(text)
    for a, b in pairwise(cut):
        at += len(a)
        run = len(a) == len(b) == 1 and a not in LOOSE and b not in LOOSE
        cost[at] = IN_RUN * run + AWKWARD * (a[-1] in NO_END) + AWKWARD * (b[0] in NO_START)
        cost[at] += AWKWARD * (min(width(text[:at]), width(text[at:])) <= LONE)
    return cost


def halve(text: str) -> list[str]:
    """一行折成两行：尽量一样长，不拆词。"""
    cost = _costs(text)
    if not cost:
        return [text]
    best = min(cost, key=lambda k: abs(k - len(text) / 2) + cost[k])
    return [text[:best], text[best:]]


def wrap(text: str, room: int) -> list[str]:
    """折成几行，每行不超过 room 个字，尽量一样长。"""
    n = -(-_room(text) // room)
    if n <= 1:
        return [text]
    aim, cost = len(text) / n, _costs(text)
    spots = [k for k in range(1, len(text)) if _room(text[:k]) <= room and -(-_room(text[k:]) // room) < n]
    if not spots:  # 正好塞满，一点余地都没有
        spots = [k for k in range(1, len(text)) if _room(text[:k]) <= room]
    best = min(spots, key=lambda k: abs(k - aim) + cost.get(k, IN_WORD))
    return [text[:best], *wrap(text[best:], room)]
