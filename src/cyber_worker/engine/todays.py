"""用户问「今天」的数，拿到的却是前几天的：退回一次，让它打开实时页面看一眼（freshness of a point-in-time value）。

汇率、股价、天气、热搜这类天天变的，搜索摘要里多半是几天前的文章。旧到一个多月的由 freshness 管，这里只管「今天」。
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date

from cyber_worker.engine import cite

ASKS = re.compile(r"(?:今天|今日|今晚|现在|此刻|当前|实时)[^，。；、？！?!,;\n]{0,14}"
                  r"(?:汇率|[牌金油股币]价|行情|股票|指数|大盘|黄金|美元|日元|欧元|港币|几度|气温|温度|天气|空气|热搜|热榜|比分)")
# 今天是多少：什么东西不限，由来源是不是会变的（Source.volatile）来认
AMOUNT = re.compile(r"(?<![从离距到])(?:今天|今日|此刻|实时)[^，。；？！?!;\n]{0,14}(?:多少|几[度分块元点个]|涨|跌|怎么样)")
NEAR = 1       # 隔一天以内算今天的（夜里发的、时差）
SHOWN = 3


def flaw(said: str, marked: str, sources: cite.Sources, done: Sequence[str], today: date) -> tuple[str, str] | None:
    """（要模型重做的话，没改成时告诉用户的话）；没问今天的、有今天的来源就是 None。"""
    if not (ASKS.search(said) or (AMOUNT.search(said) and any(s.volatile for s in sources.items))):
        return None
    used = [s for n in dict.fromkeys(cite.marks(marked)) if (s := sources.get(n))]
    days = [s.published for s in used if s.published]
    if not days or (today - max(days)).days <= NEAR:
        return None
    opened = "\n".join(x for x in done if x.startswith("看网页"))
    live = [s for s in used if s.published is None]
    if any(s.opened or s.url in opened for s in live):  # 没标日期的页面打开看过了：多半就是实时的
        return None
    newest = max(days)
    where = "、".join(f"[{s.n}] {s.url}" for s in live[:SHOWN])
    go = f"这几个像是实时更新的页面，用 web_fetch 一起打开：{where}" if where else "再搜一次，找实时更新的页面打开看"
    return (f"用户问的是今天的，可你用的数最新只到 {newest.month} 月 {newest.day} 日。{go}，照今天的写、跟着重算；"
            f"打不开就在第一句写明这是 {newest.month} 月 {newest.day} 日的数，不要写成今天的",
            f"里面的数最新只到 {newest.month} 月 {newest.day} 日，不是今天的，用之前再看一眼")
