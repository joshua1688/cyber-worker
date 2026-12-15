"""读过的内容各在哪，和 scroll_to_item：一下滚到读过的某一条。

read_all 读的时候顺手记位置（flow/agent/scroll_index）：截长图读的按长图里的行，读控件的按控件在屏上的位置加上滚过的距离。
每个程序记最近一次读的那一份（内容一变旧的就不准了，跳过去以后都要核对）。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

from cyber_worker.flow.agent.base import Driver, LiveError, Rect
from cyber_worker.flow.agent.registry import Turn, tool
from cyber_worker.flow.agent.scroll_index import Placed, ScrollIndex, normalize, screen_shift
from cyber_worker.flow.vision.longshot import Long, gray

JUMP_TRIES = 3  # 跳过去最多修正几下（滚的距离和量的不一样、内容挪了）
CLOSE_ENOUGH = 0.1  # 离要停的位置不到看得见高度的这么多就算到了
LABEL_CHARS = 12  # 步骤名里这一条最多带几个字
ALIGN_TRIES = 4  # 到了以后最多再修几下，让这一条停在顶上
ALIGN_TOL = 4.0  # 离要停的位置不到这么多点就算准了
LAND_MARGIN = 12.0  # 这一条的顶停在滚动区顶下面这么多点


def program_of(driver: Driver) -> str:
    try:
        return str(driver.app_name())
    except (LiveError, AttributeError):
        return ""


def window_of(driver: Driver):
    """窗口在屏上的范围；读不到是 None。"""
    try:
        return driver.frame()
    except (LiveError, AttributeError):
        return None


def view_of(driver: Driver, ref: str | None = None) -> float:
    """要滚的那块看得见多高（点）：驱动说得出就按它，说不出按窗口。"""
    height = getattr(driver, "view_height", None)
    try:
        got = float(height(ref)) if height is not None else 0.0
    except LiveError:
        got = 0.0
    frame = window_of(driver)
    return got or (float(frame[3]) if frame else 0.0)


class ScreenPlaces:
    """读控件时一屏屏记位置：同一条（字一样）只记第一次见到的地方。"""

    def __init__(self, top: float) -> None:
        self.offset = 0.0  # 滚过了多少（点）：屏上的 y 加上它就是内容里的位置
        self.top = top  # 画面顶上在屏上的 y
        self._last: dict[str, float] = {}
        self._seen: set[str] = set()
        self.items: list[Placed] = []
        self.moved: float | None = None  # 最近这一下滚了多少（点，两屏都在的控件量出来的）；量不出是 None

    def add(self, got: list[tuple[str, str]], rect, expect: float | None = None) -> None:
        """记这一屏。expect：这一下按距离滚了大概多少（点）；两屏没有共同的控件量不出时按它算，位置才不丢。"""
        now: dict[str, tuple[str, Rect]] = {}
        for ref, text in got:
            try:
                r = rect(ref)
            except (LiveError, KeyError):
                r = None
            if r is not None:
                now[ref] = (text, r)
        self.moved = None
        if self._last and now:  # 先算这一屏比上一屏滚了多少，再记这一屏上新出现的
            moved = screen_shift(self._last, {ref: float(r[1]) for ref, (_t, r) in now.items()})
            if moved is not None:
                self.offset += moved
                self.moved = moved
            elif expect is not None:
                self.offset += expect
        for ref, (text, r) in now.items():
            key = normalize(text)
            if key and key not in self._seen:
                self._seen.add(key)
                self.items.append(Placed(text, float(r[1]) + self.offset, float(r[3]), ref))
        if now:
            self._last = {ref: float(r[1]) for ref, (_t, r) in now.items()}

    def index(self, program: str, height: float, target: str | None) -> ScrollIndex:
        return ScrollIndex(program, list(self.items), view=self.top + self.offset, height=height, target=target)


class PlaceTools:
    """LiveRunner 的一部分（mixin）：记下读过的内容在哪；一下滚到其中一条。"""
    _places: dict[str, ScrollIndex]
    # 用到的 LiveRunner 别的部分（只声明类型）
    _begin: Callable[..., Any]
    _check: Callable[[], None]
    _still: Callable[[Driver], np.ndarray]
    _settled: Callable[[Driver, dict], bool]
    _touch: Callable[[], None]

    def _keep_places(self, index: ScrollIndex) -> None:
        if index.program and index.items:
            self._places[index.program] = index

    def _long_places(self, driver: Driver, long: Long, img: np.ndarray, placed: list[tuple[str, float, float]],
                     per_point: float | None, target: str | None) -> None:
        """截长图读完：每一条在长图里的行就是它在内容里的位置。"""
        head = long.head_rows
        items = [Placed(t, y - head, h) for t, y, h in placed if y + h > head]
        if per_point is None:  # 没量到滚动比例：按截图像素 / 点
            frame = window_of(driver)
            per_point = long.frame_width / frame[2] if frame and frame[2] and long.frame_width else 1.0
        height = long.body or max(1, img.shape[0] - head)
        self._keep_places(ScrollIndex(program_of(driver), items, view=float(long.view_top()), height=float(height),
                                      per_point=per_point, target=target, head=head, long=gray(img[head:]),
                                      span=long.span))

    def _scroll_to_item(self, run, d, driver: Driver) -> str:
        words = str(d.args.get("item") or "").strip()
        index = self._places.get(program_of(driver))
        if index is None:
            return "scroll_to_item：这个程序里还没有滚着读过，不知道位置。先用 read_all 读一遍（读过的才记得在哪）"
        hits = index.find(words)
        if not hits:
            return (f"scroll_to_item：读过的内容里没有「{words}」。item 写这一条里原样出现的几个字"
                    "（名字、开头几个字），不要写意思")
        nth = max(1, int(d.args.get("nth") or 1))
        i = hits[min(nth, len(hits)) - 1]
        more = f"（有 {len(hits)} 条都对得上，去的是第 {min(nth, len(hits))} 条；不对就加 nth）" if len(hits) > 1 else ""
        item = index.items[i]
        step = self._begin(run, f"滚到「{item.text[:LABEL_CHARS]}」", d.think, "scroll")
        seen = dict(driver.elements())
        ref = next((r for r, t in seen.items() if index.target in (r, t)), None) if index.target else None
        if (item.ref is not None and item.ref in seen) or self._reveal_ref(driver, item.ref):
            self._align(driver, item, words, ref)
            self._touch()
            return f"scroll_to_item：滚到了「{item.text[:40]}」{more}，它在当前画面上"
        by = getattr(driver, "scroll_by", None)
        want = normalize(words)
        reached = False
        for attempt in range(JUMP_TRIES + 1):
            self._check()
            if index.long is not None:  # 截长图读的：拿现在的画面去长图里认出实际停在哪
                where = index.locate(gray(self._still(driver)))
                if where is None:
                    break
                index.view = where
            elif attempt and any(want in normalize(t) for t in seen.values()):
                reached = True
                break
            if index.on_screen(i) and abs(index.distance(i)) * index.per_point < index.height * CLOSE_ENOUGH:
                reached = True
                break
            if attempt == JUMP_TRIES:
                break
            pts = index.distance(i)
            if by is not None:
                by("down" if pts > 0 else "up", abs(pts), ref)
            else:
                driver.scroll("down" if pts > 0 else "up", 5, ref)
            self._settled(driver, seen)
            seen = dict(driver.elements())
            if index.long is None:
                index.view += pts * index.per_point
        if reached and index.long is None:
            self._align(driver, item, words, ref)
        self._touch()
        if reached:
            return f"scroll_to_item：滚到了「{item.text[:40]}」{more}，它在当前画面上"
        step.failed = True
        return ("scroll_to_item：没滚准，内容可能变了（刷新了、顶上多了新的）。看当前画面；"
                "要找的不在就再 read_all 读一遍再跳")

    def _align(self, driver: Driver, item: Placed, words: str, area: str | None) -> None:
        """闭环对准：量这一条现在在哪，差多少滚多少，直到它的顶停在滚动区顶下 LAND_MARGIN（误差 ALIGN_TOL 以内）。
        滚不动了（到头了）就停。说不出滚动区在哪、不能按距离滚的程序不修。"""
        by, view = getattr(driver, "scroll_by", None), getattr(driver, "view_rect", None)
        if by is None or view is None:
            return
        want, last = normalize(words), None
        for _ in range(ALIGN_TRIES):
            self._check()
            seen = dict(driver.elements())
            ref = item.ref if item.ref in seen else next((r for r, t in seen.items() if want and want in normalize(t)), None)
            if ref is None:
                return
            try:
                r, box = driver.rect(ref), view(area)
            except (LiveError, KeyError):
                return
            if not r or not box or (last is not None and abs(r[1] - last) < 1):
                return
            delta = r[1] - (box[1] + LAND_MARGIN)
            if abs(delta) <= ALIGN_TOL:
                return
            last = r[1]
            by("down" if delta > 0 else "up", abs(delta), area)
            self._quick_settle(driver, seen)  # type: ignore[attr-defined]

    @staticmethod
    def _reveal_ref(driver: Driver, ref: str | None) -> bool:
        """读控件时记的编号还在：交给程序把它滚进画面（最准）。"""
        if ref is None:
            return False
        reveal = getattr(driver, "reveal", None)
        if reveal is None:
            return False
        try:
            reveal(ref)
            rect, frame = driver.rect(ref), window_of(driver)
        except (LiveError, KeyError):
            return False
        return bool(rect and frame and frame[1] <= rect[1] and rect[1] + min(rect[3], frame[3] / 2) <= frame[1] + frame[3])


@tool("scroll_to_item", window=True)
def _do_scroll_to_item(rt, c: Turn) -> None:
    c.done.append(rt._scroll_to_item(c.run, c.d, c.driver))
    c.acted = True
