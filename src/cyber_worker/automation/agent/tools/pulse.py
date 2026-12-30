"""手机、平板上动完手，看控件稳没稳（settling）：控件零点一秒就能读一次，不等图片加载完、动画停下。"""
from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

GAP = 0.12  # 隔这么久读一次
SAME = 2    # 连着这么多次一样，才算停下来了
MOST = 3.0  # 一直在变（倒计时、弹幕）、一直在加载的，最多等这么久
BLANK = 1.5  # 刚才读得到、换页时读不到了：新的一页多半还没画出来，最多等这么久再当成读不到
FILLED = 100  # 画面上有这么多字，就算内容出来了
_LOADING = re.compile(r"^(?:正在|努力)?(?:加载|载入|刷新|搜索)中?[.…。]*$|^loading[.…]*$", re.I)


def still_loading(items: tuple) -> bool:
    """页面自己写着「加载中」，别的内容还没出来。列表底下常挂着一行「加载中」，上面已经有内容的不算。"""
    said = [label.strip() for label, _ in items]
    return any(map(_LOADING.match, said)) and sum(len(x) for x in said if not _LOADING.match(x)) < FILLED


def steady(driver: Any, sleep: Callable[[float], None], cancelled: Callable[[], bool]) -> bool:
    """等到控件稳下来（或者等满）；电脑窗口、读不到控件的应用返回 False，用别的办法等。"""
    read = getattr(driver, "pulse", None)
    if read is None:
        return False
    patient = time.monotonic() + (BLANK if getattr(driver, "by_controls", False) else 0.0)

    def shown() -> Any:
        while (now := read()) is None and time.monotonic() < patient and not cancelled():
            sleep(GAP)
        return now

    if (last := shown()) is None:
        return False
    end, same = time.monotonic() + MOST, 0
    while same < SAME and time.monotonic() < end and not cancelled():
        sleep(GAP)
        if (now := shown()) is None:
            return False
        same = same + 1 if now == last and not still_loading(now) else 0
        last = now
    return True
