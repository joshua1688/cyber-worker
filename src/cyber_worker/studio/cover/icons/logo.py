"""logo 的矢量图、小尺寸版和单色版：形状只写一份（1024 画布上的坐标），SVG、安卓矢量图、PNG 都从这里出。
大图标的画法在 make_icons.robot()；这里的 full_svg 是它的矢量版，改长相时两处一起改。
跑 make_icons.py desktop 时一起写出。"""
from __future__ import annotations

from collections.abc import Callable

from PIL import Image, ImageDraw

Rect = tuple[float, float, float, float, float]  # x, y, 宽, 高, 圆角
VIEW = (152, 130, 720, 720)                      # 正方形取景框：机器人居中，四周留一点
LIGHT = "#4fe0aa"

# 小尺寸版：没有渐变、反光和光晕，边框、天线、眼睛、嘴都加粗（32 像素以下用）
SMALL: tuple[tuple[Rect, str], ...] = (
    ((490, 250, 44, 90, 0), "#9699a2"), ((456, 170, 112, 112, 56), "#2fc98e"),
    ((164, 460, 90, 180, 28), "#8b8e98"), ((770, 460, 90, 180, 28), "#8b8e98"),
    ((208, 312, 608, 486, 100), "#bfc3cc"), ((262, 366, 500, 378, 58), "#0b0c0e"),
    ((346, 436, 106, 146, 53), LIGHT), ((572, 436, 106, 146, 53), LIGHT), ((417, 640, 190, 46, 23), LIGHT),
)
# 单色版：外形填实，眼睛和嘴挖空
MONO: tuple[Rect, ...] = ((492, 250, 40, 80, 0), (458, 172, 108, 108, 54), (160, 470, 80, 160, 28), (784, 470, 80, 160, 28))
MONO_BODY: Rect = (216, 312, 592, 486, 100)
MONO_HOLES: tuple[Rect, ...] = ((346, 436, 106, 146, 53), (572, 436, 106, 146, 53), (417, 640, 190, 46, 23))


def path(*rects: Rect) -> str:
    """圆角矩形写成路径：SVG 和安卓矢量图通用。"""
    out = []
    for x, y, w, h, r in rects:
        arc = f"a{r:g},{r:g} 0 0 1 "
        out.append(f"M{x + r:g},{y:g}h{w - 2 * r:g}{arc}{r:g},{r:g}v{h - 2 * r:g}{arc}{-r:g},{r:g}"
                   f"h{2 * r - w:g}{arc}{-r:g},{-r:g}v{2 * r - h:g}{arc}{r:g},{-r:g}z")
    return "".join(out)


def _svg(body: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{" ".join(map(str, VIEW))}" role="img" '
            f'aria-label="赛博打工人">{body}</svg>\n')


def small_svg() -> str:
    return _svg("".join(f'<path fill="{c}" d="{path(r)}"/>' for r, c in SMALL))


def mono_svg() -> str:
    """跟着所在位置的文字颜色走。"""
    return _svg(f'<g fill="currentColor"><path d="{path(*MONO)}"/>'
                f'<path fill-rule="evenodd" d="{path(MONO_BODY, *MONO_HOLES)}"/></g>')


def full_svg() -> str:
    """和桌面图标里一样的机器人，放多大都清楚。"""
    def grad(name: str, top: str, bot: str) -> str:
        return (f'<linearGradient id="{name}" x1="0" x2="0" y1="0" y2="1">'
                f'<stop stop-color="{top}"/><stop offset="1" stop-color="{bot}"/></linearGradient>')

    eyes = path((361, 452, 82, 124, 41), (581, 452, 82, 124, 41))
    ears = path((172, 470, 64, 160, 24), (788, 470, 64, 160, 24))
    return _svg(
        "<defs>" + grad("shell", "#d6d9e0", "#9699a2") + grad("dark", "#9699a2", "#70737c")
        + grad("glass", "#16171b", "#020203") + grad("bulb", "#82f0c8", "#28b48c") + grad("eye", "#96f6d4", "#2fc98e")
        + '<filter id="glow" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="20"/></filter>'
        '<filter id="shadow" x="-20%" y="-20%" width="140%" height="150%">'
        '<feDropShadow dx="0" dy="10" stdDeviation="14" flood-opacity=".5"/></filter></defs>'
        '<rect x="496" y="240" width="32" height="100" rx="10" fill="url(#dark)"/>'
        '<circle cx="512" cy="228" r="40" fill="#2fc98e" opacity=".6" filter="url(#glow)"/>'
        '<circle cx="512" cy="228" r="40" fill="url(#bulb)"/>'
        f'<path d="{ears}" fill="url(#dark)" filter="url(#shadow)"/>'
        f'<path d="{path((216, 320, 592, 470, 92))}" fill="url(#shell)" filter="url(#shadow)"/>'
        f'<path d="{path((252, 356, 520, 398, 62))}" fill="url(#glass)"/>'
        f'<path d="{eyes}" fill="#5adcaa" opacity=".65" filter="url(#glow)"/><path d="{eyes}" fill="url(#eye)"/>'
        f'<path d="{path((438, 650, 148, 26, 13))}" fill="#2fc98e" opacity=".82"/>'
        '<path d="M314 356H548L366 754H314a62,62 0 0 1 -62,-62V418a62,62 0 0 1 62,-62z" fill="#fff" opacity=".055"/>')


def android_mono(size: int, width: float) -> str:
    """安卓矢量图：size dp 见方，机器人居中、宽 width dp（主题图标、状态栏图标，系统自己上色）。"""
    k = width / 704
    move = f'android:translateX="{size / 2 - 512 * k:.3f}" android:translateY="{size / 2 - 485 * k:.3f}"'
    return f"""<!-- 由 studio/cover/icons/make_icons.py 写出，不要手改 -->
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="{size}dp" android:height="{size}dp" android:viewportWidth="{size}" android:viewportHeight="{size}">
    <group android:scaleX="{k:.5f}" android:scaleY="{k:.5f}" {move}>
        <path android:fillColor="#FFFFFF" android:pathData="{path(*MONO)}" />
        <path android:fillColor="#FFFFFF" android:fillType="evenOdd" android:pathData="{path(MONO_BODY, *MONO_HOLES)}" />
    </group>
</vector>
"""


def draw_small(img: Image.Image, at: Callable[[float], float] = lambda v: v) -> None:
    """把小尺寸版画到 1024 画布上（at：坐标换算，画布放大时用）。"""
    d = ImageDraw.Draw(img)
    for (x, y, w, h, r), color in SMALL:
        d.rounded_rectangle((at(x), at(y), at(x + w), at(y + h)), at(r), fill=color)
