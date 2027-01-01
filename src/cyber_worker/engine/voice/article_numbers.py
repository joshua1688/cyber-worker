"""引的条号核对（article citation）：回答写了「某法第几条」，查到的内容里要有这部法规的这一条。

法规名记得住、条号常记串：查到的那页只有前几条，也会凭印象写一个。条号写汉字、写数字都认。
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

SHOWN = 5
FULL_NAME = 5  # 比这短的多半是简称（消法、司法解释），原文里不会这么写：只对条号
_N = r"(\d{1,4}|[一二三四五六七八九十百千零〇两]{1,9})"
_ARTICLE = re.compile(rf"第\s*{_N}\s*条(?!街|路|线|生产线|评论|消息|建议|视频|新闻|微博)")
_LAW = r"(?:法典|法|条例|规定|办法|细则|解释|准则|规则|规范|章程)"
# 条号前面最近的法规名：《某某条例》第几条、某某法（2024 年施行）第几条
_NAMED = re.compile(rf"《([^》\n]{{2,60}})》|([\u4e00-\u9fff]{{2,24}}{_LAW})(?=第|[^\u4e00-\u9fff]|$)")
# 夹着施行年份、前面几条的，说的还是这部法规
_JOIN = re.compile(r"[\s（）()\d年月日起施行修正版*]*"
                   r"|(?:[^。；\n]{0,30}第[^。；\n]{1,8}条(?:第[^。；\n]{1,8}[款项])?[、，,和及]\s*)+")
_DIGIT = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"〇": 0, "两": 2}
_UNIT = {"十": 10, "百": 100, "千": 1000}


def number(text: str) -> int:
    """「五百六十三」「563」都是 563。"""
    if text.isdigit():
        return int(text)
    total = digit = 0
    for c in text:
        if c in _UNIT:
            total += (digit or 1) * _UNIT[c]
            digit = 0
        else:
            digit = _DIGIT[c]
    return total + digit


_TITLED = re.compile(rf"《([^》\n]{{2,40}}{_LAW})》")
_PLAIN = re.compile(r"中华人民共和国|\s|（[^）]*）|\([^)]*\)")


def unsourced_laws(text: str, known: str) -> list[str]:
    """稿子里用书名号点了名、用户没说过、查到的内容里也没有的法规：凭记忆写的，可能早就改名、废止了。"""
    said = _PLAIN.sub("", known)
    return [n for n in dict.fromkeys(_TITLED.findall(text)) if _PLAIN.sub("", n) not in said][:SHOWN]


def cited(text: str) -> list[tuple[str, int]]:
    """（法规名, 第几条），按先后不重复；前面没写是哪部法规的不算。"""
    out: list[tuple[str, int]] = []
    for line in text.replace("*", "").splitlines():
        names = list(_NAMED.finditer(line))
        for m in _ARTICLE.finditer(line):
            before = [n for n in names if n.end() <= m.start()]
            if before and _JOIN.fullmatch(line[before[-1].end():m.start()]):
                out.append(((before[-1][1] or before[-1][2]).strip(), number(m[1])))
    return list(dict.fromkeys(out))


def _core(name: str) -> str:
    return re.sub(r"^(?:但是|不过|而且|但|而|且|依据|根据|按照|按|依照|参照|违反|依|看)+|中华人民共和国|\W+", "", name)


def unproved(answer: str, read: Iterable[str]) -> list[tuple[str, int]]:
    """查到的内容里没有的：没有哪一份既提到这部法规、又有这一条。"""
    read = list(read)
    texts = [(re.sub(r"\W+", "", t), {number(m[1]) for m in _ARTICLE.finditer(t)}) for t in read]
    titles = {_core(x) for t in read for x in _TITLED.findall(t)}

    def named(law: str) -> str:
        """没加书名号的，前面几个字可能是句子里的话（「我查过民法典」）：以查到的内容里书名号里的全名为准。"""
        return max((x for x in titles if _core(law).endswith(x)), key=len, default=law)
    return [(law, n) for law, n in ((named(x), n) for x, n in cited(answer))
            if not any(n in have and (len(_core(law)) < FULL_NAME or _core(law) in plain) for plain, have in texts)]


def flaw(answer: str, read: Sequence[str]) -> tuple[str, str] | None:
    """（要模型改的话，没改成时告诉用户的话）；都对得上是 None。"""
    if not (bad := unproved(answer, read)):
        return None
    named = "、".join(f"《{law}》第 {n} 条" for law, n in bad[:SHOWN])
    return (f"{named}：查到的内容里没有这一条，条号可能记串了。把「法规名 + 条号 + 原文」写进同一次 web_search 的 queries，"
            "照查到的原文改条号和内容；查不到原文的只写法规名和它说的意思，不写第几条，也不要写成引用的原话",
            f"{named} 的条号没核实，用之前查一下原文")
