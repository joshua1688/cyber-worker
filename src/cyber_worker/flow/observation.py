"""画面观测（observation）里和平台无关的部分：各平台的驱动只读出数，这里统一说成给模型看的话。

滚动状态（scroll state）：一块可滚动区域的竖向位置 0（顶）～ 1（底），读系统滚动条的值（macOS 的
AXVerticalScrollBar.AXValue；Windows UI Automation 的 ScrollPattern.VerticalScrollPercent 同理）。
到没到底由程序看，不让模型从截图猜（macOS 平时把滚动条藏起来，截图里常看不到）。
"""
from __future__ import annotations

SCROLL_EDGE = 0.005  # 滚动条离两头这么近就算到头了


def scroll_words(value: float | None, fits: bool = False) -> str:
    """竖向滚动位置（0 开头、1 结尾）说成一句话；fits：内容一屏放得下（没有滚动条）。"""
    if value is None:
        return "一屏放得下，不用上下滚" if fits else ""
    if value <= SCROLL_EDGE:
        return "在最上面，下面还有"
    if value >= 1 - SCROLL_EDGE:
        return "已经到底，下面没有了"
    return f"在 {round(value * 100)}% 处，上面下面都还有"
