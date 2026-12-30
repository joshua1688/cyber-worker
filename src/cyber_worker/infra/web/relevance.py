"""搜索结果的相关性核对（query term coverage）：搜索引擎认出是程序在问时，有的不报错也不出验证，
而是照头一个字搜，或者给一页不相干的热门网站。这种结果比没有更糟（模型会照着说），整份不要。

覆盖率 = 要搜的词有几成出现在这条结果的标题、摘要里。中文按相邻两个字切，外文和数字按整个词。
"""
from __future__ import annotations

import re

from cyber_worker.engine.ports.web import SearchResult

DECOY_BELOW = 0.26  # 最对得上的 BEST 条平均不到这么多，算整份不相干（一长串词的真结果最低约 0.3，假的在 0.25 以下）
BEST = 3
ON_TOPIC = 0.36  # 有一条对得上这么多，就是真在搜（实测假结果里最好的一条最多 0.33，真结果至少有一条 0.38）
_YEAR = re.compile(r"(?:19|20)\d\d")
_WORD = re.compile(r"[^\W\d_\u4e00-\u9fff]{2,}|\d+")
_CJK = re.compile(r"[\u4e00-\u9fff]+")
_OPERATOR = re.compile(r"-?\b(?:site|inurl|intitle|filetype):\S+", re.I)


def terms(query: str) -> set[str]:
    """要搜的词：外文词、数字、中文每相邻两个字；site: 这类搜索指令、年份不算（标题里常不写哪年）。"""
    query = _OPERATOR.sub(" ", query).lower()
    out = set(_WORD.findall(query))
    for run in _CJK.findall(query):
        out |= {run[i:i + 2] for i in range(len(run) - 1)}
    return {t for t in out if not _YEAR.fullmatch(t)} or out


def coverage(wanted: set[str], result: SearchResult) -> float:
    text = f"{result.title} {result.snippet} {result.url}".lower()
    return sum(t in text for t in wanted) / len(wanted) if wanted else 1.0


def on_topic(query: str, results: list[SearchResult]) -> list[SearchResult]:
    """和要搜的相干的那些；整份不相干就是空的。多数对得上时原样交回，只有一两条对得上时去掉凑数的。"""
    wanted = terms(query)
    scored = [(coverage(wanted, r), r) for r in results]
    best = sorted((s for s, _ in scored), reverse=True)[:BEST]
    if not best or sum(best) / len(best) >= DECOY_BELOW:
        return results
    return [r for s, r in scored if s >= DECOY_BELOW] if best[0] >= ON_TOPIC else []


def is_decoy(query: str, results: list[SearchResult]) -> bool:
    """整份结果和要搜的不相干。"""
    return bool(results) and not on_topic(query, results)

