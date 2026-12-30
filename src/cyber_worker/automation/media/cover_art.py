"""带大字标题的视频封面（thumbnail）：画面铺满，标题尽量大，不挡脸和主体；黄白两色、黑描边。

排版是搜出来的：画面怎么裁、标题分几行、多大、放哪，一种种试，字最大又不碍事的那种用上。
画面上本来有几个字的，虚化掉再写；字很多或者压在脸上的，改成黑底写标题、下面留一条干净的画面。"""
from __future__ import annotations

import functools
import itertools
import re
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from cyber_worker.engine.cover_title import CoverTitle

FONT = Path(__file__).parent / "fonts" / "CoverBlack.otf"  # 思源黑体 Black（OFL），只留常用字
YELLOW, WHITE, BLACK = "#FFE100", "#FFFFFF", "#0B0B0B"
WIDE, TALL = (1200, 900), (1080, 1440)  # 4:3、3:4
ALL_YELLOW = 4         # 标题一共不超过几个字时全用黄色
MARGIN = 0.04          # 字离边多远（占宽）
STROKE = 0.10          # 描边占字号多少
LEADING = 1.12         # 行高是字号的几倍
SIZE_MAX, SIZE_MIN = 0.34, 0.10  # 字号占画面高的范围
CROPS = 7              # 左右裁的位置试几种
SUBTITLE_TOP = 0.70    # 从这么低往下的字算字幕：裁掉
CROP_KEEP = 0.62       # 裁掉字幕后至少留这么高的画面
CLUTTER = 0.10         # 中间的字占画面这么多：换成黑底；少的虚化掉
BAND_MIN, BAND_MAX = 0.14, 0.40  # 黑底时下面那条画面占多高
SOFT_PAD = 0.03        # 虚化原来的字时往外多盖一点
TEXT_PAD = 0.045       # 黑底留画面时，离原来的字多远（占高）
GRID = 48              # 主体图的格数

Rect = tuple[float, float, float, float]  # 左、上、宽、高，都是占画面的比例


@dataclass(frozen=True)
class Shot:
    """一张能当封面的画面：faces 脸的位置，text 画面上本来有的字，subject 没认出人脸时不能挡的那一处。"""
    image: Image.Image
    faces: tuple[Rect, ...] = ()
    text: tuple[Rect, ...] = ()
    subject: Rect | None = None

    @property
    def keep(self) -> list[Rect]:
        """标题不能碰的地方。"""
        return [_head(f) for f in self.faces] or ([self.subject] if self.subject else [])


@dataclass(frozen=True)
class Row:
    text: str
    size: float
    x: float
    y: float


@dataclass
class _Best:
    score: float = -1e9
    rows: list[Row] = field(default_factory=list)
    box: tuple[int, int, int, int] = (0, 0, 0, 0)


def _bundled(char: str) -> bool:
    """自带字体里有没有这个字：收的是 GB 2312 全部的字。"""
    try:
        return len(char.encode("gb2312")) > 0
    except UnicodeEncodeError:
        return char in "～×＋－·—"


def _font_file(text: str) -> str:
    """自带字体里没有的生僻字：整个标题换系统的粗黑体，不出方框。"""
    if all(map(_bundled, text)):
        return str(FONT)
    from cyber_worker.automation.vision.meme_caption import font_path
    return font_path()


