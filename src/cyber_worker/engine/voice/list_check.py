"""用户要几个就数几个：清单够不够数、有没有重样的（engine/voice/deliverable、交差检查都用）。"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

_CN = {c: i for i, c in enumerate("一二三四五六七八九十", 1)} | {"两": 2}
_ASKED = re.compile(r"(?:起|取|给|列|推荐|写|想|找|来|挑|选|出|整理|准备|搜)(?:[^，。！？；：\n\d]{0,10}?)"
                    r"(\d{1,2}|[两三四五六七八九十])\s*(个|条|款|种|本|部|道|句|家|首|样|项)(?!字|月|小时|人|星期|礼拜|多月)")
_ITEM = re.compile(r"^\s{0,3}(?:#{1,6}\s*)?(?:\*\*)?(\d{1,3})[.、)）]\s*(.+)$")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_NAME_END = re.compile(r"[：:（(—–·，,。]|\s-\s")
_SHORT = re.compile(r"只(?:有|找到|想到|查到|挑出|够|能给)|不够|没凑|凑不|少了?\s*\d*\s*(?:个|条)")
_NAMED = re.compile(r"[\u4e00-\u9fff]{2,6}")
_SOURCE = re.compile(r"[\s\-*•]*(?:出处|出自|典出|典故|取自|语出)")
_FAMILY = re.compile(r"姓\s*([\u4e00-\u9fff]{1,2})")
_QUOTED = re.compile(r"[“\"「]([^”\"」]+)[”\"」]")
_TITLE = re.compile(r"《([^》]+)》")
NAMES_MIN = 3   # 至少这么多个名字才看得出哪个字是大家都有的
QUOTE_MIN = 4   # 引的字比这少：只是点了个字，不是引原文
SAME_BODY = 0.9  # 没说要几个时：名字一样、说明也几乎一字不差，才算同一条写了两遍


def asked(text: str) -> int:
    """用户明说要几个；没说是 0。说了好几个数的不猜。"""
    found = {int(m[1]) if m[1].isdigit() else _CN[m[1]] for m in _ASKED.finditer(text)}
    return found.pop() if len(found) == 1 else 0


def lists(answer: str) -> list[list[tuple[str, str]]]:
    """回答里每一串编了号的清单：(名字, 这一条的全文)。编号回到 1 = 新的一串。"""
    out: list[list[tuple[str, str]]] = []
    for line in answer.split("\n"):
        if m := _ITEM.match(line):
            if m[1] == "1" or not out:
                out.append([])
            bold = _BOLD.search(m[2])
            name = bold[1] if bold else _NAME_END.split(m[2], maxsplit=1)[0]
            out[-1].append((re.sub(r"[\s*「」《》\"“”：:]", "", name), m[2]))
        elif out and line.strip():
            name, body = out[-1][-1]
            out[-1][-1] = (name, f"{body}\n{line.strip()}")
    return out


def repeats(text: str, answer: str) -> list[tuple[int, int, str]]:
    """同一串里重样的：（前一条, 后一条, 名字）。没说要几个时，说明也差不多才算（「上午」出现两次是正常的）。"""
    many = asked(text)
    for items in lists(answer):
        first: dict[str, int] = {}
        out = []
        for i, (name, body) in enumerate(items):
            if not 2 <= len(name) <= 24:
                continue
            j = first.setdefault(name, i)
            if j != i and ((many and len(items) >= many // 2)
                           or SequenceMatcher(None, items[j][1], body, autojunk=False).ratio() >= SAME_BODY):
                out.append((j + 1, i + 1, name))
        if out:
            return out
    return []


def unrelated_quotes(text: str, answer: str) -> list[str]:
    """起的名字引了原文当出处，引文和篇名里却没有名字用的字：返回这些名字。姓不算；没说姓什么的，大家都有的字不算。"""
    family = _FAMILY.search(text)
    out: list[str] = []
    for items in lists(answer):
        names = [name for name, _ in items if _NAMED.fullmatch(name)]
        if len(names) < NAMES_MIN or len(names) < len(items):
            continue
        shared = set.intersection(*map(set, names))
        if family:  # 用户指定要用的字也是大家都有的：引文里有它，算对得上
            shared &= set(next((names[0][:n] for n in (2, 1) if family[1].startswith(names[0][:n])), names[0][:1]))
        for name, body in items:
            source = next((line for line in body.split("\n") if _SOURCE.match(line)), "")
            source = _before_own_name(source, name)
            quotes = [q for q in _QUOTED.findall(source) if len(q) >= QUOTE_MIN]
            there = set("".join(quotes + _TITLE.findall(source)))
            if quotes and not (set(name) - shared) & there:
                out.append(name)
    return out


def _before_own_name(source: str, name: str) -> str:
    """从引号里写着名字本身（「知许」：被懂得、被期许）那儿起是自己的解释，不是引的原文。"""
    for m in _QUOTED.finditer(source):
        if set(m[1]) <= set(name):
            return source[:m.start()]
    return source


def flaw(text: str, answer: str) -> tuple[str, str] | None:
    """（要模型改的话，没改成时告诉用户的话）；没毛病是 None。"""
    out = []
    if again := repeats(text, answer):
        pairs = "；".join(f"第 {b} 条和第 {a} 条都是「{name}」" for a, b, name in again[:4])
        out.append((f"清单里有重样的：{pairs}。重样的换成新的，每条都要和别的不一样；实在想不出就去掉，照实说只有几条",
                    f"{pairs}，重了"))
    if loose := unrelated_quotes(text, answer):
        named = "」「".join(loose)
        out.append((f"「{named}」的出处对不上：引的原文里没有名字用的字。换成真有这个字、你拿得准的原文；"
                "没有就写「没有出处，取字面的意思」，不要硬凑一句", f"「{named}」的出处和名字对不上，别当真"))
    if out:
        return "；".join(ask for ask, _ in out), "；".join(told for _, told in out)
    many, most = asked(text), max((len(x) for x in lists(answer)), default=0)
    if many and 2 <= most < many and not _SHORT.search(answer):
        return (f"用户要 {many} 个，这份只有 {most} 个：补够，补的不要和前面重样；实在不够就照实说只有几个、为什么",
                f"你要 {many} 个，这里只有 {most} 个")
    return None
