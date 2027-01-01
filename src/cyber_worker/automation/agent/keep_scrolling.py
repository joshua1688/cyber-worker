"""手机、平板上往同一边接连划第二下：后面几屏由程序接着划、接着读，一次把路上的字交给模型。

模型一屏一屏地划，每屏都要想一次（十来秒），读控件只要零点几秒。划过头不要紧：路上的字都记着，要点其中一条用 scroll_to_item 回去。
一屏一页的内容（竖版视频）、用户说好翻几下的，不接着划。
"""
from __future__ import annotations

import re
import time
from contextlib import nullcontext, suppress
from dataclasses import replace
from typing import Any

from cyber_worker.automation.act.gestures import STROKE_MAX
from cyber_worker.automation.agent import paging, scroll_ahead
from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.agent.common import remember_viewed
from cyber_worker.automation.agent.guards.skim import claims_beyond
from cyber_worker.automation.agent.tools import pulse
from cyber_worker.automation.agent.tools.places import ScreenPlaces, program_of
from cyber_worker.engine import row_facts

SCREENS = 6          # 一次最多接着划几屏
PAGE_AMOUNT = 5      # scroll 的 amount 这么多算一屏
FAR_MOST = 12        # amount 写得再大，一次也只划这么多屏
SECONDS = 20.0       # 一次最多多久
CHARS_MAX = 2500     # 路上新看到的字到这么多就停下来让模型看
SHARE = STROKE_MAX   # 一下划看得见高度的这么多：一笔就划完，两屏也留得下一截重叠
STILL_WAIT = 1.2     # 划完最多等画面动多久
STALE = 2            # 连着这么多屏没有新字：到头了，或者只剩图
_TIMES = re.compile(r"(?:划|滑|翻|滚)动?(?:一|两|几|[0-9]+|[二三四五六七八九十]+)(?:下|次|屏)")


def asked_screens(d: Any) -> int:
    """模型要划几屏（amount 写的）：设备上一下只划得了一屏，剩下的由程序接着划。"""
    try:
        amount = int(float(d.args.get("amount") or 0))
    except (TypeError, ValueError):
        return 1
    return max(1, min(FAR_MOST, round(amount / PAGE_AMOUNT)))


def whole_needed(run: Any, driver: Any) -> bool:
    """要从一整列里比出来、数出来的，又正停在一列能比的东西上：滚第一下就接着滚到底，不一屏一屏地想。"""
    return claims_beyond(run.text) and row_facts.is_list(t for _, t in driver.elements())


def wanted(run: Any, d: Any, driver: Any, done: list[str], whole: bool = False) -> bool:
    """刚做完的这一步是不是「同一边又划了一屏」、或者一次要划好几屏，而且划动了。"""
    a = d.args
    if d.tool != "scroll" or a.get("direction") not in ("up", "down") or a.get("edge") or a.get("to") is not None:
        return False
    if not (getattr(driver, "touch", lambda: False)() or scroll_ahead.can(driver)) or not hasattr(driver, "scroll_by") \
            or not run.steps:
        return False
    now, prev = run.steps[-1], run.steps[-2] if len(run.steps) > 1 else None
    again = prev is not None and not prev.failed and now.name == prev.name
    if now.failed or not (again or whole or asked_screens(d) > 1) or not done or "失败" in done[-1]:
        return False
    if "到头了" in done[-1] and not (whole and scroll_ahead.more_button(driver, driver.elements())):
        return False
    if "程序数的" in done[-1] or paging.counts_pages(run.text) or _TIMES.search(run.text):
        return False
    return getattr(driver, "page_shown", lambda _w: None)(a["direction"]) is None


def go_on(rt: Any, run: Any, d: Any, driver: Any, done: list[str], viewed: dict[str, None],
          rec: Any = None) -> None:
    """接着划几屏，看到的字记进 viewed，在这一步的结果后面写一句。"""
    whole = d.tool == "scroll" and d.args.get("direction") == "down" and scroll_ahead.can(driver) \
        and whole_needed(run, driver)
    if not wanted(run, d, driver, done, whole):
        return
    way = d.args["direction"]
    if not getattr(driver, "touch", lambda: False)():
        if d.args.get("target") or not (screens := scroll_ahead.go_on(rt, driver, way, done, viewed, whole, run)):
            return
        if rec is not None and rec.steps and rec.steps[-1].label == run.steps[-1].name:
            rec.steps += [replace(rec.steps[-1]) for _ in range(screens)]
        return
    step = driver.view_height() * SHARE
    if step <= 0:
        return
    most = max(SCREENS, asked_screens(d) - 1) if d.args.get("amount") else SCREENS
    began, screens, chars, stale, ended = time.monotonic(), 0, 0, 0, False
    now = driver.elements()
    route = {t.strip() for _, t in now}  # 这一路上见过的：往回划时字以前都看过，照样算在动
    known = route | set(viewed)
    remember_viewed(viewed, now)
    places = ScreenPlaces(0.0)
    places.add(now, driver.rect)
    with getattr(driver, "reading", nullcontext)():
        while screens < most and chars < CHARS_MAX and time.monotonic() - began < SECONDS:
            rt._check()
            if not rt._inbox.empty():  # 用户说话了：先听
                break
            before = [t for _, t in now]
            try:
                driver.scroll_by(way, step)
                if not pulse.steady(driver, rt._sleep, rt._cancel.is_set):
                    getattr(driver, "next_change", lambda _t: None)(STILL_WAIT)
                now = driver.elements()
            except LiveError:
                break
            if [t for _, t in now] == before:
                ended = True
                break
            screens += 1
            places.add(now, driver.rect, step if way == "down" else -step)
            remember_viewed(viewed, now)
            here = {t.strip() for _, t in now}
            fresh, new_here = here - known, here - route
            known |= fresh
            route |= here
            chars += sum(map(len, fresh))
            stale = 0 if new_here else stale + 1
            if stale >= STALE:
                break
    if not screens:
        return
    if rec is not None and rec.steps and rec.steps[-1].label == run.steps[-1].name:  # 正在存工作流：多划的每一屏也算一步
        rec.steps += [replace(rec.steps[-1]) for _ in range(screens)]
    with suppress(LiveError):
        rt._keep_places(places.index(program_of(driver), driver.view_height(), None))
    tail = "，到头了：再往这边划也不会有新内容" if ended else ""
    if way == "up" and not ended:
        tail = "，还没到顶（要回最顶上：scroll 写 edge: true，一下就到）"
    done[-1] += (f"（程序替你接着划了 {screens} 屏{tail}。路上的字都在「刚看过的内容」里，够用就直接往下做，不用划回去看；"
                 "要点路上的哪一条，用 scroll_to_item）")
    rt._touch()
