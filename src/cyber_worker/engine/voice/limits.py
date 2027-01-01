"""用户给的上限（钱、尺寸、时间、重量、个数）：从他的话里读出来，和回答里写的数比。
只看两处：方案的合计超没超；哪一项超了却没说。比较时如实写着「超了」的那一项不算。"""
from __future__ import annotations

import re
from dataclasses import dataclass

_UNITS = {"元": ("钱", 1), "块": ("钱", 1), "块钱": ("钱", 1), "万元": ("钱", 1e4), "万": ("钱", 1e4),
          "毫米": ("长", 1), "mm": ("长", 1),
          "厘米": ("长", 10), "cm": ("长", 10), "公分": ("长", 10),
          "米": ("长", 1000),
          "分钟": ("时", 1), "小时": ("时", 60), "克": ("重", 1), "g": ("重", 1),
          "公斤": ("重", 1000), "kg": ("重", 1000),
          "斤": ("重", 500), "集": ("集", 1), "页": ("页", 1)}
_NUM = r"(\d+(?:\.\d+)?)"
_UNIT = "(" + "|".join(sorted(_UNITS, key=len, reverse=True)) + r")(?![a-zA-Z])"
_RANGE = r"(?:\s*[-–—~～至到]+\s*[¥￥]?\s*(\d+(?:\.\d+)?))?"
_BUDGET = re.compile(rf"(一年|每年|一个月|每个?月|一天|每天|每人|人均)?[^，。；\n]{{0,2}}预算"
                     rf"[^\d，。；）)\n]{{0,6}}{_NUM}\s*(万)?")
_EACH = re.compile(rf"(每人|人均)[^\d，。；）)\n]{{0,4}}{_NUM}\s*(万)?")
_WITHIN = re.compile(rf"{_NUM}\s*(?:{_UNIT})?\s*(?:以内|之内|以下)")
_AT_MOST = re.compile(rf"(?:不超过|别超过?|不要超过?|不能超过?|最多|控制在|上限)\s*{_NUM}\s*{_UNIT}")
_SIDE = re.compile(rf"(宽|深|高|厚|长)度?\s*(?:只有|是|为|约)?\s*{_NUM}\s*(?:{_UNIT})?")
_ROOM_FOR = re.compile(r"位置?|空间|柜|放得?下|塞|以内|不超过|最多|留给")  # 说的是能放多大，不是东西本身多大
_TIERS = re.compile(r"分[一二两三四五\d]+档|\d\s*(?:到|至|-|–|~)\s*\d+[^，。；\n]{0,8}(?:以上|档)")
_TOTAL = re.compile(r"合计|总计|共计|总价|总花费|总费用|总时长|加起来|一共|总共")
_PERIOD = re.compile(r"学期|一年|每年|全年|一个月|每个?月|/月|一天|每天|日均|每人|人均|/人")
_SAID_OVER = re.compile(r"超|不符|不满足|不合|✗|❌|×|塞不|放不|装不|不够|大于|多了|不行|排除|不推荐|[宽深高厚长]了|差一点")
_SUPPOSE = re.compile(r"如果|要是|量一?下|实际|建议|留|至少|普遍|一般都?在")
_PEOPLE = re.compile(r"(\d+|[两二三四五六七八九十])\s*个?人(?!民)")
_COUNT = dict(zip("二三四五六七八九十", range(2, 11), strict=True)) | {"两": 2}
NEAR = 3    # 同一款写在几行里：上下这几行说了超也算说了
_PRICE = re.compile(r"价格|售价|到手价|参考价")
_CLEAN = re.compile(r"\*\*|\[\d+\]|(?<=\d),(?=\d{3})")

ROOM = 0.9  # 开头给模型的合计留一成：它估的价常常往上飘


@dataclass(frozen=True)
class Limit:
    kind: str        # 钱 / 长 / 时 / 重 / 集 / 页
    most: float      # 换成最小单位
    said: str        # 用户的说法
    side: str = ""   # 宽 / 深 / 高……
    period: str = ""


def _size(number: str, unit: str) -> tuple[str, float]:
    kind, times = _UNITS[unit]
    return kind, float(number) * times