@functools.lru_cache(maxsize=64)
def _font(file: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(file, size)


def _unit(file: str, text: str) -> float:
    """字号为 1 时多宽（带描边）。"""
    return _font(file, 100).getlength(text) / 100 + 2 * STROKE


def _splits(title: CoverTitle) -> list[tuple[str, ...]]:
    """标题能分成哪几种行：原样，或者把一行从亮色的词那里再断开（「450亿合同」→「450亿」「合同」）。"""
    out = [title.lines]
    for i, line in enumerate(title.lines):
        at = line.find(title.key) if title.key else -1
        if at < 0:
            continue
        for cut in (at, at + len(title.key)):
            if 2 <= cut <= len(line) - 2 or (0 < cut < len(line) and re.match(r"\d", line)):
                out.append((*title.lines[:i], line[:cut], line[cut:], *title.lines[i + 1:]))
    return out


def saliency(img: np.ndarray) -> np.ndarray:
    """哪里显眼（spectral residual）：GRID×GRID，加起来是 1。"""
    small = cv2.resize(cv2.cvtColor(img, cv2.COLOR_RGB2GRAY), (GRID, GRID), interpolation=cv2.INTER_AREA).astype(np.float32)
    f = np.fft.fft2(small)
    log = np.log(np.abs(f) + 1e-6).astype(np.float32)
    residual = log - cv2.blur(log, (3, 3))
    s = np.abs(np.fft.ifft2(np.exp(residual + 1j * np.angle(f)))) ** 2
    s = cv2.GaussianBlur(s.astype(np.float32), (0, 0), 2.5)
    return s / max(float(s.sum()), 1e-9)


def _head(face: Rect) -> Rect:
    """脸框往外扩到整个头：头发、下巴也不挡。"""
    x, y, w, h = face
    return x - 0.08 * w, y - 0.22 * h, 1.16 * w, 1.30 * h


def _boxes(shot: Shot, ratio: float) -> list[tuple[int, int, int, int]]:
    """按比例能裁出哪几块（像素）：底下的字幕裁在外面。"""
    w, h = shot.image.size
    tops = [t[1] for t in shot.text if t[1] >= SUBTITLE_TOP]
    bottom = max(CROP_KEEP, min([1.0, *(t - 0.01 for t in tops)])) * h
    ch = min(bottom, w / ratio)
    cw = ch * ratio
    y = (bottom - ch) / 2
    if shot.keep:  # 主体上面留一点空，别顶到边
        _, top, _, tall = shot.keep[0]
        y = min(max(0.0, (top - 0.1 * tall) * h), bottom - ch)
    steps = CROPS if w - cw > 2 else 1
    return [(round((w - cw) * i / max(1, steps - 1)), round(y), round(cw), round(ch)) for i in range(steps)]


def _into(rect: Rect, box: tuple[int, int, int, int], size: tuple[int, int]) -> Rect:
    """原图上的一块，在裁出来的画面里是哪一块（比例）。"""
    x, y, w, h = box
    return ((rect[0] * size[0] - x) / w, (rect[1] * size[1] - y) / h, rect[2] * size[0] / w, rect[3] * size[1] / h)


def _shown(rect: Rect) -> float:
    """这块有多少在画面里。"""
    w = min(1.0, rect[0] + rect[2]) - max(0.0, rect[0])
    h = min(1.0, rect[1] + rect[3]) - max(0.0, rect[1])
    return max(0.0, w) * max(0.0, h) / max(rect[2] * rect[3], 1e-9)


def _common(a: Rect, b: Rect) -> float:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h)


def _free(top: float, bottom: float, heads: list[Rect]) -> tuple[float, float]:
    """这一行的高度上，不碰到头的最宽一段（左、右）。"""
    edges = [MARGIN]
    for x, y, w, h in sorted(heads):
        if y < bottom and y + h > top:
            edges += [x, x + w]
    edges.append(1 - MARGIN)
    gaps = [(max(MARGIN, a), min(1 - MARGIN, b)) for a, b in zip(edges[::2], edges[1::2], strict=True)]
    return max(gaps, key=lambda g: g[1] - g[0])


