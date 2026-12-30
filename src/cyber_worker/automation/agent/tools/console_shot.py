"""命令行的长图：每一行在哪系统直接说得出，按位置一屏屏截、拼起来，不靠认字，也不用找接缝。"""

from __future__ import annotations

import time

import numpy as np

from cyber_worker.automation.agent.base import LiveError

OVERLAP = 45.0       # 相邻两屏重叠多少点：用来核对画面真的跟上了
ROW = 20.0           # 一行多高（宽松算）：滚动对齐到整行，最底下半行不要
MARGIN = 2.0         # 上下各多留多少点
PAINT_WAIT = 1.5     # 滚完最多等画面多久
PAINT_POLL = 0.04
FIRST_PAINT = 0.25   # 第一屏没有上一屏可对：先等这么久再看停没停
ALIKE = 0.985        # 重叠处有这么多像素一样，就是接上了
HEIGHT_MAX = 30000.0  # 最长截多少点（两千行左右）


SHOT_SHORT = "。这张长图没截全："  # 记录里的记号，交差前按它核对（guards/finish）


def capture(rt, driver, start: str, end: str) -> tuple[np.ndarray, str]:
    """返回 (图, 要告诉模型的话)。"""
    top, bottom, rows = driver.console_span(start, end)
    top, short = max(0.0, top - MARGIN), ""
    if bottom - top > HEIGHT_MAX:
        bottom, short = top + HEIGHT_MAX, "太长，后面的没截进来"
    was = driver.console_scroll_at()
    try:
        img, ok = _stack(rt, driver, top, bottom + (0 if short else MARGIN))
    finally:
        driver.console_scroll(was)
    if not ok:
        short = short or "有一处画面没跟上，那里可能重了或缺了"
    if short:
        return img, f"{SHOT_SHORT}{short}。照实告诉用户"
    note = f"从「{start}」" if start else "从最近那条命令"
    note += f"到{f'「{end}」' if end else '最后一行'}，"
    return img, f"（{note}一共 {rows} 行，都在图里）"


def _stack(rt, driver, top: float, bottom: float) -> tuple[np.ndarray, bool]:
    parts: list[np.ndarray] = []
    at, whole, before = top, True, driver.capture()
    geo = driver.geometry()  # 量一次要截一张图，截的时候窗口不动
    tail: np.ndarray | None = None  # 上一屏最下面那条重叠的
    while at < bottom - 0.5:
        rt._check()
        want = at - (OVERLAP + ROW * 2 if parts else 0.0)
        offset, view = driver.console_scroll(want)
        x, y, w, h = view
        end = bottom if bottom <= offset + h else offset + h - ROW
        if end <= at + 0.5:  # 滚不动了
            whole = False
            break
        frame, k, joined = before, 1.0, False
        if tail is None:
            rt._sleep(FIRST_PAINT)
        limit = time.monotonic() + PAINT_WAIT
        while not joined and time.monotonic() < limit:
            rt._sleep(PAINT_POLL)
            frame = driver.capture()
            k = frame.shape[1] / geo.width
            left, up = round((x - geo.x) * k), round((y - geo.y) * k)
            pane = frame[up:up + round(h * k), left:left + round(w * k)]
            if tail is None:  # 第一屏：等画面连着两次一样
                joined = frame.shape == before.shape and np.array_equal(frame, before)
                before = frame
            else:
                here = round((at - offset) * k)
                joined = _same(tail, pane[max(0, here - len(tail)):here])
        whole = whole and (joined or tail is None)
        parts.append(pane[round((at - offset) * k):round((end - offset) * k)].copy())
        strip = pane[:round((end - offset) * k)]
        tail, at = strip[-round(OVERLAP * k):].copy(), end
    if not parts:
        raise LiveError("什么也没截到")
    return np.vstack(parts), whole


def _same(a: np.ndarray, b: np.ndarray) -> bool:
    return a.shape == b.shape and float((np.abs(a.astype(np.int16) - b).max(axis=-1) <= 24).mean()) >= ALIKE
