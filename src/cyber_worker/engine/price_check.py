"""用户要查现在的价，价格表里却有几样没查就写了：退回去把这几样一次搜完。

一行算有依据：标了出处、出处里真有这个数；或者没标，但读到的某一篇里这样东西的名字旁边就写着这个价。
写明是估的、没查到的不算。
"""
from __future__ import annotations

import re

from cyber_worker.engine import cite
from cyber_worker.engine.cite import MARK, Sources

ASKS = re.compile(r"查[^，。；\n]{0,8}(?:价|多少钱)|(?:现在|当前|目前|最新)的?价|比(?:比|个|一下)?价")
_HONEST = re.compile(r"估|没查到|未查到|查不到|没找到|免费|自备|已有")
_PRICE = re.compile(r"(?<![\d.])(\d{2,6}(?:\.\d+)?)(?![\d.])")
_TOTAL = re.compile(r"合计|总计|共计|总价|小计")
_MODEL = re.compile(r"[A-Za-z]*\d[A-Za-z0-9]{2,}|[A-Za-z]{4,}")
_HAN = re.compile(r"[\u4e00-\u9fff]{2,}")
AT_LEAST, SHARE = 2, 1 / 3  # 至少这么多样、占到这么多，才值得再查一轮
SHOWN = 8
NEAR = 80  # 价和名字离这么多个字以内，才算说的是它的价：一篇里别处有个一样的数不算


def _cells(line: str) -> list[str]:
    return [c.strip().replace("**", "") for c in line.strip().strip("|").split("|")]


def _tables(answer: str) -> list[tuple[str, list[list[str]]]]:
    """（表上面最近的小标题, 一行行的格子）：按东西分节、每节列各家价的，东西的名字在小标题里。"""
    out: list[tuple[str, list[list[str]]]] = []
    rows: list[list[str]] = []
    title = ""
    for line in [*answer.splitlines(), ""]:
        if line.lstrip().startswith("|"):
            rows.append(_cells(line))
            continue
        if rows:
            out.append((title, rows))
            rows = []
        if line.startswith("#"):
            title = MARK.sub("", line).strip("# *")
    return out


def _names(text: str) -> list[str]:
    """认这样东西的几个字：型号，和中文名的头两个字。"""
    text = MARK.sub("", text)
    return _MODEL.findall(text) + [w[:2] for w in _HAN.findall(text)]


def _backed(row: list[str], price: str, about: str, sources: Sources) -> bool:
    nums = tuple(int(n) for cell in row for n in MARK.findall(cell))
    if nums and not cite.missing_figures(f"{price}元", nums, sources):
        return True
    names = [n.casefold() for n in _names(about)]
    there = re.compile(rf"(?<![\d.]){re.escape(price)}(?:\.0+)?(?![\d.])\s*(?:元|块|¥|起)|[¥￥]\s*{re.escape(price)}(?![\d.])")
    for s in sources.items:
        text = f"{s.title}\n{s.text}".casefold()
        if any(n in text[max(0, m.start() - NEAR):m.end() + NEAR] for m in there.finditer(text) for n in names):
            return True
    return False


def unsourced(task: str, answer: str, sources: Sources) -> list[str]:
    """价没有依据的几样东西的名字；不到两样、或者只占一小部分的不提。"""
    if not ASKS.search(task) or not sources.items:
        return []
    bare: list[str] = []
    total = 0
    for title, rows in _tables(answer):
        column = [k for k, name in enumerate(rows[0]) if "价" in name] if len(rows) >= 4 else []
        if len(column) != 1:
            continue
        k = column[0]
        for row in rows[2:]:
            m = _PRICE.search(MARK.sub("", row[k]).replace(",", "")) if k < len(row) else None
            if not m or _TOTAL.search(row[0]):
                continue
            total += 1
            about = " ".join([title, *(c for i, c in enumerate(row[:3]) if i != k)])
            if not _HONEST.search(row[k]) and not _backed(row, m[1], about, sources):
                name = MARK.sub("", " ".join(row[:k][:2])).strip()[:30]
                bare.append(f"{name} {m[1]} 元" + (f"（{title[:16]}）" if title else ""))
    return bare[:SHOWN] if len(bare) >= AT_LEAST and len(bare) >= total * SHARE else []
