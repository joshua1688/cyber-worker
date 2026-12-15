"""表情包换字（meme caption replacement）：擦掉原配字，按聊天的意思写上新字。

规矩：绝不盖住表情（主体的凸包外才能写）；原配字在哪就写在哪附近，没有原配字就写在表情下面；
原配字压在画面上（擦了会留痕）：新字带描边直接盖在原字位置，超出原字的部分也不碰到主体；
哪都放不下就加一条边写。动图每一帧都换、位置只算一次；配字本身一句句在变的动图不换（返回 None），
压在画面上的大片字也不擦（擦了多半露出半张脸）。只认「像字」的框：有汉字或两个以上字母连着，
「000」这种常是眼睛鼻孔。boxes 是建索引时 OCR 读到的字框（原图像素）。
"""
from __future__ import annotations

import functools
import re
import sys
import threading
import time
import uuid
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

MIN_SCORE = 0.6
# 字框外的宽度按字的行高算，图缩放后「能不能擦」的判断不变
PAD = 0.08  # 字框外再留多少
RING = 0.12  # 字框外取底色的那一圈多宽
FONTS = {  # 粗一点的黑体：Mac 自带华文黑体中，Windows 自带微软雅黑粗体
    "darwin": ("/System/Library/Fonts/STHeiti Medium.ttc", "/System/Library/Fonts/PingFang.ttc"),
    "win32": ("C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"),
}


@functools.cache
def font_path() -> str:
    for p in FONTS.get(sys.platform, ()):
        if Path(p).is_file():
            return p
    raise OSError("这台电脑上找不到写中文的字体")


def load(path: Path) -> np.ndarray:
    """第一帧（BGR），透明的地方垫白。"""
    im = Image.open(path)
    im.seek(0)
    im = im.convert("RGBA")
    bg = Image.new("RGBA", im.size, "white")
    bg.alpha_composite(im)
    return cv2.cvtColor(np.array(bg.convert("RGB")), cv2.COLOR_RGB2BGR)


_MARK = re.compile(r"(\.com|www\.|@|\d{1,2}:\d{2}|views?$)", re.I)


# 算「字」的：有汉字，或两个以上字母连着（成词的英文）。「000」「00J」常是眼睛鼻孔，不算
_REAL = re.compile(r"[\u4e00-\u9fff]|[A-Za-z]{2,}")


def caption(boxes, w, h):
    """配字 = 字号最大的那几行；水印、小字、铺满全图的字不算。"""
    marks = [b for b in boxes if _MARK.search(b["text"])]

    def beside_mark(b):  # 跟水印同一行、挨着的字（「微茶」+「WXCHA.com」）
        cy = b["y"] + b["h"] / 2
        return any(m["y"] - m["h"] < cy < m["y"] + 2 * m["h"]
                   and abs((b["x"] + b["w"] / 2) - (m["x"] + m["w"] / 2)) < 3 * max(b["w"], m["w"])
                   for m in marks)

    # 只有真的字才擦：纯符号（「??」「!」）常常是画面本身，比如问号脸
    words = [b for b in boxes if b not in marks and not beside_mark(b) and _REAL.search(b["text"])]
    big = [b for b in words if b["h"] >= h * 0.03]
    if not big:
        return [], []
    top = max(b["h"] for b in big)
    main = [b for b in big if b["h"] >= top * 0.6]
    x0, y0, x1, y1 = _region(main, w, h)
    # 范围很大：只有上下各一段、贴着图边的配字（行数少）照样算；满图都是字、或字在中间的不算
    if (x1 - x0) * (y1 - y0) > w * h * 0.4:
        edge = all(b["y"] + b["h"] < h * 0.3 or b["y"] > h * 0.7 for b in main)
        if len(main) > 4 or not edge:
            return [], []
    rest = [b for b in words if b not in main and b["h"] >= h * 0.015]  # 其余的字（「-999」那种小字）也擦掉
    return main, rest


def _line_h(boxes) -> float:
    return float(np.median([b["h"] for b in boxes]))


def _width(boxes, share, least) -> int:
    return max(least, round(_line_h(boxes) * share))


def _region(boxes, w, h):
    pad = _width(boxes, PAD, 2)
    x0 = max(0, int(min(b["x"] for b in boxes)) - pad)
    y0 = max(0, int(min(b["y"] for b in boxes)) - pad)
    x1 = min(w, int(max(b["x"] + b["w"] for b in boxes)) + pad)
    y1 = min(h, int(max(b["y"] + b["h"] for b in boxes)) + pad)
    return x0, y0, x1, y1


def _ring(img, x0, y0, x1, y1, r):
    h, w = img.shape[:2]
    a = img[max(0, y0 - r):min(h, y1 + r), max(0, x0 - r):min(w, x1 + r)].reshape(-1, 3)
    return a


