"""网格图（image grid / contact sheet）：把一组图片按顺序拼成 N×N 的网格图，格子之间留边框，
左上角标序号角标，右下角标时间（有时间时）。

格子数取放得下的最小方阵，按平方往上扩（1、4、9、16、25、36）；一张最多 MAX_CELLS 格（6×6：铺满屏幕时每格约
320 像素宽，画面和字幕都看得清），再多就分成几张，各张均分（40 张 → 20 + 20，37 张 → 19 + 18，前面的多一张），
每张按均分后的张数取最小方阵，所有张列数、行数、格子大小都一样；一张都不丢。
格子的宽高比跟图片走（取这组图宽高比的中位数，视频分镜就是视频的比例，不会把画面两边裁掉）；
每格先等比缩放到盖满格子再居中裁剪（不变形）。只依赖 Pillow。
"""
from __future__ import annotations

import math
from itertools import pairwise
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

MAX_CELLS = 36                  # 一张网格图最多几格（6×6）
CELL = 512                      # 格子宽（像素）；高按宽高比
BORDER = 8                      # 格子之间、四周的边框宽度
BORDER_RGB = (211, 211, 211)    # 边框颜色（浅灰）
# 序号角标：和手机通知角标（badge）同一种样式：白色胶囊 + 柔和阴影 + 深色粗体字，贴左上角；
# 最小宽度等于高度（一位数是正圆），位数多了横向拉长成胶囊，高度和圆角不变
# 半透明，和画面协调（页面上的角标 .va-no 用同样的透明度：白底 70%、字 85%、阴影 20%）
LABEL_FILL = (255, 255, 255, 179)
LABEL_TEXT = (20, 20, 22, 217)
LABEL_SHADOW = (0, 0, 0, 51)
# 时间标签：和视频网站缩略图上的时长标签同一种样式：深色半透明小圆角矩形 + 白色粗体字，贴右下角
TIME_FILL = (0, 0, 0, 200)
TIME_TEXT = (255, 255, 255, 255)
FONTS = (("C:/Windows/Fonts/arialbd.ttf", 0), ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 0),
         ("/Library/Fonts/Arial Bold.ttf", 0), ("/System/Library/Fonts/Helvetica.ttc", 1),
         ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 0))   # Windows / macOS 都自带的 Arial 粗体优先


def columns(count: int) -> int:
    """放得下 count 张的最小方阵的边长。"""
    return max(1, math.ceil(math.sqrt(max(1, count))))


def cover(img: Image.Image, width: int, height: int | None = None) -> Image.Image:
    """等比缩放到盖满 width × height（默认正方形），再居中裁剪。"""
    height = height or width
    w, h = img.size
    if (w, h) == (width, height):
        return img
    k = max(width / w, height / h)
    nw, nh = max(width, round(w * k)), max(height, round(h * k))
    img = img.resize((nw, nh), Image.LANCZOS)
    left, top = (nw - width) // 2, (nh - height) // 2
    return img.crop((left, top, left + width, top + height))


def aspect_of(images: list[Image.Image]) -> float:
    """这组图宽高比（高 / 宽）的中位数。"""
    ratios = sorted(img.height / img.width for img in images if img.width)
    return ratios[len(ratios) // 2] if ratios else 1.0


def _font(size: int):
    for path, index in FONTS:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size, index=index)
            except OSError:
                continue
    return ImageFont.load_default(size)  # 都没有：也按这个字号画，不退回 10 像素的点阵字


