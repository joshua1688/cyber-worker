"""叠字幕图（subtitle stack）：第一句台词用整张画面，后面每句只截字幕那一条，依次叠在下面。
第一张在字幕条的下沿剪齐，条高按字高算、字在条里上下居中：每两句之间空得一样多。

子进程入口：python -m cyber_worker.automation.media.subtitle_stack 视频 输出.jpg 开始,结束,台词 …
一行一个 `@cw {json}`：progress、error、done（{path, lines, burned, w, h}）。

画面里自带字幕（烧进画面的）就截画面上的：文字稿是语音认出来的，常有错字。
认字幕：亮的字（白 / 黄）紧挨着深色描边或阴影，一行行数这种像素，连成一条的就是字幕条；
每句在它说话的那段里看几帧，挑字最清楚的一帧（淡入淡出时字是半透明的）。
一直挂在画面上的描边字（大标题、水印）不是字幕：从整个视频里隔开取几帧，几乎每帧都亮着的像素先去掉。
画面里没有字幕：用台词自己写在画面下方，再照样截条。
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

import cv2
import numpy as np

EVENT = "@cw "
PICKS = (0.2, 0.35, 0.5, 0.65, 0.8)  # 每句在它那段里看哪几个时刻
CENTER = 0.8          # 字幕在中间：只数中间这么宽
BOTTOM_ZONE = 0.55    # 字幕条在画面下面这部分里找（上面的字幕看 TOP_ZONE）
TOP_ZONE = 0.22
ROW_MIN = 0.004       # 一行里描边字的像素占中间宽度的比例，够了才算有字
GAP = 0.022           # 两行字之间隔得比这近（画面高的比例）算同一条（两行字幕）
BAND_MIN, BAND_MAX = 0.015, 0.2
ROOM = 0.59           # 上下两句的字之间空字高的这么多（每条上下各留一半）
MIDDLE = 0.4          # 上半边的字有这么多在正中三分之一里
SPECK = 0.1           # 比字高的这么多还矮的是零星几点
INK = 0.06            # 一行像素里的字有最多那行的这么多才算（字头上零星几点不算）
ENOUGH = 0.0004       # 字幕条里描边字的像素至少占整张图这么多，才算画面自带字幕
PROBES = 12           # 整个视频里隔开取这么多帧，看哪些字一直都在
ALWAYS = 0.7          # 这么多帧里都亮着的是标题、水印（字幕在换，同一个像素亮不了这么久）
PROBE_FROM = 10.0     # 比这短的视频可能从头到尾就一句字幕，分不出来，不去
FIXED_PAD = 5         # 标题的笔画边缘会抖：往外多去掉几个像素
MARK_SEEN = 3         # 同一块字形在这么多帧里、换着地方出现，是飘动的水印（字幕每句都不同，也不换地方）
MARK_ALIKE = 0.85     # 两处的字形有这么像算同一块
MARK_TALL = (0.012, 0.12)  # 水印一行字的高（画面高的比例）
MARK_WIDE = 4.0       # 水印是一整行字：宽至少是高的这么多倍（更短的是几个笔画碎块，哪都像）
CLEAR = 0.15          # 换的那条字幕至少有最清楚的这么多（短的也算，零星几点不算）
SAME_LINE = 0.75      # 字少的那条有这么多落在另一条上：是同一条字幕（正在淡出的只剩一部分）
DRAWN_AT = 0.95       # 自己写字幕时写在画面这么高的地方（字大、放不下时往上挪到放得下）
DRAWN_SIZE = 0.055    # 字有画面宽的这么多：缩成网格里的一格也看得清
FONTS = ("/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/STHeiti Medium.ttc",
         "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf",
         "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")


@dataclass(frozen=True)
class Line:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Band:
    top: int
    bottom: int
    score: float  # 描边字的像素占整张图的比例


@dataclass(frozen=True)
class Overlays:
    """整个视频里一直都在、不是字幕的字。still：不动的（标题、台标），是的像素为真；marks：飘动的水印，每块是半尺寸的字形。"""
    still: np.ndarray | None = None
    marks: tuple[np.ndarray, ...] = ()

    def cover(self, text: np.ndarray) -> np.ndarray:
        """这一帧的描边字里，哪些像素是它们。"""
        out = np.zeros(text.shape, bool)
        if self.still is not None and self.still.shape == text.shape:
            out |= self.still
        if self.marks:
            ink = _half(text)
            for m in self.marks:
                score, x, y = _spot(ink, m)
                if score >= MARK_ALIKE:
                    h, w = m.shape
                    top, left = max(0, 2 * y - FIXED_PAD), max(0, 2 * x - FIXED_PAD)
                    out[top:2 * (y + h) + FIXED_PAD, left:2 * (x + w) + FIXED_PAD] = True
        return out


def stroked_text(rgb: np.ndarray) -> np.ndarray:
    """描边字的像素：亮（白字、黄字）而且旁边几个像素内有深色（描边、阴影）。天空、白衣服这种大片亮的不算。"""
    r, g, b = (rgb[..., i].astype(np.int16) for i in range(3))
    low = np.minimum(np.minimum(r, g), b)
    white = low > 200
    yellow = (r > 200) & (g > 170) & (b < 130)
    dark = np.maximum(np.maximum(r, g), b) < 90
    near_dark = cv2.dilate(dark.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
    return (white | yellow) & near_dark


def _half(text: np.ndarray) -> np.ndarray:
    """描边字的像素缩一半、抹匀一点，拿来比字形（细笔画差半个像素也对得上）。"""
    h, w = text.shape
    small = cv2.resize(text.astype(np.float32), (w // 2, h // 2), interpolation=cv2.INTER_AREA)
    return cv2.GaussianBlur(small, (3, 3), 0)


def _spot(ink: np.ndarray, mark: np.ndarray) -> tuple[float, int, int]:
    """mark 的字形在这张图里最像的地方：（像不像, x, y）。"""
    if mark.shape[0] > ink.shape[0] or mark.shape[1] > ink.shape[1]:
        return 0.0, 0, 0
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(ink, mark, cv2.TM_CCOEFF_NORMED))
    return float(score), x, y


def drifting_marks(texts: list[np.ndarray]) -> tuple[np.ndarray, ...]:
    """texts：隔开的几帧各自的描边字（不动的已去掉）。同一行字形换着地方反复出现的，是飘动的水印。"""
    inks = [_half(t) for t in texts]
    found: list[np.ndarray] = []
    for ink in inks:
        h, w = ink.shape
        lit = (ink > 0.2).astype(np.uint8)
        joined = cv2.dilate(lit, np.ones((3, max(3, round(h * 0.03) | 1)), np.uint8))
        _, _, boxes, _ = cv2.connectedComponentsWithStats(joined)
        for x, y, bw, bh, _ in boxes[1:]:
            if not (h * MARK_TALL[0] <= bh <= h * MARK_TALL[1] and MARK_WIDE * bh <= bw < w * 0.6):
                continue
            mark = ink[y:y + bh, x:x + bw]
            if any(_spot(np.pad(m, 4), mark)[0] >= MARK_ALIKE or _spot(np.pad(mark, 4), m)[0] >= MARK_ALIKE for m in found):
                continue
            spots = [(sx, sy) for s, sx, sy in (_spot(i, mark) for i in inks) if s >= MARK_ALIKE]
            places: list[tuple[int, int]] = []
            for s in spots:
                if all(max(abs(s[0] - q[0]), abs(s[1] - q[1])) > bh for q in places):
                    places.append(s)
            if len(spots) >= MARK_SEEN and len(places) >= 2:
                found.append(mark)
    return tuple(found)


def lasting_text(frames: list[np.ndarray]) -> Overlays | None:
    """隔开的几帧里几乎一直都在的描边字（标题、不动的和飘动的水印）；一处都没有是 None。"""
    frames = [f for f in frames if f.shape == frames[0].shape]
    if len(frames) < PROBES // 2:
        return None
    texts = [stroked_text(f) for f in frames]
    always = np.mean(texts, axis=0) >= ALWAYS
    still = None
    if always.any():
        still = cv2.dilate(always.astype(np.uint8), np.ones((FIXED_PAD, FIXED_PAD), np.uint8)) > 0
        texts = [t & ~still for t in texts]
    marks = drifting_marks(texts)
    return Overlays(still, marks) if still is not None or marks else None


def subtitle_text(rgb: np.ndarray, fixed: Overlays | None) -> np.ndarray:
    """描边字的像素，去掉一直都在的。"""
    text = stroked_text(rgb)
    return text if fixed is None else text & ~fixed.cover(text)


def find_band(rgb: np.ndarray, fixed: Overlays | None = None) -> Band | None:
    """这一帧里的字幕条：先找下面，没有再找上面。fixed：一直都在的字，不算。"""
    found = zone_bands(rgb, fixed)
    return max(found[0], key=lambda b: b.score) if found else None


def in_the_middle(text: np.ndarray, top: int, bottom: int) -> bool:
    """画面上半边的字要集中在中间才算字幕：台标、水印也常在上面，但都靠边。下半边的不管。"""
    h, w = text.shape
    if bottom > h // 2:
        return True
    ink = text[top:bottom + 1].sum(axis=0)
    return bool(ink[w // 3:w - w // 3].sum() >= MIDDLE * ink.sum())


def zone_bands(rgb: np.ndarray, fixed: Overlays | None = None) -> list[list[Band]]:
    """这一帧里像字幕条的，按画面上哪一块分开（下面、上面、整幅），没有的那块不列。"""
    h, w = rgb.shape[:2]
    x0, x1 = int(w * (1 - CENTER) / 2), int(w * (1 + CENTER) / 2)
    text = subtitle_text(rgb, fixed)
    rows = text[:, x0:x1].sum(axis=1)
    lit = rows >= max(3, (x1 - x0) * ROW_MIN)
    zones = []
    for lo, hi in ((int(h * (1 - BOTTOM_ZONE)), h), (0, int(h * TOP_ZONE)), (0, h)):
        runs: list[list[int]] = []
        for y in range(lo, hi):
            if not lit[y]:
                continue
            if runs and y - runs[-1][1] <= h * GAP:
                runs[-1][1] = y
            else:
                runs.append([y, y])
        good = [(a, b) for a, b in runs if h * BAND_MIN <= b - a + 1 <= h * BAND_MAX and in_the_middle(text, a, b)]
        if good:
            zones.append([Band(a, b, float(rows[a:b + 1].sum()) / (h * w)) for a, b in good])
    return zones


def shared_band(frames: list[list[np.ndarray]], fixed: Overlays | None = None) -> tuple[int, int] | None:
    """几句的字幕都在差不多的高度：每句挑它最像字幕的那条，和最多句重叠的就是字幕的位置（偶尔冒出来的水印、花纹对不上）。"""
    best = [b for fs in frames if (b := best_frame(fs, fixed)[1]) is not None]
    if not best:
        return None

    def near(one: Band) -> list[Band]:
        return [b for b in best if b.top <= one.bottom and one.top <= b.bottom]
    group = near(max(best, key=lambda b: (len(near(b)), b.score)))
    return min(b.top for b in group), max(b.bottom for b in group)


def frames_at(frames: list[np.ndarray], place: tuple[int, int] | None, fixed: Overlays | None = None
              ) -> list[tuple[np.ndarray, Band | None]]:
    """一句话的几帧里有字幕的，最清楚的在前，只认 place 那个高度上的；都没有就是中间那帧。"""
    hit = [(f, b) for f in frames for zone in zone_bands(f, fixed) for b in zone
           if place is not None and b.top <= place[1] and place[0] <= b.bottom]
    return [*sorted(hit, key=lambda x: -x[1].score)] or [(frames[len(frames) // 2], None)]


def choose(looked: list[list[np.ndarray]], place: tuple[int, int] | None, fixed: Overlays | None = None
           ) -> list[tuple[np.ndarray, Band | None]]:
    """每句挑一帧：先挑最清楚的；和邻句挑成了同一条字幕、这一句里还有别的字幕（一句话跨了两条）就换那一条，不漏字。"""
    options = [frames_at(fs, place, fixed) for fs in looked]
    chosen = [o[0] for o in options]
    for i in range(1, len(chosen)):
        if not same_subtitle(chosen[i - 1], chosen[i], fixed):
            continue
        for k in (i - 1, i):
            around = [chosen[n] for n in (k - 1, k, k + 1) if 0 <= n < len(chosen)]
            other = next((o for o in options[k] if o[1] is not None and o[1].score >= CLEAR * options[k][0][1].score  # type: ignore[union-attr]
                          and not any(same_subtitle(o, a, fixed) for a in around)), None)
            if other is not None:
                chosen[k] = other
                break
    return chosen


def best_frame(frames: list[np.ndarray], fixed: Overlays | None = None) -> tuple[np.ndarray, Band | None]:
    """一句话的几帧里挑字最清楚的那帧（描边字最多）；都没有字就取中间那帧。"""
    scored = [(f, find_band(f, fixed)) for f in frames]
    hit = [(f, b) for f, b in scored if b is not None]
    if hit:
        return max(hit, key=lambda x: x[1].score)
    return frames[len(frames) // 2], None


def font(size: int):
    from PIL import ImageFont
    for path in FONTS:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def drawn_size(h: int, w: int) -> int:
    """自己写字幕时的字号。"""
    return max(16, int(w * DRAWN_SIZE))


def drawn_at(h: int, w: int) -> int:
    """自己写的字幕，字的中线在哪。"""
    return min(int(h * DRAWN_AT), h - round(drawn_size(h, w) * (1 + ROOM) / 2))


def draw_subtitle(rgb: np.ndarray, text: str) -> np.ndarray:
    """画面里没有字幕：把台词写在下方正中，白字黑边。"""
    from PIL import Image, ImageDraw
    h, w = rgb.shape[:2]
    img = Image.fromarray(rgb)
    size = drawn_size(h, w)
    f = font(size)
    d = ImageDraw.Draw(img)
    stroke = max(2, size // 12)
    box = d.textbbox((0, 0), text, font=f, stroke_width=stroke)
    full = d.textbbox((0, 0), "国", font=f)  # 按一个方块字居中：「一」这种扁字也写在同一条线上
    y = drawn_at(h, w) - (full[1] + full[3]) // 2
    d.text(((w - box[2] + box[0]) // 2 - box[0], y), text, font=f, fill=(255, 255, 255), stroke_width=stroke,
           stroke_fill=(0, 0, 0))
    return np.asarray(img)


def runs_off(rgb: np.ndarray, band: Band, fixed: Overlays | None = None) -> bool:
    """最下面一行字被画面底边切掉了一截：字幕条往下一直有笔画，连到底边（「了」的下半截只剩一根竖，一行才几个像素）。"""
    h, w = rgb.shape[:2]
    x0, x1 = int(w * (1 - CENTER) / 2), int(w * (1 + CENTER) / 2)
    below = subtitle_text(rgb, fixed)[band.bottom + 1:, x0:x1]
    return below.shape[0] <= h * GAP * 2 and bool(below.any(axis=1).all())


def clipped(rgb: np.ndarray, band: Band, fixed: Overlays | None = None) -> bool:
    """这条字幕的下半截被画面底边切掉了：字一直连到最后一行像素。"""
    h, w = rgb.shape[:2]
    x0, x1 = int(w * (1 - CENTER) / 2), int(w * (1 + CENTER) / 2)
    return band.bottom >= h - 2 or (runs_off(rgb, band, fixed) and bool(subtitle_text(rgb, fixed)[h - 2:, x0:x1].any()))


def ink_rows(rgb: np.ndarray, band: Band, fixed: Overlays | None = None) -> list[tuple[int, int]]:
    """字幕条里一行行的字各从哪到哪（上边, 下边不含）。"""
    h, w = rgb.shape[:2]
    x0, x1 = int(w * (1 - CENTER) / 2), int(w * (1 + CENTER) / 2)
    rows = subtitle_text(rgb, fixed)[band.top:band.bottom + 1, x0:x1].sum(axis=1)
    lit = np.flatnonzero(rows > max(3, rows.max(initial=0) * INK))
    runs: list[list[int]] = []
    for y in lit:
        if runs and y - runs[-1][1] <= max(2, h // 240):
            runs[-1][1] = int(y) + 1
        else:
            runs.append([int(y), int(y) + 1])
    return [(band.top + a, band.top + b) for a, b in runs] or [(band.top, band.bottom + 1)]


def cuts(chosen: list[tuple[np.ndarray, Band | None]], fixed: Overlays | None = None) -> list[tuple[int, int]]:
    """每句截哪一条（上边, 下边不含；下边可能超出画面）：按字的上下沿，上下各留半份 ROOM，一行、两行混着时字之间也空得一样。
    行数一样、位置差不多的几句本来就排在同一条线上，用同一个上下沿（「一」这种扁字也不会截矮）；没认出字幕的照最常见的截。"""
    seen = [None if b is None else ink_rows(f, b, fixed) for f, b in chosen]
    tall = float(np.median([max(b - a for a, b in r) for r in seen if r]))
    spans: list[tuple[int, int] | None] = []
    heights = []
    for (f, band), rows in zip(chosen, seen, strict=True):
        if band is None or not rows:
            spans.append(None)
            continue
        solid = [x for x in rows if x[1] - x[0] > SPECK * tall] or rows
        cut_off = band.bottom + 1 >= f.shape[0] - SPECK * tall or runs_off(f, band, fixed)
        # 字头上断开的一点笔画也是字
        top = min([a for a, b in rows if 0 <= solid[0][0] - b <= SPECK * tall + 1], default=solid[0][0])
        heights.append(solid[0][1] - top)
        spans.append((top, f.shape[0] if cut_off else solid[-1][1]))
    known = [x for x in spans if x is not None]

    def alike(x: tuple[int, int]) -> list[tuple[int, int]]:
        return [y for y in known if abs(sum(x) - sum(y)) < tall and abs((x[1] - x[0]) - (y[1] - y[0])) < tall / 2]
    pad, out = float(np.median(heights)) * ROOM / 2, []
    for x in spans:
        group = alike(x) if x is not None else max((alike(y) for y in known), key=len)
        a, b = (float(np.median([y[k] for y in group])) for k in (0, 1))
        out.append((max(0, round(a - pad)), round(b + pad)))
    return out


def filled(rgb: np.ndarray, top: int, bottom: int, fixed: Overlays | None = None) -> np.ndarray:
    """截 top 到 bottom；字贴着画面底边、下面不够留白的，拿字幕上面几行画面补；那几行里有字（标题）就用字幕条最上面一行的颜色。"""
    h = rgb.shape[0]
    short = bottom - h
    if short <= 0:
        return rgb[top:bottom]
    above = max(0, top - short)
    spare = rgb[above:above + short]
    w = rgb.shape[1]
    ink = subtitle_text(rgb, None)[above:above + short].sum(axis=1)
    written = ink.max(initial=0) >= w * ROW_MIN
    if len(spare) < short or written or (fixed is not None and fixed.cover(stroked_text(rgb))[above:above + short].any()):
        spare = np.repeat(rgb[top:top + 1], short, axis=0)
    return np.vstack([rgb[top:h], spare])


def taller(where: list[tuple[int, int]], height: int) -> list[tuple[int, int]]:
    """拼出来要有 height 高：不够的，后面几条往上各多带一点画面，匀着分。"""
    extra = height - where[0][1] - sum(b - a for a, b in where[1:])
    if extra <= 0 or len(where) < 2:
        return where
    each, rest = divmod(extra, len(where) - 1)
    return [where[0], *((max(0, a - each - (k < rest)), b) for k, (a, b) in enumerate(where[1:]))]


def stack(chosen: list[tuple[np.ndarray, Band | None]], lines: list[Line], fixed: Overlays | None = None, height: int = 0
          ) -> tuple[np.ndarray, bool, list[tuple[int, int]]]:
    """拼起来：第一句的画面到字幕条下沿为止，后面的只截字幕条。height：至少拼这么高。
    回（图, 是不是画面自带的字幕, 每句截的上下边）。"""
    h = chosen[0][0].shape[0]
    bands = [b for _, b in chosen if b is not None]
    burned = len(bands) * 2 >= len(chosen) and sum(b.score for b in bands) / len(bands) >= ENOUGH
    if burned:
        frames, where = [f for f, _ in chosen], cuts(chosen, fixed)
    else:
        tall = drawn_size(h, chosen[0][0].shape[1])
        half = round(tall * (1 + ROOM) / 2)
        mid = drawn_at(h, chosen[0][0].shape[1])
        where = [(mid - half, mid + half)] * len(chosen)
        frames = [draw_subtitle(f, ln.text) for (f, _), ln in zip(chosen, lines, strict=True)]
    where = taller(where, height)
    w = min(f.shape[1] for f in frames)
    first = np.vstack([frames[0][:where[0][0]], filled(frames[0], *where[0], fixed)])
    strips = [filled(f, a, b, fixed)[:, :w] for f, (a, b) in zip(frames[1:], where[1:], strict=True)]
    return np.vstack([first[:, :w], *strips]), burned, where


def same_subtitle(a: tuple[np.ndarray, Band | None], b: tuple[np.ndarray, Band | None],
                  fixed: Overlays | None = None) -> bool:
    """两句话说的时候，画面上挂的是不是同一条字幕。"""
    if a[1] is None or b[1] is None or a[0].shape != b[0].shape:
        return False
    top, bottom = min(a[1].top, b[1].top), max(a[1].bottom, b[1].bottom) + 1
    one, two = (subtitle_text(f, fixed)[top:bottom] for f, _ in (a, b))
    return int((one & two).sum()) >= SAME_LINE * max(1, min(int(one.sum()), int(two.sum())))


def merge_same(chosen: list[tuple[np.ndarray, Band | None]], lines: list[Line], fixed: Overlays | None = None
               ) -> tuple[list[tuple[np.ndarray, Band | None]], list[Line]]:
    """同一条字幕管着连着的几句：只留一次，台词并在一起。"""
    kept, said = [chosen[0]], [lines[0]]
    for c, ln in zip(chosen[1:], lines[1:], strict=True):
        if same_subtitle(kept[-1], c, fixed):
            said[-1] = Line(said[-1].start, ln.end, f"{said[-1].text} {ln.text}")
        else:
            kept.append(c)
            said.append(ln)
    return kept, said


READ_PAD = 6  # 认字时字幕条上下只多留这么几个像素（留多了会把画面里的东西认成字）


def read_strips(chosen: list[tuple[np.ndarray, Band | None]], where: list[tuple[int, int]]) -> list[str]:
    """字幕条上写的字（文字稿是语音认的，常有错字；画面上的才是准的）。认不了字就都是空的。"""
    try:
        from cyber_worker.automation.vision.ocr import Ocr
        ocr = Ocr()
        out = []
        for (f, band), (top, bottom) in zip(chosen, where, strict=True):
            if band is not None:
                top, bottom = max(0, band.top - READ_PAD), band.bottom + READ_PAD + 1
            x0, x1 = int(f.shape[1] * (1 - CENTER) / 2), int(f.shape[1] * (1 + CENTER) / 2)  # 角上的台标不算字幕
            strip = np.ascontiguousarray(f[top:bottom, x0:x1])
            boxes = sorted(ocr.read(cv2.cvtColor(strip, cv2.COLOR_RGB2BGR)), key=lambda b: (round(b.y / 20), b.x))
            out.append(" ".join(b.text for b in boxes if b.score >= 0.6 and len(b.text.strip()) >= 2))
        return out
    except Exception:  # noqa: BLE001 —— 认不了字：回答时用文字稿
        return ["" for _ in chosen]


def grab(video: str, times: list[float]) -> list[np.ndarray]:
    """取这几个时刻的画面（RGB）。PyAV 只在子进程里用。"""
    import av
    out = []
    with av.open(video) as c:
        st = c.streams.video[0]
        for t in times:
            base = float(st.time_base or 1 / 1000)
            c.seek(max(0, int(t / base)), stream=st, backward=True)
            for f in c.decode(st):
                if f.time is not None and f.time >= t - 0.02:
                    out.append(f.to_ndarray(format="rgb24"))
                    break
    return out


def probe_times(seconds: float) -> list[float]:
    """整个视频里均匀隔开的几个时刻；太短的是空的。"""
    return [] if seconds < PROBE_FROM else [seconds * (i + 0.5) / PROBES for i in range(PROBES)]


def length_of(video: str) -> float:
    import av
    with av.open(video) as c:
        return float(c.duration or 0) / 1_000_000


def times_in(line: Line) -> list[float]:
    span = max(0.0, line.end - line.start)
    return [line.start + span * p for p in PICKS] if span >= 0.3 else [line.start + span / 2]


def emit(**ev) -> None:
    print(EVENT + json.dumps(ev, ensure_ascii=False), flush=True)


def make(video: str, out: Path, lines: list[Line]) -> dict:
    fixed = lasting_text(probes) if (probes := grab(video, probe_times(length_of(video)))) else None
    looked = []
    for i, ln in enumerate(lines):
        frames = grab(video, times_in(ln))
        if not frames:
            raise ValueError(f"{ln.start:.1f} 秒那里取不到画面")
        looked.append(frames)
        emit(progress={"pct": round((i + 1) / len(lines) * 90), "stage": "截画面"})
    place = shared_band(looked, fixed)
    chosen = choose(looked, place, fixed)
    chosen, lines = merge_same(chosen, lines, fixed)
    img, burned, where = stack(chosen, lines, fixed)
    out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out), cv2.cvtColor(img, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 95])
    texts = read_strips(chosen, where) if burned else [ln.text for ln in lines]
    return {"path": str(out), "lines": len(lines), "burned": burned, "w": int(img.shape[1]), "h": int(img.shape[0]),
            "texts": [t or ln.text for t, ln in zip(texts, lines, strict=True)]}


def parse(arg: str) -> Line:
    a, b, text = arg.split(",", 2)
    return Line(float(a), float(b), text)


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        emit(error="用法：视频 输出.jpg 开始,结束,台词 …")
        return 2
    try:
        emit(done=make(argv[0], Path(argv[1]), [parse(a) for a in argv[2:]]))
    except Exception as e:  # noqa: BLE001 —— 子进程：出错说一句给父进程
        emit(error=str(e))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))


# ---- 父进程用：挑哪几句（不碰 PyAV） ----
NEAR = 10.0      # 用户给的时间是大概的：前后这么多秒里找他引的台词
MAX_LINES = 8    # 一张图最多叠几句
ALIKE = 0.6      # 一句台词和用户引的某一段这么像就算对上（语音转的字常错一两个）
_CUT = re.compile(r"[，。；;！!？?、,…\s“”\"「」]+")


def _plain(text: str) -> str:
    return _CUT.sub("", text)


def _matches(sentence: str, pieces: list[str]) -> bool:
    s = _plain(sentence)
    if len(s) < 2:
        return False
    return any(p in s or s in p or SequenceMatcher(None, s, p).ratio() >= ALIKE for p in pieces)


def pick_lines(audio: list[dict], start: float | None, end: float | None, said: str = "") -> list[Line]:
    """要叠的几句：用户引了台词，就从对上的第一句到最后一句（中间他没引的也收进去）；
    没引或一句都没对上，就是和 start–end 有重叠的那几句。时间是大概的，只用来缩小范围。"""
    rows = sorted((a for a in audio if str(a.get("text") or "").strip()), key=lambda a: float(a["start"]))
    if start is not None:
        hi = end if end is not None else start
        near = [a for a in rows if float(a["end"]) > start - NEAR and float(a["start"]) < hi + NEAR]
    else:
        near = rows
    pieces = [p for p in (_plain(x) for x in _CUT.split(said or "")) if len(p) >= 2]
    hit = [i for i, a in enumerate(near) if pieces and _matches(str(a["text"]), pieces)]
    if hit:
        chosen = near[hit[0]:hit[-1] + 1]
    elif start is not None:
        hi = end if end is not None and end > start else start
        chosen = [a for a in rows if float(a["start"]) <= hi and float(a["end"]) >= start]
    else:
        chosen = []
    return [Line(float(a["start"]), float(a["end"]), str(a["text"]).strip().rstrip("，。,.；;")) for a in chosen[:MAX_LINES]]
