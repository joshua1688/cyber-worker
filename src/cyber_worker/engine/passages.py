"""网页正文里挑和要找的东西相关的段落（passage retrieval）：切成几百字一段，用 BM25 打分，挑分高的几段按原来的先后交回。
整页交给模型，又慢又容易看漏（尤其是本地小模型）；只交相关的几段。不问模型，程序算。"""
from __future__ import annotations

import math
import re
from collections import Counter

CHUNK = 400    # 一段大约多少字（按行拼，不从一句中间切）
BUDGET = 3000  # 默认最多交回多少字
K1, B = 1.5, 0.75  # BM25 的两个常数（业界默认值）
CELLS = " | "   # 表格的一行：格子之间这样隔开
GAP = "\n……\n"  # 挑出的段落之间：表示中间省掉了


def units(text: str) -> list[str]:
    """拿来比的小块：两个字一组的中文、英文单词（小写）、数字。"""
    text = text.lower()
    out = re.findall(r"[a-z][a-z0-9+#.-]{1,}|\d+(?:[.:]\d+)*", text)
    for run in re.findall(r"[一-鿿]+", text):
        out += [run[i:i + 2] for i in range(len(run) - 1)] or [run]
    return out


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
        head = (head or line) if table else ""
        cur = f"{cur}\n{line}" if cur else line
    if cur:
        out.append(cur)
    return out


def pick(text: str, want: str, budget: int = BUDGET) -> tuple[str, int]:
    """（挑出的段落, 挑了几段）。正文不超过 budget 就整篇交回；要找的东西拆不出词，交回开头那部分。"""
    if len(text) <= budget:
        return text, 0
    parts = chunks(text, min(CHUNK, max(80, budget // 3)))  # 一段比预算小得多，才挑得出好几段
    query = set(units(want))
    if not query or len(parts) < 2:
        return text[:budget], 0
    docs = [Counter(units(p)) for p in parts]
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
                s += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * size / avg))
        return s

    ranked = sorted(range(n), key=lambda i: -score(docs[i]))
    keep, used = [], 0
    for i in ranked:
        if score(docs[i]) <= 0 or used + len(parts[i]) > budget:
            continue
        keep.append(i)
        used += len(parts[i])
    if not keep:
        return text[:budget], 0
    keep.sort()
    out, last = [], -2
    for i in keep:  # 挨着的段落连起来，中间隔开的用 GAP 标出省掉了
        out.append(("\n" if i == last + 1 else GAP if out else "") + parts[i])
        last = i
    return "".join(out), len(keep)
