"""一屏一页的内容（刷视频、翻图）用户说好翻几个：模型翻出第一个，剩下的由程序接着翻，每一页的字一次交给模型。

视频一直在动，等画面停下来要等满；每页再问一次模型又是几秒。这里只等这一页的字出来，读控件零点几秒一次。
边翻边做的（翻到合适的就点开）不接着翻。
"""
from __future__ import annotations

import time
from contextlib import nullcontext
from dataclasses import replace
from typing import Any

from cyber_worker.automation.agent import paging
from cyber_worker.automation.agent.base import LiveError
from cyber_worker.automation.agent.common import remember_viewed
from cyber_worker.engine.planner.prompt import as_data

COUNTED = "这是翻到的第"  # paging.watch 数出一个新的
SECONDS = 120.0    # 一次最多翻这么久，没翻完的模型再翻一下就接着来
DWELL = 1.2        # 每一页停这么久再读：字比画面晚一点出来
WAIT, GAP = 2.0, 0.3  # 字还没出来，最多再等这么久、隔多久读一次
PAGE_CHARS = 240   # 一页最多记这么多字
COMMON = 3         # 至少翻了这么多页，才能看出哪些字是每页都有的（底部标签、按钮）
OTHER = "画面不再是一页一页的（弹了窗口，或者换了界面），先处理它"
END = "再划没有换出新的一页：到头了，或者被挡住了"
_FINGER = {"down": "up", "up": "down", "left": "right", "right": "left"}  # scroll 说的是看哪边，手指走的正好相反


def left_to_flip(run: Any, d: Any, driver: Any, done: list[str]) -> int:
    """还要接着翻几个；不该由程序翻的是 0。"""
    if d.tool not in ("scroll", "swipe") or not done or COUNTED not in done[-1] or not hasattr(driver, "finger_swipe"):
        return 0
    wanted = paging.wanted_pages(run.text)
    if wanted is None or paging.in_passing(run.text):
        return 0
    return max(0, wanted - run.pages.most)


def _words(driver: Any) -> list[str]:
    """这一屏上的字，从上到下，重复的不要。"""
    return list(dict.fromkeys(label.strip() for label, _ in driver.pulse() or () if label.strip()))


def _read_page(rt: Any, driver: Any, before: list[str]) -> list[str]:
    """等新的一页的字出来再读。"""
    rt._sleep(DWELL)
    end = time.monotonic() + WAIT
    while not (set(now := _words(driver)) - set(before)) and time.monotonic() < end:
        rt._check()
        rt._sleep(GAP)
    return now


def told(pages: list[tuple[int, list[str]]]) -> str:
    """每页一行；每页都有的字（底部标签、按钮）去掉。"""
    common = set.intersection(*(set(w) for _, w in pages)) if len(pages) >= COMMON else set()
    return "\n".join(f"第 {n} 个：{'｜'.join(w for w in words if w not in common)[:PAGE_CHARS] or '没有字'}"
                     for n, words in pages)


def go_on(rt: Any, run: Any, d: Any, driver: Any, done: list[str], viewed: dict[str, None], rec: Any = None) -> None:
    """接着翻到用户要的个数，每一页的字写在这一步的结果后面。"""
    left = left_to_flip(run, d, driver, done)
    if not left:
        return
    a = d.args
    finger = a["direction"] if d.tool == "swipe" else _FINGER[a["direction"]]
    now = _words(driver)
    if not now:
        return
    pages, why = [(run.pages.most, now)], ""
    began, flipped = time.monotonic(), 0
    with getattr(driver, "reading", nullcontext)():
        while flipped < left and time.monotonic() - began < SECONDS:
            rt._check()
            if not rt._inbox.empty():  # 用户说话了：先听
                break
            most = run.pages.most
            count = paging.watch(driver, "swipe", {"direction": finger}, rt._sleep, run.text)
            if count is None:
                why = OTHER
                break
            try:
                driver.finger_swipe(finger, None, None)
                before, now = now, _read_page(rt, driver, now)
            except LiveError as e:
                why = str(e)
                break
            count(run.pages)
            if run.pages.most == most:
                why = OTHER if driver.page_shown(finger) is None else END
                now = before
                break
            flipped += 1
            pages.append((run.pages.most, now))
            remember_viewed(viewed, [("", w) for w in now])
            rt._touch()  # 卡片上的个数跟着走
    if flipped:
        if d.tool == "scroll" and rec is not None and rec.steps and rec.steps[-1].label == run.steps[-1].name:
            rec.steps += [replace(rec.steps[-1]) for _ in range(flipped)]  # 正在存工作流：多翻的每一页也算一步
        done[-1] += (f"（程序替你接着翻了 {flipped} 个，现在停在第 {run.pages.most} 个。每一个上面的字都在下面，不用翻回去看。"
                     "这些只是标题、作者和按钮上的字，画面里演了什么没看过：讲内容只能照这些字讲，不要补细节）\n"
                     + as_data(told(pages)))
    if why:
        done[-1] += f"（{why}）"
    rt._touch()