def arrange(title: CoverTitle, shot: Shot, size: tuple[int, int], file: str) -> tuple[list[Row], tuple[int, int, int, int]]:
    """试各种裁法、断行、字号、位置，取最好的一种。"""
    W, H = size
    best = _Best()
    whole = np.asarray(shot.image.convert("RGB"))
    units = {t: _unit(file, t) for lines in _splits(title) for t in lines}
    boxes = _boxes(shot, W / H)
    if shot.keep:  # 能把头整个放进去的裁法里挑；画面太窄都放不下就挑露得最多的
        full = [_shown(_into(shot.keep[0], b, shot.image.size)) for b in boxes]
        boxes = [b for b, f in zip(boxes, full, strict=True) if f >= min(0.98, max(full) - 0.01)]
    spread = 0.3 if shot.keep else 0.8  # 主体已经避开了，别的显眼的地方少顾忌一点，字能更大
    for box in boxes:
        x, y, w, h = box
        heads = [_into(f, box, shot.image.size) for f in shot.keep]
        heads = [f for f in heads if _shown(f) > 0.05]
        weight = np.pad(np.cumsum(np.cumsum(saliency(whole[y:y + h, x:x + w]), 0), 1), ((1, 0), (1, 0)))

        old = [t for t in (_into(t, box, shot.image.size) for t in _old_text(shot)) if _shown(t) > 0.1]

        def under(left: float, top: float, right: float, bottom: float, weight=weight) -> float:
            a, b, c, d = (min(GRID, max(0, round(v * GRID))) for v in (left, top, right, bottom))
            return float(weight[d, c] - weight[b, c] - weight[d, a] + weight[b, a])

        for lines, tall in itertools.product(_splits(title), np.arange(SIZE_MAX, SIZE_MIN - 1e-6, -0.02)):
            block = tall * LEADING * len(lines)
            for top in np.linspace(0.6 * MARGIN, 1 - 0.6 * MARGIN - 0.5 * block, 10):
                rows, covered, area, a = [], 0.0, 0.0, top
                hidden = 0.0
                for text in lines:
                    left, right = _free(a, a + tall * LEADING, heads)
                    s = min(tall * H, (right - left) * W / units[text])
                    if s < SIZE_MIN * H:
                        break
                    wide = units[text] * s / W
                    at = (left + right - wide) / 2 if right - left > 0.8 else (left if left <= MARGIN + 1e-6 else right - wide)
                    rows.append(Row(text, s, at * W, (a + (LEADING - 1) * s / H / 2) * H))
                    covered += under(at, a, at + wide, a + s / H)
                    area += wide * s / H
                    hidden += sum(_common(t, (at, a, wide, s / H)) for t in old)
                    a += s * LEADING / H
                if len(rows) < len(lines) or a > 1 - 0.6 * MARGIN:
                    continue
                small = min(r.size for r in rows) / H
                mid = abs((top + a) / 2 - 0.5)
                score = 1.2 * area + 3.0 * small - spread * covered + 2.0 * hidden \
                    - 0.12 * mid - 0.04 * (len(lines) - len(title.lines))
                if score > best.score:
                    best = _Best(score, rows, box)
    return best.rows, best.box


def _stack(title: CoverTitle, size: tuple[int, int], file: str, room: float) -> list[Row]:
    """黑底时的排法：每行居中，撑满宽，合起来不超过 room（占高）。"""
    W, H = size
    sizes = [min(SIZE_MAX * H, (1 - 2 * MARGIN) * W / _unit(file, t)) for t in title.lines]
    k = min(1.0, (room - 2 * MARGIN) * H / (sum(sizes) * LEADING))
    sizes = [s * k for s in sizes]
    y = (room * H - sum(sizes) * LEADING) / 2
    rows = []
    for text, s in zip(title.lines, sizes, strict=True):
        rows.append(Row(text, s, (W - _unit(file, text) * s) / 2, y + (LEADING - 1) * s / 2))
        y += s * LEADING
    return rows


def _write(img: Image.Image, rows: list[Row], title: CoverTitle, file: str) -> None:
    """一行行写：先铺一圈黑描边，再写字；亮色的词黄，别的白。"""
    d = ImageDraw.Draw(img)
    single = sum(len(x) for x in title.lines) <= ALL_YELLOW
    lit = {t for t in (r.text for r in rows) if title.key and title.key in t}
    for r in rows:
        f, edge = _font(file, max(8, round(r.size))), max(2, round(r.size * STROKE))
        x, y = r.x + edge, r.y + r.size / 2
        d.text((x + edge * 0.3, y + edge * 0.5), r.text, font=f, fill=BLACK, stroke_width=edge, stroke_fill=BLACK, anchor="lm")
        d.text((x, y), r.text, font=f, fill=BLACK, stroke_width=edge, stroke_fill=BLACK, anchor="lm")
        at = r.text.find(title.key) if r.text in lit else -1
        parts = ([(r.text, YELLOW)] if single or (not lit and r is rows[-1]) else [(r.text, WHITE)] if at < 0 else
                 [(r.text[:at], WHITE), (title.key, YELLOW), (r.text[at + len(title.key):], WHITE)])
        done = ""
        for part, color in parts:
            d.text((x + f.getlength(done), y), part, font=f, fill=color, anchor="lm")
            done += part


def _shade(img: Image.Image, rows: list[Row], file: str) -> Image.Image:
    """字后面的画面压暗一点，边缘柔和。"""
    mask = Image.new("L", img.size, 0)
    d = ImageDraw.Draw(mask)
    for r in rows:
        d.rectangle((r.x, r.y, r.x + _unit(file, r.text) * r.size, r.y + r.size), fill=120)
    mask = mask.filter(ImageFilter.GaussianBlur(img.width / 16))
    return Image.composite(Image.new("RGB", img.size, BLACK), img, mask)