def limits(text: str) -> list[Limit]:
    """用户话里的上限。分了几档价位的不算上限。"""
    if _TIERS.search(text):
        return []
    out = [Limit("钱", float(m[2]) * (1e4 if m[3] else 1), f"{m[2]}{m[3] or ''} 元", period=m[1] or "")
           for pattern in (_BUDGET, _EACH) for m in pattern.finditer(text)]
    for m in _AT_MOST.finditer(text):
        kind, most = _size(m[1], m[2])
        out.append(Limit(kind, most, f"{m[1]} {m[2]}"))
    for m in _WITHIN.finditer(text):
        if not m[2] and not any(x.kind == "钱" for x in out) and not re.search(r"价|买|钱", text):
            continue
        kind, most = _size(m[1], m[2] or "元")
        out.append(Limit(kind, most, f"{m[1]} {m[2] or '元'}"))
    for clause in re.split(r"[，。；\n]", text):
        sides = list(_SIDE.finditer(clause)) if _ROOM_FOR.search(clause) else []
        unit = next((m[3] for m in reversed(sides) if m[3]), "")
        for m in sides if unit else []:
            kind, most = _size(m[2], m[3] or unit)
            if kind == "长":
                out.append(Limit(kind, most, f"{m[1]} {m[2]} {m[3] or unit}", m[1]))
    if (people := _PEOPLE.search(text)) and (one := next((x for x in out if x.period in ("每人", "人均")), None)):
        count = _COUNT.get(people[1]) or int(people[1])
        if count > 1:
            out.append(Limit("钱", one.most * count, f"每人 {one.said}，{count} 个人 {one.most * count:g} 元"))
    return list({(x.kind, x.side, x.period, x.most): x for x in out}.values())


def _amounts(line: str, kind: str) -> list[tuple[float, float, str]]:
    """这一行里这一类的数（低、高、原文）。区间写成两头。"""
    money = rf"[¥￥]\s*{_NUM}{_RANGE}|" if kind == "钱" else ""
    out = []
    for m in re.finditer(rf"{money}{_NUM}{_RANGE}\s*{_UNIT}", line):
        g = m.groups()
        if money and g[0]:
            low, high, times = g[0], g[1], 1.0
        else:
            low, high, unit = g[-3:]
            if _UNITS[unit][0] != kind:
                continue
            times = _UNITS[unit][1]
        out.append((float(low) * times, float(high or low) * times, m[0].strip()))
    return out


def _lines(answer: str) -> list[str]:
    """逐行；只写着「合计」的标题和它下面那行算一行。"""
    out: list[str] = []
    for line in filter(None, (x.strip() for x in _CLEAN.sub("", answer).splitlines())):
        if out and _TOTAL.search(out[-1]) and not re.search(r"\d", out[-1]) and len(out[-1]) < 20:
            out[-1] += " " + line
        else:
            out.append(line)
    return out


def total_over(text: str, answer: str) -> str:
    """回答里第一个合计就超了上限的那句；没超是空的。后面写着的备选、比较不看。"""
    found, lines = limits(text), _lines(answer)
    for limit in found:
        if limit.side:
            continue
        for line in lines:
            if not (word := _TOTAL.search(line)):
                continue
            period = _PERIOD.search(line)
            if (period[0] if period else "") != limit.period and (period or limit.period in ("每人", "人均", "一天", "每天")):
                continue
            after = line[word.start():]
            sums = _amounts(re.split(r"[。；，,（(]", after)[0], limit.kind)
            if not sums:
                continue
            low, _, wrote = sums[-1]  # 「179 + 268 + 100 = 547 元」：等号后面的才是合计
            if low > limit.most:
                return f"{word[0]} {wrote}」，上限是「{limit.said}"
            break
    return ""


def silent_over(text: str, answer: str) -> list[str]:
    """有一项超了上限，那一行却没说超了的。"""
    out = []
    lines = _lines(answer)
    for limit in limits(text):
        for i, line in enumerate(lines):
            label = rf"{limit.side}度?" if limit.side else _PRICE.pattern if limit.kind == "钱" and not limit.period else ""
            if not label or _SUPPOSE.search(line) or _TOTAL.search(line) or not (m := re.search(label, line)):
                continue
            here = _amounts(line[m.end():m.end() + 24], limit.kind)
            around = "\n".join(lines[max(0, i - NEAR):i + NEAR + 1])
            if here and here[0][0] > limit.most and not _SAID_OVER.search(around):
                out.append(f"{line[m.start():m.end()]} {here[0][2]}」超过了用户的「{limit.said}")
    return list(dict.fromkeys(out))[:4]


def hint(text: str) -> str:
    """动笔前给模型的一句：上限是多少，几样加起来的按几成排。没给上限是空的。"""
    found = limits(text)
    if not found:
        return ""
    money = next((x for x in found if x.kind == "钱" and not x.period), None)
    room = f"。几样要加起来的，合计排在 {money.most * ROOM:g} 元左右，先加好再写" if money else ""
    return (f"用户给的上限是硬条件：{'、'.join(x.said for x in found)}{room}。每一样都对一遍，超了的换掉；"
            "实在没有合适的才列，并写明超了多少")
