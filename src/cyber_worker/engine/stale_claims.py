"""会变的事，回答里只有旧来源撑着（stale evidence）：交差前退回一次，先找新的；找不到就写明是哪年哪月的。

事情会不会变由模型搜索时说（web_search 的 fresh），来源是哪天发的由程序认；认不出日期的不退。
"""
from __future__ import annotations

from datetime import date

from cyber_worker.engine import freshness
from cyber_worker.engine.attribution import sentences
from cyber_worker.engine.cite import NOT_FOUND, Sources

SHOWN = 4
SNIP = 24  # 每处引多少字
AGAIN = "已经查到的里有更新的就照新的改；没有就再 web_search 一次新的（fresh 写 true，换个说法，或者直接搜官方的）；还是没有，"
HONEST = "写明是哪年哪月的数、现在可能变了，别写成现在的"


def found(answer: str, sources: Sources, today: date) -> list[tuple[str, date]]:
    """（那句话, 它最新的来源是哪天的）：标的来源全是旧的、又没写是什么时候的。"""
    out = []
    for c, heading in sentences(answer):
        cited = [s for n in c.nums if (s := sources.get(n))]
        if heading or not cited or NOT_FOUND.search(c.text) or not any(s.volatile for s in cited):
            continue
        if all(freshness.passed_off_as_now(c.text, s.published, today, True) for s in cited):
            out.append((c.text, max(s.published for s in cited if s.published)))
    return out


def flaw(answer: str, sources: Sources, today: date, searched_again: bool) -> tuple[str, str] | None:
    """（要模型改的话，没改成时告诉用户的话）；没毛病是 None。searched_again：已经搜过不止一轮。"""
    stale = found(answer, sources, today)
    if not stale:
        return None
    named = "；".join(f"「{t[:SNIP]}」（{d.year} 年 {d.month} 月的）" for t, d in stale[:SHOWN])
    more = f"等 {len(stale)} 处" if len(stale) > SHOWN else ""
    return (f"这几处会变，依据却是旧来源：{named}{more}。{'' if searched_again else AGAIN}{HONEST}",
            f"{named}{more}是旧资料，现在可能变了")
