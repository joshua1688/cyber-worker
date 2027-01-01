"""等一段字出现时，看页面是不是已经给了别的结果：画面变过、停住了、也没在加载，就不用等满时间。

网页报「系统繁忙」时，要等的字永远不会来；早几秒知道就能早点再试。
"""
from __future__ import annotations

import re

SETTLED = 3.0    # 变过以后这么多秒没再变，算停住了
SHOWN_MAX = 5    # 最多说几段新冒出来的字
# 还在忙的说法：查询中…、正在上传、请稍候、35%
BUSY = re.compile(r"中\s*(?:…|\.{2,}|。{2,}|$)|正在|稍[候等]|加载|排队|loading|please wait|\d\s*%", re.I)


class Settle:
    def __init__(self, texts: list[str], now: float) -> None:
        self.first = self.last = tuple(texts)
        self.since = now

    def gone_elsewhere(self, texts: list[str], now: float, loading: bool | None = False) -> str:
        """停在别的结果上了：返回新冒出来的字；还在等、还在变、一直没变过是空的。"""
        shown = tuple(texts)
        if shown != self.last:
            self.last, self.since = shown, now
            return ""
        if shown == self.first or loading or now - self.since < SETTLED or any(BUSY.search(t) for t in shown if len(t) < 40):
            return ""
        fresh = [t for t in shown if t not in self.first]
        return "、".join(f"「{t}」" for t in fresh[:SHOWN_MAX])


GREY = "灰的，"


def pressable(text: str, seen: dict[str, str]) -> bool:
    """要等的那个按钮（编号，或名字里的字）现在在不在、按不按得了。
    编号对得上就看它：开放以后名字常会变（还没开始 → 立即报名）。"""
    named = [seen[text]] if text in seen else [t for t in seen.values() if text in t]
    return bool(named) and any(GREY not in t for t in named)


def opened(was: str, now: str | None, pay) -> bool:
    """按钮原来是灰的、现在能按了：还是那个按钮，名字变了也算（付钱的不算）。"""
    return now is not None and GREY in was and GREY not in now and not pay(now)
