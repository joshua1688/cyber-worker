"""一元方程的数值解（bracketing + bisection）：反推利率、折前价、回本要几个月，不让模型凑数。"""
from __future__ import annotations

import math
from collections.abc import Callable

SMALLEST, LARGEST = 1e-7, 1e9  # 在这个范围里找正数解
STEPS = 1600                   # 按倍数撒这么多个点，看两点之间变没变号
CLOSE = 1e-6                   # 代回去和 0 差这么点（相对最大那项）才算解
MOST = 3


def positive_roots(gap: Callable[[float], float]) -> list[float]:
    """gap(x) = 0 的正数解，从小到大，最多 MOST 个；算不了的点（除以 0、太大）跳过。"""
    def at(x: float) -> float | None:
        try:
            y = gap(x)
        except (ArithmeticError, ValueError):
            return None
        return y if isinstance(y, (int, float)) and math.isfinite(y) else None

    ratio = (LARGEST / SMALLEST) ** (1 / STEPS)
    points = [SMALLEST * ratio ** i for i in range(STEPS + 1)]
    values = [at(x) for x in points]
    out: list[float] = []
    for i in range(STEPS):
        a, b, low, high = points[i], points[i + 1], values[i], values[i + 1]
        if low is None or high is None or (low > 0) == (high > 0):
            continue
        scale = max(abs(low), abs(high))
        for _ in range(100):
            mid = (a + b) / 2
            y = at(mid)
            if y is None:
                break
            a, b = (mid, b) if (y > 0) == (low > 0) else (a, mid)
        root = (a + b) / 2
        y = at(root)
        if y is not None and abs(y) <= max(scale * CLOSE, 1e-9):  # 断开的地方（1/x 过 0）也会变号，不是解
            out.append(root)
    return out[:MOST]
