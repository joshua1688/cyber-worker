"""几张图拼成一张、给图加满铺的水印。"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL.Image import Image

BOARD = 2400          # 拼出来的图宽多少像素
GAP = 0.008           # 图和图之间的白边，按总宽算
MARK_SIZE = 1 / 22    # 水印的字多高，按图的对角线算
MARK_ALPHA = 0.26     # 水印多浓：看得清字，也不挡底下的内容
MARK_ANGLE = 30
MARK_SPACE = (1.6, 3.2)  # 两个水印之间隔多远：横着按一句的宽，竖着按字高


FONTS = ("/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/STHeiti Medium.ttc",
         "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf")  # 两种系统自带的中文字体


def _font(size: int):
    from PIL import ImageFont
    for path in FONTS:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def board(pictures: Sequence[Image], columns: int) -> Image:
    """一行 columns 张，每一行缩到一样高、正好排满宽度：不裁、不留大块空白。"""
    from PIL import Image
    gap = round(BOARD * GAP)
    rows = []
    for i in range(0, len(pictures), columns):
        row = [p.convert("RGB") for p in pictures[i:i + columns]]
        room = BOARD - gap * (columns + 1)
        whole = sum(p.width / p.height for p in row) * (columns / len(row))  # 最后一行不满：照满行的大小排
        high = max(1, round(room / whole))
        rows.append([p.resize((max(1, round(p.width * high / p.height)), high), Image.Resampling.LANCZOS) for p in row])
    out = Image.new("RGB", (BOARD, gap + sum(r[0].height + gap for r in rows)), "white")
    y = gap
    for r in rows:
        x = gap
        for p in r:
            out.paste(p, (x, y))
            x += p.width + gap
        y += r[0].height + gap
    return out


def watermark(im: Image, text: str) -> Image:
    """斜着铺满整张图的半透明字（证件复印件写用途的那种）。白字描黑边：深的浅的底都看得见。"""
    from PIL import Image, ImageDraw
    diagonal = round((im.width**2 + im.height**2) ** 0.5)
    font = _font(max(14, round(diagonal * MARK_SIZE)))
    left, top, right, bottom = font.getbbox(text)
    w, h = max(1, round(right - left)), max(1, round(bottom - top))
    layer = Image.new("RGBA", (diagonal, diagonal), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    alpha = round(255 * MARK_ALPHA)
    for n, y in enumerate(range(0, diagonal, max(1, round(h * MARK_SPACE[1])))):
        for x in range(-(n % 2) * w, diagonal, max(1, round(w * MARK_SPACE[0]))):
            draw.text((x, y), text, font=font, fill=(90, 90, 90, alpha),
                      stroke_width=max(1, h // 24), stroke_fill=(255, 255, 255, alpha))
    layer = layer.rotate(MARK_ANGLE, resample=Image.Resampling.BICUBIC)
    x, y = (diagonal - im.width) // 2, (diagonal - im.height) // 2
    return Image.alpha_composite(im.convert("RGBA"), layer.crop((x, y, x + im.width, y + im.height)))
