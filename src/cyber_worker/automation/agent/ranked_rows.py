"""整段读下来的一列记录（车次、航班、商品）：用时最短、价格最低的几条由程序排好，写在读的结果里，不让模型在几十条里用眼睛比。"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from cyber_worker.automation.agent.clock_seek import asked_span
from cyber_worker.automation.agent.clock_span import DAY, ClockSpan
from cyber_worker.automation.agent.guards.skim import claims_beyond
from cyber_worker.engine import ranking, row_facts, score_rank


def _span(run: Any, clock: ClockSpan | None) -> tuple[int, int] | None:
    """只在这段钟点里排：没给 clock 就按用户说的时段。"""
    if clock is None and (asked := asked_span(run.text)) is not None:
        clock = ClockSpan.of(asked[1], asked[2])
    return (clock.start or 0, clock.end if clock.end is not None else 2 * DAY) if clock is not None else None


def _texts(lines: Iterable[str], prices: Mapping[str, str]) -> list[str]:
    return row_facts.listed(f"{x}｜{prices[x]}" if x in prices else x for x in lines)


EACH = re.compile(r"各(?!种|位|类|地)|分别|每[部个家款条本]")


def scored(run: Any, lines: Iterable[str]) -> str:
    """比评分的：前几名、并列的，写在结果里的一句。"""
    if not (got := score_rank.digest(_entries(run, lines), run.text)):
        return ""
    run.leaders = score_rank.leaders(_entries(run, lines), run.text) if EACH.search(run.text) else {}
    return f"{got}。"


def searches(run: Any, queries: list[str], most: int) -> list[str]:
    """排在前面的几个要各查一样东西：模型搜了其中一个，另外几个同样的一起搜，不一个个想、一个个搜。一件事只带一次。"""
    if not getattr(run, "leaders", None) or len(queries) != 1:
        return queries
    if more := score_rank.spread(queries[0], run.leaders, most - 1):
        run.leaders = {}
    return [*queries, *more]


def _entries(run: Any, lines: Iterable[str]) -> list[str]:
    return [*lines, *(str(x.get("text") or "") for x in getattr(run, "feed", None) or ())]


def add_ties(run: Any, answer: str, viewed: Iterable[str]) -> str:
    """最后一名还有同分的没说：程序在回答后面补一句。"""
    more = score_rank.left_ties(answer, _entries(run, viewed), run.text)
    return f"{answer.rstrip()}\n\n{more}" if more else answer


def told(run: Any, clock: ClockSpan | None = None, lines: Iterable[str] = (), prices: Mapping[str, str] | None = None) -> str:
    """写在结果里的一句；没有可排的、用户比的不是用时和价格（比评分、播放量）的是空的。
    lines：读到的原文，没整理成一条条（run.feed）的时候用它（手机上读控件的）；prices：哪一句是什么价（row_facts.prices_near）。"""
    if run is not None and (best := scored(run, lines := list(lines))):
        return best
    if run is None or (claims_beyond(run.text) and not (ranking.FAST.search(run.text) or ranking.CHEAP.search(run.text))):
        return ""
    texts = _texts([str(x.get("text") or "") for x in run.feed] or lines, prices or {})
    got = ranking.digest(ranking.rows_of(texts, run.text, _span(run, clock)))
    return f"{got}。" if got else ""


def settled(run: Any, lines: Iterable[str], prices: Mapping[str, str]) -> str:
    """读到这里就够了的原因（ranking.settled）；还要接着读是空的。"""
    if run is None or not (ranking.FAST.search(run.text) or ranking.CHEAP.search(run.text)):
        return ""
    texts = _texts(lines, prices)
    return ranking.settled(ranking.rows_of(texts), ranking.rows_of(texts, run.text, _span(run, None)), run.text)
