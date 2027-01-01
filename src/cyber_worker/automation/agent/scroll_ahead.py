"""电脑网页上往同一边连着滚第二下：后面几屏由程序接着滚、接着读，路上的控件带着编号一次交给模型。

模型一屏一屏地滚，每屏都要想一次（十几到三十秒），读控件只要零点几秒。编号翻过去也能直接点（见 listed_refs），
所以看到要的就不用再滚回去。手机、平板的在 keep_scrolling。
"""
from __future__ import annotations

import time
from collections.abc import Iterable
from contextlib import suppress
from typing import Any

from cyber_worker.automation.agent import page_turn
from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.agent.continuation import MORE, kind_of, leaves
from cyber_worker.automation.agent.screen_cards import keep
from cyber_worker.automation.observation import SCROLL_EDGE, scroll_words

SCREENS = 6       # 一次最多接着滚几屏
SECONDS = 20.0    # 一次最多多久
CHARS_MAX = 3500  # 路上新看到的字到这么多就停下来让模型看
WHOLE = (40, 60.0, 10000)  # 要从整列里比出来的：一口气滚到底（几屏、几秒、几个字）
SHARE = 0.85      # 一屏滚看得见高度的这么多：两屏留一截重叠，不漏行
SETTLE = 0.35     # 滚完等画面停
LOADS = 20        # 要滚到底的：底下的「加载更多」最多替它点这么多次
LOAD_WAIT = 0.8   # 到了底：再等这么久，看有没有新加载的


def can(driver: Any) -> bool:
    return getattr(driver, "page_frame", lambda: None)() is not None and hasattr(driver, "scroll_by") \
        and hasattr(driver, "listed")


def position(driver: Any, way: str) -> float | None:
    """滚到了哪（0 顶、1 底）；读不出来 None。"""
    with suppress(Exception):
        return driver.scroll_fraction(way, None)
    return None


def at_edge(driver: Any, way: str) -> bool:
    value = position(driver, way)
    return value is not None and (value >= 1 - SCROLL_EDGE if way == "down" else value <= SCROLL_EDGE)


def more_button(driver: Any, shown: Iterable[tuple[str, str]]) -> tuple[str, str] | None:
    """画面上最靠下的「加载更多」（编号，字）：翻页的、点了会离开这一页的不算；没有是 None。"""
    for ref, text in reversed(list(shown)):
        if kind_of(text) != MORE or page_turn.is_next(text):
            continue
        with suppress(Exception):
            if leaves(text, driver.link_url(ref), driver.page_url()):
                continue
        return ref, text
    return None


def place_words(driver: Any, shown: Iterable[tuple[str, str]], value: float) -> str:
    """滚到了哪；滚到底了、底下却还有「加载更多」的，不能说下面没有了。"""
    more = more_button(driver, shown) if value >= 1 - SCROLL_EDGE else None
    return f"这一批滚完了，底下还有「{more[1].strip()}」没点，后面还有内容" if more else scroll_words(value)


def go_on(rt: Any, driver: Any, way: str, done: list[str], viewed: dict[str, None], whole: bool = False,
          run: Any = None) -> int:
    """接着滚，返回滚了几屏。看到的（带编号，按页面顺序）整段记进 viewed：一行行拆开记，同名的会并掉，分不清谁是谁。"""
    most, seconds, chars_max = WHOLE if whole else (SCREENS, SECONDS, CHARS_MAX)
    step = driver.view_height() * SHARE
    known = dict(driver.elements())
    began, screens, chars = time.monotonic(), 0, 0
    now = list(known.items())
    pressed: set[str] = set()
    # 刚滚到的这一屏模型还没看到，马上又要滚走：先记下
    told = getattr(run, "told_refs", None)
    passed = [f"[{r}] {t}" for r, t in known.items() if told and r not in told]
    keep(run, driver, known.items())
    while step > 0 and screens < most and chars < chars_max and time.monotonic() - began < seconds:
        rt._check()
        if not rt._inbox.empty():  # 用户说话了：先听
            break
        if at_edge(driver, way):
            rt._sleep(LOAD_WAIT)
            now = driver.elements()
        loaded = False
        try:
            if not at_edge(driver, way):
                driver.scroll_by(way, step)
                screens += 1
            elif whole and way == "down" and len(pressed) < LOADS and (more := more_button(driver, now)) \
                    and (mark := page_turn.key(more[0], [t for _, t in now], more[1])) not in pressed:
                pressed.add(mark)
                driver.click(more[0])
                rt._sleep(LOAD_WAIT)
                loaded = True
            else:
                break
            rt._sleep(SETTLE)
            now = driver.elements()
        except LiveError:
            break
        fresh = [(r, t) for r, t in now if r not in known]
        if not fresh and loaded:  # 新的一批接在这一屏下面：接着滚就看到了；没加载出来的，下一圈认出是同一个按钮，不再点
            continue
        if not fresh:  # 滚了也没有新东西：别处在动，或者滚不动了
            break
        known.update(fresh)
        keep(run, driver, now)
        lines = [f"[{r}] {t}" for r, t in fresh]
        chars += sum(map(len, lines))
        passed = passed + lines if way == "down" else lines + passed
    if not (screens or pressed) or not passed:
        return 0
    viewed["；".join(passed)] = None
    value = position(driver, way)
    where = f"，滚到了：{place_words(driver, now, value)}" if value is not None else ""
    clicked = f"，点了 {len(pressed)} 次「加载更多」" if pressed else ""
    done[-1] += (f"（程序替你接着滚了 {screens} 屏{clicked}{where}。路上的都在「刚看过的内容」里，带着编号：看够了就往下做，"
                 "要点哪个直接写它的编号，不用滚回去）")
    rt._touch()
    return screens