def _erase(img, boxes):
    """擦掉原配字，返回 (图, 字色, 行高, 原配字中心)。"""
    h, w = img.shape[:2]
    x0, y0, x1, y1 = _region(boxes, w, h)
    r = _width(boxes, RING, 3)
    bg = np.median(_ring(img, x0, y0, x1, y1, r), axis=0)
    patch = img[y0:y1, x0:x1].astype(float)
    dist = np.linalg.norm(patch - bg, axis=2)
    ink = patch[dist > np.percentile(dist, 85)]
    color = tuple(int(c) for c in np.median(ink, axis=0)[::-1]) if len(ink) else (0, 0, 0)
    if _ring(img, x0, y0, x1, y1, r).std(axis=0).mean() < 12:  # 底色平：直接填
        img[y0:y1, x0:x1] = bg
    else:  # 底色不平：只修补笔画
        mask = np.zeros((h, w), np.uint8)
        mask[y0:y1, x0:x1] = (dist > 40).astype(np.uint8) * 255
        img = cv2.inpaint(img, cv2.dilate(mask, np.ones((5, 5), np.uint8)), 5, cv2.INPAINT_TELEA)
    line_h = int(np.median([b["h"] for b in boxes]))
    return img, color, line_h, ((x0 + x1) / 2, (y0 + y1) / 2)


def _figure(img):
    """画面主体（人物 / 表情）的范围：跟底色不一样的大块，再往外留一点边。"""
    h, w = img.shape[:2]
    edge = np.concatenate([img[0], img[-1], img[:, 0], img[:, -1]]).astype(float)
    bg = np.median(edge, axis=0)
    ink = (np.linalg.norm(img.astype(float) - bg, axis=2) > 40).astype(np.uint8)
    ink = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(ink)
    keep = np.zeros_like(ink)
    pts = [np.argwhere(lab == i)[:, ::-1] for i in range(1, n) if stats[i, cv2.CC_STAT_AREA] >= h * w * 0.003]
    if pts:  # 整个主体的外轮廓都算（熊猫头的白脸跟底色一样白，只看线条会漏掉）
        cv2.fillConvexPoly(keep, cv2.convexHull(np.concatenate(pts).astype(np.int32)), 1)
    m = max(4, int(min(h, w) * 0.015))
    return cv2.dilate(keep, np.ones((2 * m + 1, 2 * m + 1), np.uint8)), bg


def _split(text, n):
    """分成 n 行、每行差不多长；数字、英文单词不拆开。"""
    if n <= 1:
        return [text]
    toks = re.findall(r"[A-Za-z0-9\-+.%¥$]+|.", text)
    per = len(text) / n
    lines, cur = [], ""
    for t in toks:
        if cur and len(cur) + len(t) > per + 0.5 and len(lines) < n - 1:
            lines.append(cur)
            cur = ""
        cur += t
    lines.append(cur)
    return lines


OUTLINE = 0.1  # 盖在画面上的字：描边宽度占字号的比例，盖住擦过的痕迹


