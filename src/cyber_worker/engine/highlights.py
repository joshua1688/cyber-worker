"""挑精华台词（highlight extraction，抽取式）：从整个视频说的话里挑出几个重点。

能放成一格的段落由程序先列好（整句、长短合适），模型只从里面选编号、排先后，话一个字都不改；
编号对不对、是不是太多由程序核对。
"""
from __future__ import annotations

import json
import math
from collections.abc import Collection, Sequence
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMUnavailable, Message

PROMPT = Path(__file__).parent / "prompts" / "highlights.md"
REVIEW = Path(__file__).parent / "prompts" / "highlights_review.md"
SPARE = 2.0           # 多要这么多倍备选：有的和别的重叠、复查时读不懂，换后面的
ROUNDS = 3
ENOUGH = 1.3          # 合格的有要的格数的这么多倍就不再挑（有的会互相重叠）
BATCH_CHARS = 24000   # 一次最多给模型看这么多字，更长的分几批，各批按字数分名额
SIZES = ((60, 3), (180, 4), (600, 6), (1800, 9))  # 视频不超过这么多秒，最多挑几个
MOST = 12


def most_for(seconds: float) -> int:
    """这么长的视频最多挑几个重点。"""
    return next((n for limit, n in SIZES if seconds <= limit), MOST)


def _clock(t: float) -> str:
    return f"{int(t) // 60}:{int(t) % 60:02d}"


def _batches(rows: list[str]) -> list[tuple[int, int]]:
    out, start, size = [], 0, 0
    for i, r in enumerate(rows):
        if size and size + len(r) > BATCH_CHARS:
            out.append((start, i))
            start, size = i, 0
        size += len(r)
    return [*out, (start, len(rows))] if rows else []


def check(raw: dict | None, first: int, last: int, most: int) -> tuple[list[int], str]:
    """模型写的 → 选中的编号（按模型给的先后，最重要的在前）；一个能用的都没有时说明哪里不对。"""
    got = raw.get("moments") if isinstance(raw, dict) else None
    if not isinstance(got, list):
        return [], "要有 moments 列表"
    numbers = [str(m.get("id") if isinstance(m, dict) else m).strip() for m in got]
    kept = list(dict.fromkeys(int(n) for n in numbers if n.isdigit() and first <= int(n) <= last))[:most]
    return kept, "" if kept else f"id 要写 {first} 到 {last} 之间的编号"


def pick(llm: LLM | None, title: str, passages: Sequence[tuple[float, str]], seconds: float, *,
         around: Sequence[tuple[str, str]] = (), first: Collection[int] = ()) -> list[int]:
    """passages：能选的段落（开始秒数, 原话）。返回选中的下标（从 0 数），先挑中的在前；没接模型、挑不出来是空的；
    一处都还没挑出来就连不上模型，照常抛出 LLMUnavailable。
    挑出来的再复查一遍，读不懂的去掉；不够数就从剩下的里再挑，最多 ROUNDS 轮。
    around：每段前面、后面紧挨着的话，复查时对照着看是不是从半句开始、停在半句；first：先只从这几段里挑一轮。"""
    if llm is None or not passages:
        return []
    kept: list[int] = []
    spare: list[int] = []   # 复查没过的：一段合格的都没有时才用
    for pool in ([first] if first else []) + [range(len(passages))] * ROUNDS:
        left = [k for k in range(len(passages)) if k in pool and k not in kept and k not in spare]
        try:
            found = _choose(llm, title, [(k, *passages[k]) for k in left], seconds)
        except LLMUnavailable:
            if not kept and not spare:  # 连不上和「没有重点」是两回事：让调用方说清楚
                raise
            break
        good = review(llm, passages, found, around) if found else []
        kept += good
        spare += [k for k in found if k not in good]
        if len(kept) >= most_for(seconds) * ENOUGH or (not found and pool is not first):
            break
    return kept or spare


def _choose(llm: LLM, title: str, passages: Sequence[tuple[int, float, str]], seconds: float) -> list[int]:
    """问一轮：从这些段落（编号, 开始秒数, 原话）里挑，返回编号。"""
    rows = [f"{i}　{_clock(t)}　{text}" for i, (_, t, text) in enumerate(passages, 1)]
    total, most = sum(map(len, rows)), math.ceil(most_for(seconds) * SPARE)
    out: list[int] = []
    for a, b in _batches(rows):
        share = max(1, round(most * sum(map(len, rows[a:b])) / total))
        ask = PROMPT.read_text(encoding="utf-8").strip().format(most=share)
        messages = [Message("system", ask), Message("user", f"视频：{title}\n\n" + "\n".join(rows[a:b]))]
        raw = ask_json(llm, messages, temperature=0.2, think=False)
        found, why = check(raw, a + 1, b, share)
        if why and raw is not None:
            messages += [Message("assistant", json.dumps(raw, ensure_ascii=False)),
                         Message("user", f"不合格：{why}。改好后只回 JSON。")]
            found, _ = check(ask_json(llm, messages, temperature=0.2, think=False), a + 1, b, share)
        out += [passages[n - 1][0] for n in found]
    return out


def review(llm: LLM, passages: Sequence[tuple[float, str]], picked: list[int],
           around: Sequence[tuple[str, str]] = ()) -> list[int]:
    """挑出来的再单独读一遍：没说完的、读不懂在说什么的去掉。问不成就照原来的。"""
    def row(i: int, k: int) -> str:
        if not around:
            return f"{i}　{passages[k][1]}"
        before, after = around[k]
        return f"{i}　{passages[k][1]}　（前面是：{before or '没有'}｜后面是：{after or '没有'}）"
    rows = "\n".join(row(i, k) for i, k in enumerate(picked, 1))
    try:
        raw = ask_json(llm, [Message("system", REVIEW.read_text(encoding="utf-8").strip()), Message("user", rows)],
                       temperature=0.0, think=False)
    except LLMUnavailable:
        return picked
    marks = raw.get("checks") if isinstance(raw, dict) else None
    bad = {picked[int(m["id"]) - 1] for m in marks or [] if isinstance(m, dict)
           and (m.get("ok") is False or m.get("head") == "缺了" or m.get("tail") == "没完")
           and str(m.get("id")).isdigit() and 1 <= int(m["id"]) <= len(picked)}
    return [k for k in picked if k not in bad]
