"""查过网以后写的两种话要拿查到的原文验一遍（grounding of negatives and attributes）：

- 说某样东西「没有」：搜不到不等于没有，要有一处原文写明没有才能这么说。
- 说某样东西符合用户的条件：原文讲它的那一段里得写着这个条件。

哪几句可疑由核对的模型挑，这里只看原文，不靠它记得的事。
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

NEAR = 160     # 名字前后各看多少字
ALIKE = 0.4    # 原文那句和回答这句有这么多字对得上，才算讲的同一件事
_NOT_FOUND = re.compile(r"(?:没有?|未)(?:能)?(?:查|搜|找|读|看)到|查不到|搜不到|找不到|没查|不确定")
_ABSENT = re.compile(r"没有|没(?=[^有])|暂无|尚无|并无|无(?:比赛|赛事|需|此)|不存在|"
                     r"不支持|不提供|不设|尚未|还未|未(?:公布|开|上)|"
                     r"空档|休赛|停赛|停办|停产|取消|间歇|\bno\b|\bnot\b|\bnone\b|without", re.I)
_SENTENCE = re.compile(r"[^。！？!?；;\n]+")


def _bare(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).lower()


def _pairs(text: str) -> set[str]:
    bare = _bare(_ABSENT.sub("", text))
    return {bare[i:i + 2] for i in range(len(bare) - 1)}


def claims_absence(quote: str) -> bool:
    """这句在说外面的某样东西没有；说自己没查到的不算。"""
    return bool(_ABSENT.search(quote)) and not _NOT_FOUND.search(quote)


def absence_backed(quote: str, read: Iterable[str]) -> bool:
    """查到的原文里有没有一句写明了没有这样东西。"""
    want = _pairs(quote)
    return not want or any(_ABSENT.search(s) and len(want & _pairs(s)) >= ALIKE * len(want)
                           for text in read for s in _SENTENCE.findall(text))


def has_attribute(item: str, need: str, read: Sequence[str]) -> bool:
    """原文讲到这样东西的地方，写没写它有用户要的这一点。"""
    name, need = _bare(item), _bare(need)
    if not name or not need or need in name:
        return True
    for text in map(_bare, read):
        at = text.find(name)
        while at >= 0:
            if need in text[max(0, at - NEAR):at + len(name) + NEAR]:
                return True
            at = text.find(name, at + 1)
    return False