def _layout(d, text, size, n, outline=0.0):
    f = ImageFont.truetype(font_path(), size)
    sw = max(size // 45, round(size * outline))  # 平常稍微加粗一点；盖字时是一圈描边
    lines = _split(text, n)
    bw = max(d.textlength(ln, font=f) for ln in lines) + 2 * sw
    bh = len(lines) * size * 1.15 + 2 * sw
    return f, sw, lines, int(bw) + 1, int(bh) + 1


def _on_picture(img, boxes) -> bool:
    """原配字压在画面上（字周围的底色不平）。"""
    h, w = img.shape[:2]
    x0, y0, x1, y1 = _region(boxes, w, h)
    return _ring(img, x0, y0, x1, y1, _width(boxes, RING, 3)).std(axis=0).mean() >= 12


def _cover(fig, boxes, d, text, start, cx, cy):
    """新字盖在原配字的位置：以原字中心为准，放不下就缩小或折两行；超出原字的部分不能碰到人物。
    找不到返回 None。"""
    h, w = fig.shape
    free = fig == 0
    x0, y0, x1, y1 = _region(boxes, w, h)
    free[y0:y1, x0:x1] = True  # 原字那块本来就有字
    for size in range(start, 10, -2):
        for n in (1, 2):
            f, sw, lines, bw, bh = _layout(d, text, size, n, OUTLINE)
            if bw > w * 0.96 or bh > h:
                continue
            left = int(min(max(2, cx - bw / 2), w - bw - 2))
            top = int(min(max(2, cy - bh / 2), h - bh - 2))
            if free[top:top + bh, left:left + bw].all():
                return f, sw, lines, left, top
    return None


def _contrast(color) -> tuple:
    """描边色：浅色字配深色边，深色字配白边。"""
    r, g, b = color
    return (20, 20, 20) if 0.299 * r + 0.587 * g + 0.114 * b > 140 else (255, 255, 255)


def _place(fig, d, text, start, cx, cy, below=False):
    """找一个不碰到主体的位置：大字优先、离原位置近优先。找不到返回 None。"""
    H, W = fig.shape
    maxw = W * 0.94
    for size in range(start, max(11, int(start * 0.7)) - 1, -2):
        for n in (1, 2):
            f, sw, lines, bw, bh = _layout(d, text, size, n)
            if bw > maxw or bh > H:
                continue
            left = int(min(max(2, cx - bw / 2), W - bw - 2))
            low = int(np.nonzero(fig.any(axis=1))[0].max()) + 1 if below and fig.any() else 0
            tops = sorted(range(low, H - bh + 1, 3), key=lambda t: abs(t + bh / 2 - cy))
            for top in tops:
                if not fig[top:top + bh, left:left + bw].any():
                    return f, sw, lines, left, top
    return None


MAX_ERASE = 0.15  # 要擦的字面积超过整张图这么多就不擦
MIN_SIDE = 240  # 太小的图先放大到长边这么大再改字，不然字小得看不清


def _grow(fr):
    k = MIN_SIDE / max(fr.shape[:2])
    return cv2.resize(fr, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC) if k > 1 else fr


def _erasable(img, boxes, rest) -> bool:
    """原配字能不能安全擦掉：纯色底上的字随便擦；压在画面上的字只擦占地小的（大片的多半压着脸）。"""
    h, w = img.shape[:2]
    for group in [boxes] + [[b] for b in rest]:
        if not group:
            continue
        x0, y0, x1, y1 = _region(group, w, h)
        flat = _ring(img, x0, y0, x1, y1, _width(group, RING, 3)).std(axis=0).mean() < 12
        if not flat and (x1 - x0) * (y1 - y0) > w * h * MAX_ERASE:
            return False
    return True


def editable(path: Path, boxes, ocr=None) -> bool:
    """这张图的字能不能换（挑图时告诉模型）。"""
    frames, durs = _frames(path)
    h, w = frames[0].shape[:2]
    k = max(h, w) / max(Image.open(path).size)
    raw = [{**b, "x": b["x"] * k, "y": b["y"] * k, "w": b["w"] * k, "h": b["h"] * k} for b in boxes]
    main, rest = caption(raw, w, h)
    if durs and main and (ocr is None or _caption_moves(frames, main, ocr)):  # 动图没法核对字在不在变：当它在变
        return False
    return _erasable(frames[0], main, rest)


def _frames(path: Path):
    """每一帧（BGR）和每帧停留的毫秒数；静态图就一帧、时长 None。太小的图放大。"""
    im = Image.open(path)
    n = getattr(im, "n_frames", 1)
    if n <= 1:
        return [_grow(load(path))], None
    frames, durs = [], []
    for i in range(n):
        im.seek(i)
        fr = im.convert("RGBA")
        bg = Image.new("RGBA", fr.size, "white")
        bg.alpha_composite(fr)
        frames.append(_grow(cv2.cvtColor(np.array(bg.convert("RGB")), cv2.COLOR_RGB2BGR)))
        durs.append(im.info.get("duration", 100) or 100)
    return frames, durs


def _caption_moves(frames, boxes, ocr) -> bool:
    """动图的配字是不是在变（字一句句冒出来）：中间帧、最后一帧再读一次，跟第一帧对不上就算在变。"""
    from difflib import SequenceMatcher
    first = "".join(b["text"] for b in boxes)
    x0, y0, x1, y1 = _region(boxes, frames[0].shape[1], frames[0].shape[0])
    for fr in (frames[len(frames) // 2], frames[-1]):
        got = "".join(b.text for b in ocr.read(fr[y0:y1, x0:x1]) if b.score >= MIN_SCORE)
        if SequenceMatcher(None, first, got).ratio() < 0.6:
            return True
    return False


def swap(path: Path, text: str, out: Path, boxes, ocr=None) -> Path | None:
    """换字。动图每一帧都换（位置只算一次）；配字本身在变的动图不换，返回 None。返回写出的文件。"""
    frames, durs = _frames(path)
    h, w = frames[0].shape[:2]
    raw = boxes
    k = max(h, w) / max(Image.open(path).size)
    if k != 1:
        raw = [{**b, "x": b["x"] * k, "y": b["y"] * k, "w": b["w"] * k, "h": b["h"] * k} for b in raw]
    boxes, rest = caption(raw, w, h)
    if durs and boxes and (ocr is None or _caption_moves(frames, boxes, ocr)):
        return None
    if not _erasable(frames[0], boxes, rest):
        return None
    cleaned = []
    for fr in frames:
        for b in rest:
            fr = _erase(fr, [b])[0]
        if boxes:
            fr, c, lh, center = _erase(fr, boxes)
            if not cleaned:
                color, line_h, (cx, cy) = c, lh, center
        cleaned.append(fr)
    if boxes:
        start = max(14, int(line_h * 0.95))
    else:  # 没配字：靠底部写
        color, cx, cy = (0, 0, 0), w / 2, h
        start = max(14, int(min(h, w) * 0.09))
    # 表情会动：每一帧人物出现过的地方都算进去
    step = max(1, len(cleaned) // 12)
    fig, bg = _figure(cleaned[0])
    for fr in cleaned[step::step]:
        fig = fig | _figure(fr)[0]
    d = ImageDraw.Draw(Image.new("RGB", (w, h)))
    over = bool(boxes) and _on_picture(frames[0], boxes)
    spot = _cover(fig, boxes, d, text, start, cx, cy) if over else None  # 原字压在画面上：擦不干净，带描边盖在原位置
    over = spot is not None
    if spot is None:
        spot = _place(fig, d, text, start, cx, cy, below=not boxes)  # 没原配字：只写在表情下面
    pad = None
    if spot is None:  # 哪都放不下：加一条边写，不盖住表情
        n = 1 if _layout(d, text, start, 1)[3] <= w * 0.94 else 2
        f, sw, lines, bw, bh = _layout(d, text, start, n)
        band = bh + 2 * max(6, start // 3)
        at_top = bool(boxes) and cy < h / 2  # 没原配字：字在下
        side = max(0, int((bw / 0.94 - w) / 2) + 1)  # 两行还放不下：左右加宽
        pad = (band if at_top else 0, 0 if at_top else band, side, side)
        left, top = int((w + 2 * side - bw) / 2), (band - bh) // 2 + (0 if at_top else h)
    else:
        f, sw, lines, left, top = spot
    fill = tuple(int(c) for c in bg)
    pics = []
    for fr in cleaned:
        if pad:
            fr = cv2.copyMakeBorder(fr, *pad, cv2.BORDER_CONSTANT, value=fill)
        pil = Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB))
        d = ImageDraw.Draw(pil)
        bw = max(d.textlength(ln, font=f) for ln in lines)
        for i, ln in enumerate(lines):
            x = left + sw + (bw - d.textlength(ln, font=f)) / 2
            d.text((x, top + sw + i * f.size * 1.15), ln, font=f, fill=color, stroke_width=sw,
                   stroke_fill=_contrast(color) if over else color)
        pics.append(pil)
    if not durs:
        pics[0].save(out)
        return out
    out = out.with_suffix(".gif")
    pics[0].save(out, save_all=True, append_images=pics[1:], duration=durs, loop=0, disposal=2)
    return out


def size(path: Path) -> tuple[int, int]:
    """图片宽高（只读文件头）。"""
    with Image.open(path) as im:
        return im.size


class CaptionJobs:
    """发表情包时在后台换字：先把字发出去，图做好了页面再来取（最多等 wait 秒）。
    字不能换、新字和原字一样、换不了（动图字在变、字压在脸上）：原图照发。做好的放 out，留 KEEP_DAYS 天。"""

    KEEP_DAYS = 3

    def __init__(self, out: Path, ocr=None) -> None:
        self.out, self.ocr = Path(out), ocr
        self._lock = threading.Lock()
        self._jobs: dict[str, tuple[threading.Event, list]] = {}

    def make(self, src: Path, text: str, boxes: list, original: str = "") -> str:
        key = uuid.uuid4().hex
        done, got = threading.Event(), []
        with self._lock:
            self._jobs[key] = (done, got)

        def work() -> None:
            try:
                self.out.mkdir(parents=True, exist_ok=True)
                cutoff = time.time() - self.KEEP_DAYS * 86400
                for old in self.out.iterdir():
                    if old.stat().st_mtime < cutoff:
                        old.unlink(missing_ok=True)
                made = swap(src, text, self.out / f"{key}.png", boxes, self.ocr) if text and text != original else None
                got.append(made or src)
            except Exception:  # noqa: BLE001 —— 换不了字就发原图，不让这张图拖住回答
                got.append(src)
            finally:
                done.set()
        threading.Thread(target=work, daemon=True, name="meme-caption").start()
        return key

    def wait(self, key: str, timeout: float) -> Path | None:
        """做好的图；还没做好、不认识的 key 返回 None。"""
        with self._lock:
            job = self._jobs.get(key)
        if job is None or not job[0].wait(timeout):
            return None
        return job[1][0] if job[1] else None
