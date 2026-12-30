"""画辅助程序的图标，一套样子（照「黑屏」原来那张）：深灰圆角底、铝质物件、只用一种点缀色。
改了画法就跑一次：uv run python src/cyber_worker/studio/cover/icons/make_icons.py，写出 <名字>.icns。
项目的 logo 就是 robot()：桌面图标、网页、安卓都从这里导出（画 desktop 时一起写出，见 write_logo）。
只在改图标时用，studio 运行时不画（编辑助程序时把 .icns 放进去）。"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from cyber_worker.studio.cover.icons import logo

HERE = Path(__file__).parent
K = 2                      # 放大两倍画再缩小：边缘平滑
S = 1024 * K
Color = tuple[int, int, int]
ALU: tuple[Color, Color] = ((214, 217, 224), (150, 153, 162))      # 铝：上亮下暗
ALU_DARK: tuple[Color, Color] = ((150, 153, 162), (112, 115, 124))
GLASS: tuple[Color, Color] = ((22, 23, 27), (2, 2, 3))             # 黑玻璃
WHITE: Color = (236, 238, 243)
RED: Color = (240, 68, 64)


def px(*v: float) -> tuple[int, ...]:
    return tuple(round(a * K) for a in v)


def grad(box, top: Color, bot: Color) -> Image.Image:
    """竖直渐变，铺满画布（再用形状裁）。"""
    g = Image.new("RGBA", (S, S))
    d = ImageDraw.Draw(g)
    y0, y1 = box[1], box[3]
    for y in range(int(y0), int(y1) + 1):
        t = (y - y0) / max(1, y1 - y0)
        d.line((box[0], y, box[2], y), fill=(*(int(a + (b - a) * t) for a, b in zip(top, bot, strict=True)), 255))
    return g


def solid(c: Color, alpha: int = 255) -> Image.Image:
    return Image.new("RGBA", (S, S), (*c, alpha))


def shape(draw: Callable[[ImageDraw.ImageDraw], object]) -> Image.Image:
    m = Image.new("L", (S, S), 0)
    draw(ImageDraw.Draw(m))
    return m


def masked(fill: Image.Image, mask: Image.Image) -> Image.Image:
    f = fill.copy()
    f.putalpha(ImageChops.multiply(f.getchannel("A"), mask))
    return f


def paint(img: Image.Image, mask: Image.Image, fill: Image.Image) -> None:
    img.alpha_composite(masked(fill, mask))


def shadow(img: Image.Image, mask: Image.Image, offset: float, blur: float, alpha: int) -> None:
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    a = mask.point(lambda v: v * alpha // 255)
    sh.putalpha(ImageChops.offset(a, 0, int(offset * K)).filter(ImageFilter.GaussianBlur(blur * K)))
    img.alpha_composite(sh)


def glow(img: Image.Image, mask: Image.Image, color: Color, blur: float, alpha: int) -> None:
    g = Image.new("RGBA", (S, S), (*color, 0))
    g.putalpha(mask.filter(ImageFilter.GaussianBlur(blur * K)).point(lambda v: v * alpha // 255))
    img.alpha_composite(g)


def layer() -> Image.Image:
    return Image.new("RGBA", (S, S), (0, 0, 0, 0))


def tile() -> Image.Image:
    """深灰圆角底，上沿一道淡淡的高光。"""
    img = layer()
    pad, r = 100, 185
    box = px(pad, pad, 1024 - pad, 1024 - pad)
    t = shape(lambda d: d.rounded_rectangle(box, r * K, fill=255))
    shadow(img, t, 14, 18, 110)
    paint(img, t, grad(box, (96, 98, 107), (36, 37, 42)))
    rim = ImageChops.subtract(t, ImageChops.offset(t, 0, 3 * K))
    hl = Image.new("RGBA", (S, S), (255, 255, 255, 0))
    hl.putalpha(rim.point(lambda v: v * 50 // 255))
    img.alpha_composite(hl)
    return img


def sheen(img: Image.Image, glass: Image.Image, box, strength: int = 14) -> None:
    """玻璃上一道斜着的反光，几乎看不出来。"""
    x0, y0, x1, y1 = box
    w = x1 - x0
    s = shape(lambda d: d.polygon(px(x0, y0, x0 + w * 0.57, y0, x0 + w * 0.22, y1, x0, y1), fill=255))
    o = Image.new("RGBA", (S, S), (255, 255, 255, 0))
    o.putalpha(ImageChops.multiply(s, glass).point(lambda v: v * strength // 255))
    img.alpha_composite(o)


def plate(img: Image.Image, box, r: float, colors: tuple[Color, Color] = ALU, depth: float = 10) -> Image.Image:
    m = shape(lambda d: d.rounded_rectangle(px(*box), r * K, fill=255))
    shadow(img, m, depth, depth * 1.4, 130)
    paint(img, m, grad(px(*box), *colors))
    return m


def monitor(img: Image.Image, on_glass: Callable[[Image.Image, tuple], None] | None = None) -> None:
    """黑屏那台显示器；on_glass(图层, 玻璃框) 画屏幕里显示的东西。"""
    neck = shape(lambda d: d.polygon(px(468, 640, 556, 640, 584, 776, 440, 776), fill=255))
    paint(img, neck, grad(px(0, 640, 1024, 776), *ALU_DARK))
    fb = px(352, 768, 672, 800)
    foot = shape(lambda d: d.rounded_rectangle(fb, 16 * K, fill=255))
    shadow(img, foot, 6, 8, 120)
    paint(img, foot, grad(fb, (196, 199, 207), (128, 131, 140)))
    plate(img, (172, 220, 852, 708), 38)
    box = (190, 238, 834, 662)
    gm = shape(lambda d: d.rounded_rectangle(px(*box), 22 * K, fill=255))
    paint(img, gm, grad(px(*box), *GLASS))
    if on_glass:
        top = layer()
        on_glass(top, box)
        img.alpha_composite(masked(top, gm))
    sheen(img, gm, box)


def globe(img: Image.Image, cx: float, cy: float, r: float, w: float, color: Color, alpha: int = 255) -> None:
    """线条画的地球：外圈、经线、赤道、两条纬线。"""
    lw = int(w * K)
    def draw(d: ImageDraw.ImageDraw) -> None:
        d.ellipse(px(cx - r, cy - r, cx + r, cy + r), outline=255, width=lw)
        d.ellipse(px(cx - r * 0.45, cy - r, cx + r * 0.45, cy + r), outline=255, width=lw)
        d.line(px(cx, cy - r, cx, cy + r), fill=255, width=lw)
        d.line(px(cx - r, cy, cx + r, cy), fill=255, width=lw)
        d.arc(px(cx - r * 0.95, cy - r * 1.35, cx + r * 0.95, cy - r * 0.2), 35, 145, fill=255, width=lw)
        d.arc(px(cx - r * 0.95, cy + r * 0.2, cx + r * 0.95, cy + r * 1.35), 215, 325, fill=255, width=lw)

    m = shape(draw)
    paint(img, m, solid(color, alpha))


# ---------- 各个程序 ----------

def blackout() -> Image.Image:
    """黑屏：一台黑着的显示器。"""
    img = tile()
    monitor(img)
    return img


def cover() -> Image.Image:
    """全屏：显示器上四个角往外撑。"""
    img = tile()

    def corners(top: Image.Image, box: tuple) -> None:
        x0, y0, x1, y1 = box
        arm, w, inset = 92, 30, 58
        for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            ex = x0 + inset if sx < 0 else x1 - inset
            ey = y0 + inset if sy < 0 else y1 - inset
            pts = [(ex, ey - sy * arm), (ex, ey), (ex - sx * arm, ey)]
            def arm_of(d: ImageDraw.ImageDraw, p: list = pts) -> None:
                d.line([px(*q) for q in p], fill=255, width=int(w * K), joint="curve")
                for q in p:
                    d.ellipse(px(q[0] - w / 2, q[1] - w / 2, q[0] + w / 2, q[1] + w / 2), fill=255)

            m = shape(arm_of)
            glow(top, m, (120, 220, 210), 10, 90)
            paint(top, m, solid(WHITE))
    monitor(img, corners)
    return img


def scene() -> Image.Image:
    """直播画面：显示器中间一个红点，两边往外发信号。"""
    img = tile()

    def on_air(top: Image.Image, box: tuple) -> None:
        cx, cy = 512, 450
        dot = shape(lambda d: d.ellipse(px(cx - 52, cy - 52, cx + 52, cy + 52), fill=255))
        glow(top, dot, RED, 24, 170)
        paint(top, dot, grad(px(cx - 52, cy - 52, cx + 52, cy + 52), (255, 110, 100), (214, 44, 44)))
        for r, a in ((118, 255), (186, 190)):
            for start, end in ((140, 220), (-40, 40)):
                def wave(d: ImageDraw.ImageDraw, r: int = r, s: int = start, e: int = end) -> None:
                    d.arc(px(cx - r, cy - r, cx + r, cy + r), s, e, fill=255, width=int(26 * K))

                arc = shape(wave)
                paint(top, arc, solid(WHITE, a))
    monitor(img, on_air)
    return img


def window(img: Image.Image, box, content: tuple[Color, Color] = GLASS) -> tuple[tuple, Image.Image]:
    """铝框窗口（左上三个圆点），返回内容区的框和形状。"""
    x0, y0, x1, y1 = box
    plate(img, box, 40)
    for i, c in enumerate(((255, 96, 88), (255, 190, 60), (60, 200, 90))):
        def light(d: ImageDraw.ImageDraw, i: int = i) -> None:
            d.ellipse(px(x0 + 34 + i * 44, y0 + 26, x0 + 62 + i * 44, y0 + 54), fill=255)

        dot = shape(light)
        paint(img, dot, solid(c))
    cb = (x0 + 18, y0 + 80, x1 - 18, y1 - 18)
    cm = shape(lambda d: d.rounded_rectangle(px(*cb), 24 * K, fill=255))
    paint(img, cm, grad(px(*cb), *content))
    return cb, cm


def headless() -> Image.Image:
    """后台网页：半隐半现的浏览器窗口，外面一圈虚线（没人看的网页）。"""
    img = tile()
    ghost = layer()
    cb, cm = window(ghost, (190, 230, 834, 780))
    top = layer()
    globe(top, 512, 518, 150, 18, (140, 200, 255))
    ghost.alpha_composite(masked(top, cm))
    sheen(ghost, cm, cb)
    ghost.putalpha(ghost.getchannel("A").point(lambda v: v * 150 // 255))
    img.alpha_composite(ghost)
    x0, y0, x1, y1 = 176, 216, 848, 794
    step, seg, w = 46, 26, int(9 * K)
    dash = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(dash)
    for x in range(x0 + 40, x1 - 40, step):
        for y in (y0, y1):
            d.line(px(x, y, min(x + seg, x1 - 40), y), fill=255, width=w)
    for y in range(y0 + 40, y1 - 40, step):
        for x in (x0, x1):
            d.line(px(x, y, x, min(y + seg, y1 - 40)), fill=255, width=w)
    paint(img, dash, solid((190, 194, 204), 200))
    return img


def audio_tap() -> Image.Image:
    """录音：黑屏上一段绿色声波，角上一个录制红点（录的是程序的声音，不是麦克风）。"""
    img = tile()
    plate(img, (172, 260, 852, 764), 46)
    gb = (194, 282, 830, 742)
    gm = shape(lambda d: d.rounded_rectangle(px(*gb), 28 * K, fill=255))
    paint(img, gm, grad(px(*gb), *GLASS))
    top = layer()
    heights = (0.22, 0.42, 0.7, 0.95, 0.6, 0.82, 0.5, 0.3, 0.62, 0.38, 0.2)
    w, gap = 30, 20
    x = 512 - (len(heights) * w + (len(heights) - 1) * gap) / 2
    bars = Image.new("L", (S, S), 0)
    bd = ImageDraw.Draw(bars)
    for h in heights:
        hh = h * 330
        bd.rounded_rectangle(px(x, 512 - hh / 2, x + w, 512 + hh / 2), 15 * K, fill=255)
        x += w + gap
    glow(top, bars, (90, 220, 170), 16, 120)
    paint(top, bars, grad(px(0, 340, 1024, 690), (130, 240, 200), (40, 180, 140)))
    dot = shape(lambda d: d.ellipse(px(746, 300, 800, 354), fill=255))
    glow(top, dot, RED, 12, 160)
    paint(top, dot, solid(RED))
    img.alpha_composite(masked(top, gm))
    sheen(img, gm, gb)
    return img


def browser() -> Image.Image:
    """浏览器：铝圈里一颗蓝色地球。"""
    img = tile()
    cx, cy, r = 512, 512, 310
    ball = shape(lambda d: d.ellipse(px(cx - r, cy - r, cx + r, cy + r), fill=255))
    shadow(img, ball, 14, 18, 150)
    paint(img, ball, grad(px(cx - r, cy - r, cx + r, cy + r), *ALU))
    ri = r - 34
    sea = shape(lambda d: d.ellipse(px(cx - ri, cy - ri, cx + ri, cy + ri), fill=255))
    paint(img, sea, grad(px(cx - ri, cy - ri, cx + ri, cy + ri), (80, 170, 250), (24, 80, 190)))
    top = layer()
    globe(top, cx, cy, ri - 6, 14, (255, 255, 255), 150)
    img.alpha_composite(masked(top, sea))
    hl = shape(lambda d: d.ellipse(px(cx - ri * 0.8, cy - ri * 0.95, cx + ri * 0.5, cy - ri * 0.15), fill=255))
    hl = ImageChops.multiply(hl, sea).filter(ImageFilter.GaussianBlur(20 * K)).point(lambda v: v * 60 // 255)
    o = Image.new("RGBA", (S, S), (255, 255, 255, 0))
    o.putalpha(hl)
    img.alpha_composite(o)
    return img


def robot(img: Image.Image) -> None:
    """项目的 logo：铝壳机器人的脸，黑玻璃屏幕上两只亮着的绿眼睛。"""
    stem = shape(lambda d: d.rounded_rectangle(px(496, 240, 528, 340), 10 * K, fill=255))
    paint(img, stem, grad(px(496, 240, 528, 340), *ALU_DARK))
    bulb = shape(lambda d: d.ellipse(px(472, 188, 552, 268), fill=255))
    glow(img, bulb, (47, 201, 142), 22, 150)
    paint(img, bulb, grad(px(472, 188, 552, 268), (130, 240, 200), (40, 180, 140)))
    for x0, x1 in ((172, 236), (788, 852)):
        plate(img, (x0, 470, x1, 630), 24, ALU_DARK, 8)
    plate(img, (216, 320, 808, 790), 92)
    gb = (252, 356, 772, 754)
    gm = shape(lambda d: d.rounded_rectangle(px(*gb), 62 * K, fill=255))
    paint(img, gm, grad(px(*gb), *GLASS))
    top = layer()
    eyes = ImageChops.lighter(shape(lambda d: d.rounded_rectangle(px(361, 452, 443, 576), 41 * K, fill=255)),
                              shape(lambda d: d.rounded_rectangle(px(581, 452, 663, 576), 41 * K, fill=255)))
    glow(top, eyes, (90, 220, 170), 20, 170)
    paint(top, eyes, grad(px(0, 452, 1024, 576), (150, 246, 212), (47, 201, 142)))
    mouth = shape(lambda d: d.rounded_rectangle(px(438, 650, 586, 676), 13 * K, fill=255))
    paint(top, mouth, solid((47, 201, 142), 210))
    img.alpha_composite(masked(top, gm))
    sheen(img, gm, gb)


def desktop() -> Image.Image:
    """桌面应用：深灰底上的 logo。"""
    img = tile()
    robot(img)
    return img


ICONS: dict[str, Callable[[], Image.Image]] = {
    "blackout": blackout, "cover": cover, "scene": scene, "headless": headless, "audio_tap": audio_tap,
    "browser": browser, "desktop": desktop,
}


def desktop_small() -> Image.Image:
    """桌面应用图标的小尺寸版：访达列表、菜单里那么小的时候用。"""
    img = tile()
    top = layer()
    logo.draw_small(top, lambda v: v * K)
    img.alpha_composite(top)
    return img


def write_icns(name: str, img: Image.Image, small: Image.Image | None = None) -> Path:
    out = HERE / f"{name}.icns"
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / f"{name}.iconset"
        iconset.mkdir()
        for size in (16, 32, 128, 256, 512):
            for k in (1, 2):
                n = size * k
                src = small if small and n <= SMALL_MAX else img
                src.resize((n, n), Image.Resampling.LANCZOS).save(iconset / f"icon_{size}x{size}{'@2x' if k == 2 else ''}.png")
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out)], check=True)
    return out


STATIC = HERE.parents[1] / "static"
DOCS = HERE.parents[4] / "docs/assets"
ANDROID = HERE.parents[4] / "android/app/src/main/res"
HEAD = (172, 188, 852, 790)  # 机器人在 1024 画布上的范围（不算光晕和影子）
SMALL_MAX = 32               # 图标不超过这么多像素用小尺寸版
LAUNCHER = 648               # 自适应图标 108dp × 6，桌面最多露出中间 72dp
LAUNCHER_HEAD = 330          # 机器人多宽：圆形图标里天线和耳朵都不被裁到


def head(size: int, width: float) -> Image.Image:
    """透明底的机器人：居中放在 size × size 里，宽 width。"""
    img = layer()
    robot(img)
    x0, y0, x1, y1 = HEAD
    side = (x1 - x0) * size / width
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    x, y, w = px(cx - side / 2, cy - side / 2, side)
    return img.crop((x, y, x + w, y + w)).resize((size, size), Image.Resampling.LANCZOS)


def square(size: int) -> Image.Image:
    """铺满的方形图标（圆角由显示它的地方裁）。"""
    edge = 108  # 圆角底往里收一点，不带它的影子和高光
    img = layer()
    paint(img, shape(lambda d: d.rectangle((0, 0, S, S), fill=255)), grad(px(0, 100, 1024, 924), (96, 98, 107), (36, 37, 42)))
    robot(img)
    near, far = px(edge, 1024 - edge)
    return img.crop((near, near, far, far)).resize((size, size), Image.Resampling.LANCZOS).convert("RGB")


def write_logo() -> None:
    """项目说明：矢量图；网页：logo.png（只有机器人）、app-icon.png（带底）、小尺寸版、单色版；
    安卓：桌面图标的前景和单色主题图标、欢迎页的图、状态栏图标。"""
    for file, text in ((DOCS / "logo.svg", logo.full_svg()), (DOCS / "logo-small.svg", logo.small_svg()),
                       (DOCS / "logo-mono.svg", logo.mono_svg()), (STATIC / "logo-small.svg", logo.small_svg()),
                       (ANDROID / "drawable/icon_mono.xml", logo.android_mono(108, 55)),
                       (ANDROID / "drawable/ic_note.xml", logo.android_mono(24, 22))):
        file.write_text(text, encoding="utf-8")
    head(256, 244).save(STATIC / "logo.png", optimize=True)
    square(192).save(STATIC / "app-icon.png", optimize=True)
    head(LAUNCHER, LAUNCHER_HEAD).save(ANDROID / "drawable-nodpi/icon_head.png", optimize=True)
    square(288).save(ANDROID / "drawable-nodpi/logo.png", optimize=True)


def main(names: list[str]) -> None:
    for name in names or list(ICONS):
        img = ICONS[name]().resize((1024, 1024), Image.Resampling.LANCZOS)
        print(write_icns(name, img, desktop_small() if name == "desktop" else None).name)
        if name == "desktop":
            write_logo()


if __name__ == "__main__":
    main(sys.argv[1:])
