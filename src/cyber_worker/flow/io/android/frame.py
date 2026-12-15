"""投屏的手机 / 平板在虚拟屏上放多大、放在哪（纯计算，不碰窗口）。

设备主体（外壳，不算侧键）放在菜单栏下面、全屏画面的输入条上面这一段里，上下空隙相等、水平居中；字幕可以叠在设备上。
同一台设备横着竖着一样大：大小按竖放（长边朝上下）撑满这一段来定，横过来只是转个方向。
输入条和空隙按全屏画面的比例算（1080 高的画面里输入条连下边距占 80、空隙 34），虚拟屏多大都一样协调。
"""
from __future__ import annotations

Rect = tuple[float, float, float, float]

MENU_BAR = 30.0  # 点：虚拟屏上菜单栏的高度（不是高分屏，实测 30）
INPUT_SHARE = 80 / 1080  # 全屏画面底部输入条（下边距 28 + 高 52）占画面高度的比例：设备不压它
GAP_SHARE = 34 / 1080  # 设备上下（和左右）至少留的空隙
# 外壳边框占屏幕短边的比例：照主流机型（全面屏手机边框约 1.5–2 毫米、平板约 6 毫米）
BEZEL = {"手机": 0.027, "平板": 0.035}
RIM = 0.006  # 外壳最外面一圈金属边


def bezel(kind: str, short: float) -> float:
    """屏幕四周外壳的宽度（边框 + 金属边），按屏幕短边算。"""
    return (BEZEL.get(kind, BEZEL["手机"]) + RIM) * short


def fit(screen: Rect, natural: tuple[int, int], kind: str, landscape: bool) -> Rect:
    """投屏窗口（就是设备屏幕）该放的位置和大小。natural = 设备竖着拿时的像素（宽, 高）。"""
    sx, sy, sw, sh = screen
    short_px, long_px = min(natural), max(natural)
    ratio = long_px / short_px
    k = BEZEL.get(kind, BEZEL["手机"]) + RIM
    gap = sh * GAP_SHARE
    top, bottom = sy + MENU_BAR, sy + sh - sh * INPUT_SHARE
    room = bottom - top - 2 * gap
    long_side = room / (1 + 2 * k / ratio)  # 竖放时：长边 + 上下两条外壳 = 这一段的高
    long_side = min(long_side, (sw - 2 * gap) / (1 + 2 * k / ratio))  # 横放也要放得下
    short_side = long_side / ratio
    w, h = (long_side, short_side) if landscape else (short_side, long_side)
    return (sx + (sw - w) / 2, top + (bottom - top - h) / 2, w, h)
