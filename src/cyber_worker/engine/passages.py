"""网页正文里挑和要找的东西相关的段落（passage retrieval）：切成几百字一段，用 BM25 打分，挑分高的几段按原来的先后交回。
整页交给模型，又慢又容易看漏（尤其是本地小模型）；只交相关的几段。不问模型，程序算。"""
from __future__ import annotations

import math
import re
from collections import Counter

from cyber_worker.engine import clock_window

CHUNK = 400    # 一段大约多少字（按行拼，不从一句中间切）
BUDGET = 3000  # 默认最多交回多少字
K1, B = 1.5, 0.75  # BM25 的两个常数（业界默认值）
CELLS = " | "   # 表格的一行：格子之间这样隔开
IN_TIME = "\0钟点"  # 要找某个时段时，落在那一段里的钟点当成一个词来打分
TIME_WEIGHT = 3.0  # 它比一般的词要紧：一张车次表里别的字每一段都有，差别只在钟点
# 一格里是时间、价格：那一行是数据，不是表头（年份可以是）
_VALUE = re.compile(r"(?!(?:19|20)\d\d年?$)\D{0,2}\d[\d.,:：%]*\D{0,2}")
TIMED_MIN = 3   # 一张时刻表里至少这么多行落在时段里，才单独挑出来
GAP = "\n……\n"  # 挑出的段落之间：表示中间省掉了


def units(text: str) -> list[str]:
    """拿来比的小块：两个字一组的中文、英文单词（小写）、数字。"""
    text = text.lower()
    out = re.findall(r"[a-z][a-z0-9+#.-]{1,}|\d+(?:[.:]\d+)*", text)
    for run in re.findall(r"[一-鿿]+", text):
        out += [run[i:i + 2] for i in range(len(run) - 1)] or [run]
    return out


def _is_head(line: str) -> bool:
    return not any(_VALUE.fullmatch(c.strip()) for c in line.split(CELLS))


def _in_window(text: str, span: tuple[int, int]) -> str:
    """表格里写着钟点、可一个都不在要找的那段时间里的行去掉：不占名额，也不会看错行。别的字都留着。"""
    return "\n".join(x for x in text.splitlines()
                     if CELLS not in x or not clock_window.CLOCK.search(x) or clock_window.inside(x, span))


def _timed_rows(text: str, span: tuple[int, int], budget: int) -> list[str]:
    """钟点全在那段时间里的行：装得下就一行不落地给，漏一趟就会答成「一共只有两趟」。太少、装不下是空的，照旧按段挑。"""
    rows = [x for x in dict.fromkeys(text.splitlines())
            if CELLS in x and (n := len(clock_window.CLOCK.findall(x))) and clock_window.inside(x, span) == n]
    return rows if len(rows) >= TIMED_MIN and sum(map(len, rows)) + len(rows) <= budget else []


def chunks(text: str, size: int = CHUNK) -> list[str]:
    """按行拼成大约 size 字一段；一行本身太长就按句号切开。从表格中间断开的，下一段开头带上表头。"""
    lines: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        while len(line) > size * 1.5:
            cut = max((line.rfind(p, 0, size + 1) for p in "。！？.!?；;"), default=-1)
            cut = cut + 1 if cut > size // 3 else size
            lines.append(line[:cut])
            line = line[cut:].strip()
        if line:
            lines.append(line)
    out, cur, head = [], "", ""
    for line in lines:
        table = CELLS in line
        if cur and len(cur) + len(line) > size:
            out.append(cur)
            cur = head if table and len(head) < size // 2 else ""
        head = (head or (line if _is_head(line) else "")) if table else ""
        cur = f"{cur}\n{line}" if cur else line
    if cur:
        out.append(cur)
    return out


def pick(text: str, want: str, budget: int = BUDGET, given: str = "") -> tuple[str, int]:
    """（挑出的段落, 挑了几段）。正文不超过 budget 就整篇交回；要找的东西拆不出词，交回开头那部分。
    given：同一页上次交过的段落，不再挑；剩下的都不相关就是空的。"""
    if len(text) <= budget:
        return text, 0
    span = clock_window.window(want)
    if span and not given and (rows := _timed_rows(text, span, budget)):
        timed, left = set(rows), budget - sum(map(len, rows)) - len(rows)
        others = "\n".join(x for x in text.splitlines() if x not in timed)
        more, n = pick(others, want, left) if left >= CHUNK else ("", 0)
        return more + (GAP if more else "") + "\n".join(rows), n + 1
    if span:
        text = _in_window(text, span)
    parts = chunks(text, min(CHUNK, max(80, budget // 3)))  # 一段比预算小得多，才挑得出好几段
    query = set(units(want))
    if not query or len(parts) < 2:
        return text[:budget], 0
    docs = [Counter(units(p)) for p in parts]
    if span:
        query.add(IN_TIME)
        for d, p in zip(docs, parts, strict=True):
            if hits := clock_window.inside(p, span):
                d[IN_TIME] = hits
    avg = sum(sum(d.values()) for d in docs) / len(docs) or 1
    df = Counter(u for d in docs for u in d.keys() & query)
    n = len(docs)

    def score(d: Counter) -> float:
        size = sum(d.values()) or 1
        s = 0.0
        for u in query:
            tf = d.get(u, 0)
            if tf:
                idf = math.log(1 + (n - df[u] + 0.5) / (df[u] + 0.5))
                s += (TIME_WEIGHT if u == IN_TIME else 1) * idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * size / avg))
        return s

    ranked = sorted((i for i in range(n) if not given or parts[i] not in given), key=lambda i: -score(docs[i]))
    keep, used = [], 0
    for i in ranked:
        if score(docs[i]) <= 0 or used + len(parts[i]) > budget:
            continue
        keep.append(i)
        used += len(parts[i])
    if not keep:
        return ("" if given else text[:budget]), 0
    keep.sort()
    out, last = [], -2
    for i in keep:  # 挨着的段落连起来，中间隔开的用 GAP 标出省掉了
        out.append(("\n" if i == last + 1 else GAP if out else "") + parts[i])
        last = i
    return "".join(out), len(keep)
