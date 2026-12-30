"""把一段字画成二维码 SVG：圆点、圆角定位框，中间留一块放图标（靠纠错补回来）。颜色固定白底深色，保证扫得出。"""
from __future__ import annotations

import segno

INK = "#101113"
EYE = 7          # 定位框边长（格）
LOGO_SHARE = .2  # 中间图标占边长的比例：面积 4%，小于 M 级纠错能补的 15%
DOT = .47        # 圆点半径（格）


def qr_svg(text: str) -> str:
    rows = [list(r) for r in segno.make(text, error="m", micro=False).matrix]
    n = len(rows)
    half = round(n * LOGO_SHARE / 2) + .5
    mid = n / 2

    def skip(x: int, y: int) -> bool:
        eye = ((x < EYE or x >= n - EYE) and y < EYE) or (x < EYE and y >= n - EYE)
        return eye or (abs(x + .5 - mid) < half and abs(y + .5 - mid) < half)

    d = 2 * DOT
    dots = "".join(f"M{x + .5 - DOT:.2f} {y + .5}a{DOT} {DOT} 0 1 0 {d} 0a{DOT} {DOT} 0 1 0 -{d} 0"
                   for y, row in enumerate(rows) for x, on in enumerate(row) if on and not skip(x, y))
    eyes = "".join(
        f'<rect x="{x + .5}" y="{y + .5}" width="6" height="6" rx="1.8" fill="none" stroke="{INK}"/>'
        f'<rect x="{x + 2}" y="{y + 2}" width="3" height="3" rx=".9" fill="{INK}"/>'
        for x, y in ((0, 0), (n - EYE, 0), (0, n - EYE)))
    return f'<svg viewBox="0 0 {n} {n}" role="img" aria-label="二维码"><path fill="{INK}" d="{dots}"/>{eyes}</svg>'