def _corner(text: Rect) -> bool:
    """角上的水印、台标：不算画面里的字。"""
    x, y, w, h = text
    return (y + h < 0.2 or y > 0.85) and (x + w < 0.4 or x > 0.6)


def _old_text(shot: Shot) -> list[Rect]:
    """画面中间本来就有的字（贴的标题、录屏的正文），不算字幕和水印。"""
    return [t for t in shot.text if t[1] < SUBTITLE_TOP and not _corner(t)]


def cluttered(shot: Shot) -> bool:
    """原来的字太多，或者压在脸上：画面铺满也不好看。"""
    old = _old_text(shot)
    return sum(t[2] * t[3] for t in old) >= CLUTTER or any(_common(t, f) > 0 for t in old for f in shot.faces)


def _soften(shot: Shot) -> Image.Image:
    """把原来的几处字虚化掉，免得和标题叠在一起。"""
    img, old = shot.image.convert("RGB"), _old_text(shot)
    if not old:
        return img
    W, H = img.size
    mask = Image.new("L", img.size, 0)
    d = ImageDraw.Draw(mask)
    for x, y, w, h in old:
        d.rectangle(((x - SOFT_PAD) * W, (y - SOFT_PAD) * H, (x + w + SOFT_PAD) * W, (y + h + SOFT_PAD) * H), fill=255)
    return Image.composite(img.filter(ImageFilter.GaussianBlur(H / 14)), img, mask.filter(ImageFilter.GaussianBlur(H / 120)))


def _band(shot: Shot, ratio: float) -> tuple[int, int, int, int] | None:
    """没有字的最高一条画面（通宽），太窄就不要。ratio：一条画面放大到通宽后，1 像素高占封面多高。"""
    W, H = shot.image.size
    marks = sorted((t[1] - TEXT_PAD, t[1] + t[3] + TEXT_PAD) for t in shot.text if not _corner(t))
    edges, at = [], 0.0
    for a, b in marks:
        edges.append((at, a))
        at = max(at, b)
    edges.append((at, 1.0))
    eyes = [f[1] + 0.4 * f[3] for f in shot.faces[:1]]

    def worth(e: tuple[float, float]) -> tuple[bool, float]:  # 留得住眼睛的优先，其次越高越好
        enough = (e[1] - e[0]) * H * ratio >= BAND_MIN
        return enough and any(e[0] < y < e[1] for y in eyes), e[1] - e[0]
    a, b = max(edges, key=worth)
    a, b = a * H, b * H
    tall = min(b - a, BAND_MAX / ratio)
    if tall * ratio < BAND_MIN or (eyes and not a < eyes[0] * H < b):  # 只剩半张脸的不如不放
        return None
    mid = eyes[0] * H if eyes else (a + b) / 2
    top = min(max(a, mid - tall / 2), b - tall)
    return 0, round(top), W, round(tall)


def _panel(shot: Shot, title: CoverTitle, size: tuple[int, int], file: str) -> Image.Image:
    """黑底写标题，下面留一条没有字的画面。"""
    W, H = size
    img, room = Image.new("RGB", size, BLACK), 1.0
    band = _band(shot, W / shot.image.width / H)
    if band:
        x, y, w, h = band
        strip = shot.image.convert("RGB").crop((x, y, x + w, y + h)).resize((W, round(h * W / w)), Image.Resampling.LANCZOS)
        img.paste(strip, (0, H - strip.height))
        room = 1 - strip.height / H
    _write(img, _stack(title, size, file, room), title, file)
    return img


def draw(shot: Shot, title: CoverTitle, size: tuple[int, int]) -> Image.Image:
    """出一张封面。画面铺满写不下（脸占得太满）、或者画面上本来就满是字：黑底写标题。"""
    file = _font_file("".join(title.lines))
    if not title.lines:  # 没有标题可写：只有画面
        boxes = _boxes(shot, size[0] / size[1])
        rows: list[Row] = []
        box = boxes[len(boxes) // 2]
    elif cluttered(shot):
        return _panel(shot, title, size, file)
    else:
        rows, box = arrange(title, shot, size, file)
        if not rows:
            rest = tuple(t for t in shot.text if t not in _old_text(shot))
            return _panel(Shot(_soften(shot), shot.faces, rest, shot.subject), title, size, file)
    x, y, w, h = box
    img = _soften(shot).crop((x, y, x + w, y + h)).resize(size, Image.Resampling.LANCZOS)
    if rows:
        img = _shade(img, rows, file)
        _write(img, rows, title, file)
    return img
