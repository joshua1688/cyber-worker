"""抽取内容（extract，和 browser-use 的 extract_content 一样）：把当前页面的全部文字交给模型，
按一句要求挑出要的东西。给「要看懂意思才挑得出」的事用（哪些评论在说质量差、低于 100 块的有哪些）；
有规律、要原样拿一批的用 find 的 pattern，程序挑，又快又准。页面太长就分段问，再把各段挑到的合起来。
"""
from __future__ import annotations

import re
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from cyber_worker.engine.llm import ask_json
from cyber_worker.engine.ports.llm import LLM, LLMTooLong, LLMUnavailable, Message

PROMPT = Path(__file__).parent / "prompts" / "extract.md"
CHUNK = 12000  # 一次交给模型多少字（按行切，不切断一行）
MAX_CHUNKS = 40  # 最多问几段：再长就只看前面这些，回答里说没看完（长评论页约 30 段）
PARALLEL = 4  # 几段同时问（模型服务有几个槽就能并行几个；限流由 infra/llm/gate 管）
ANSWER_MAX = 20000  # 合起来的回答最多多少字：截短了模型只看得到前一半，「找到 N 条」和回答对不上
WAIT = 90
QUOTE_MAX, NOTE_MAX = 200, 64  # 每条挑中的：原文关键句、一句概括最多几个字（画面上涂荧光、贴便签用）


def chunks(text: str, size: int | None = None) -> list[str]:
    """按行切成不超过 size 字（默认 CHUNK）的几段（一行比 size 还长就单独一段）。"""
    size = size or CHUNK
    out: list[str] = []
    part: list[str] = []
    length = 0
    for line in text.splitlines():
        if part and length + len(line) + 1 > size:
            out.append("\n".join(part))
            part, length = [], 0
        part.append(line)
        length += len(line) + 1
    if part:
        out.append("\n".join(part))
    return out


_NAME = re.compile(r"[A-Z][A-Za-z0-9.&'-]{2,}(?: [A-Z][A-Za-z0-9.&'-]+)*|(?<=[「《“])[^「」《》“”\n]{2,20}(?=[」》”])")
NAMED_FROM = 2  # 点了这么多个名字，才算只要这几个


def named_first(parts: list[str], query: str) -> tuple[list[int], list[int]]:
    """（先看哪几段, 剩下的）。要求里点了几个名字、页面上都有：先只看提到它们的段，别的多半用不着，
    读得越多，正在干活的那件事读过的内容越容易被模型服务挤掉，下一问要从头重读。"""
    everything = list(range(len(parts)))
    names = {n.lower() for n in _NAME.findall(query)}
    flat = [p.lower() for p in parts]
    where = {n: [i for i in everything if n in flat[i]] for n in names}
    if len(names) < NAMED_FROM or not all(where.values()):
        return everything, []
    first = sorted({i for at in where.values() for i in at})
    return first, [i for i in everything if i not in first]


def picks_of(raw: dict, part: str) -> list[dict]:
    """这一段挑中的每一条：{quote 原文里一字不差的关键句, note 一句概括}。原文里找不到的 quote 不要（模型改写过）；
    说了是谁（who）、这个名字却不在这句话前面的：记错了人（多半是下一条的名字），也不要。"""
    out = []
    flat = " ".join(part.split())
    for x in raw.get("picks") or [] if isinstance(raw.get("picks"), list) else []:
        if not isinstance(x, dict):
            continue
        quote = " ".join(str(x.get("quote") or "").split())[:QUOTE_MAX]
        who = " ".join(str(x.get("who") or "").split())
        if quote and quote in flat and (not who or who in flat[:flat.index(quote)]):
            out.append({"quote": quote, "note": " ".join(str(x.get("note") or "").split())[:NOTE_MAX]})
    return out


def extract(llm: LLM, text: str, query: str,
            on_part: Callable[[int, int, list[dict]], None] | None = None,
            on_read: Callable[[int, int], None] | None = None) -> tuple[str, bool]:
    """按 query 从页面文字里挑：（挑到的内容, 整页都看完了没有）。一段都没挑到就给空。
    on_part：按页面顺序每一块报一次（到这一块为止几行, 一共几行, 这一块挑中的每一条），画面标注用；
    on_read：哪一块先看完就先报（已看完几行, 一共几行），卡片上的「已读」按分析的真实速度走。"""
    parts = chunks(text)
    whole = len(parts) <= MAX_CHUNKS
    parts = parts[:MAX_CHUNKS]
    rules = PROMPT.read_text(encoding="utf-8")
    total = sum(len(x.splitlines()) for x in parts)
    answers: dict[int, str] = {}
    read = 0
    lock = threading.Lock()

    def ask(i: int, part: str):
        where = f"（第 {i + 1} / {len(parts)} 段）" if len(parts) > 1 else ""
        try:
            return ask_json(llm, [Message("system", rules),
                                  Message("user", f"要什么：{query}\n\n页面文字{where}：\n{part}")],
                            temperature=0.1, think=False, max_seconds=WAIT)
        except (LLMTooLong, LLMUnavailable):
            return None

    seen = 0  # 不管顺序已经看完几行

    def look(which: list[int]) -> None:
        nonlocal seen, read
        back: dict[int, object] = {}
        left = list(which)  # 还没按页面顺序报的
        with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
            jobs = {pool.submit(ask, i, parts[i]): i for i in which}
            for done in as_completed(jobs):
                back[jobs[done]] = done.result()
                seen += len(parts[jobs[done]].splitlines())
                if on_read is not None:
                    on_read(seen, total)
                # 几段一起问、回来有先有后；报的时候按页面顺序一段段报（画面跟着往下滚、挑中的当场标出来），
                # 报的时候（on_part 可能停几秒标给人看）别的段照样在问
                while left and left[0] in back:
                    i = left.pop(0)
                    raw = back.pop(i)
                    answer = str(raw.get("answer") or "").strip() if isinstance(raw, dict) else ""
                    found = bool(answer) and isinstance(raw, dict) and raw.get("found") is not False
                    with lock:
                        if found:
                            answers[i] = answer
                        read += len(parts[i].splitlines())
                    if on_part is not None:
                        on_part(read, total, picks_of(raw, parts[i]) if found else [])

    first, rest = named_first(parts, query)
    look(first)
    if rest and not answers:
        look(rest)
    return "\n".join(answers[i] for i in sorted(answers))[:ANSWER_MAX], whole