def clock(seconds: float) -> str:
    """时间标签上的写法：m:ss，一小时以上 h:mm:ss。"""
    total = int(seconds)
    h, rest = divmod(total, 3600)
    m, sec = divmod(rest, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _labels(canvas: Image.Image, numbers: list[int], times: list[float] | None, cols: int, cell: int, cell_h: int,
            border: int) -> Image.Image:
    """每格左上角一个序号角标（白色胶囊 + 柔和阴影 + 深色粗体字），右下角一个时间标签（深色小圆角矩形 + 白色粗体字）。
    字号、边距按格子宽度等比。"""
    size = max(14, round(cell * 0.05))
    font, small = _font(size), _font(max(12, round(size * 0.85)))
    pad_x, pad_y, margin = round(size * 0.45), round(size * 0.32), round(size * 0.45)
    blur, drop = max(2, round(size * 0.22)), max(1, round(size * 0.08))
    t_pad_x, t_pad_y, t_margin, t_radius = round(size * 0.35), round(size * 0.3), round(size * 0.4), max(2, round(size * 0.23))
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    badge = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ds, db = ImageDraw.Draw(shadow), ImageDraw.Draw(badge)
    for i, n in enumerate(numbers):
        r, c = divmod(i, cols)
        x0, y0 = border + c * (cell + border), border + r * (cell_h + border)
        text = str(n)
        left, top, right, bottom = db.textbbox((0, 0), text, font=font)
        tw, th = right - left, bottom - top
        lh = th + 2 * pad_y
        lw = max(lh, tw + 2 * pad_x)                      # 一位数是正圆，多位横向拉长
        lx, ly = x0 + margin, y0 + margin
        ds.rounded_rectangle([lx, ly + drop, lx + lw, ly + lh + drop], radius=lh // 2, fill=LABEL_SHADOW)
        db.rounded_rectangle([lx, ly, lx + lw, ly + lh], radius=lh // 2, fill=LABEL_FILL)
        db.text((lx + (lw - tw) // 2 - left, ly + (lh - th) // 2 - top), text, fill=LABEL_TEXT, font=font)
        if times is not None and i < len(times):
            stamp = clock(times[i])
            left, top, right, bottom = db.textbbox((0, 0), stamp, font=small)
            tw, th = right - left, bottom - top
            w, h = tw + 2 * t_pad_x, th + 2 * t_pad_y
            tx, ty = x0 + cell - t_margin - w, y0 + cell_h - t_margin - h
            db.rounded_rectangle([tx, ty, tx + w, ty + h], radius=t_radius, fill=TIME_FILL)
            db.text((tx + t_pad_x - left, ty + t_pad_y - top), stamp, fill=TIME_TEXT, font=small)
    out = Image.alpha_composite(canvas.convert("RGBA"), shadow.filter(ImageFilter.GaussianBlur(blur)))
    return Image.alpha_composite(out, badge).convert("RGB")


def compose(images: list[Image.Image], numbers: list[int] | None = None, cell: int = CELL, border: int = BORDER,
            color: tuple[int, int, int] = BORDER_RGB, labels: bool = True, aspect: float | None = None,
            times: list[float] | None = None, cols: int | None = None, rows: int | None = None) -> Image.Image:
    """一张网格图：images 按行排进放得下的最小方阵（或给定的 cols 列），空格子留边框色。numbers：角标上的序号（默认 1..n）；
    aspect：格子的高 / 宽（默认按这组图的中位数）；times：每格右下角的时间（秒），None = 不标。"""
    cols = cols or columns(len(images))
    rows = max(rows or 0, math.ceil(len(images) / cols) if images else 1)
    cell_h = max(1, round(cell * (aspect or aspect_of(images))))
    canvas = Image.new("RGB", (cols * cell + (cols + 1) * border, rows * cell_h + (rows + 1) * border), color)
    for i, img in enumerate(images):
        r, c = divmod(i, cols)
        canvas.paste(cover(img.convert("RGB"), cell, cell_h), (border + c * (cell + border), border + r * (cell_h + border)))
    if labels and images:
        canvas = _labels(canvas, numbers or list(range(1, len(images) + 1)), times, cols, cell, cell_h, border)
    return canvas


def pages(images: list[Image.Image], numbers: list[int] | None = None, times: list[float] | None = None,
          max_cells: int = MAX_CELLS, **kw) -> list[Image.Image]:
    """多于 max_cells 张时分成几张网格图：页数按每张最多 max_cells 算，张数在各张之间均分（前面的多一张），
    各张的列数、行数、格子都一样（同一套）。
    numbers / times：每张图的序号、时间。"""
    if not images:
        return []
    kw.setdefault("aspect", aspect_of(images))
    numbers = numbers or list(range(1, len(images) + 1))
    if len(images) <= max_cells:
        return [compose(images, numbers, times=times, **kw)]
    count = math.ceil(len(images) / max_cells)
    per = math.ceil(len(images) / count)
    cols = columns(per)
    rows = math.ceil(per / cols)
    base, extra = divmod(len(images), count)
    cuts = [0]
    for i in range(count):
        cuts.append(cuts[-1] + base + (i < extra))
    return [compose(images[a:b], numbers[a:b], times=times[a:b] if times is not None else None, cols=cols, rows=rows, **kw)
            for a, b in pairwise(cuts)]
