"""叠字幕图（subtitle stack）：第一句台词用整张画面，后面每句只截字幕那一条，依次叠在下面。

子进程入口：python -m cyber_worker.flow.media.subtitle_stack 视频 输出.jpg 开始,结束,台词 …
一行一个 `@cw {json}`：progress、error、done（{path, lines, burned, w, h}）。

画面里自带字幕（烧进画面的）就截画面上的：文字稿是语音认出来的，常有错字。
认字幕：亮的字（白 / 黄）紧挨着深色描边或阴影，一行行数这种像素，连成一条的就是字幕条；
每句在它说话的那段里看几帧，挑字最清楚的一帧（淡入淡出时字是半透明的）。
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
GAP = 0.012           # 两行字之间隔得比这近（画面高的比例）算同一条（两行字幕）
BAND_MIN, BAND_MAX = 0.015, 0.16
PAD = 0.014           # 字幕条上下各多留一点
ENOUGH = 0.0004       # 字幕条里描边字的像素至少占整张图这么多，才算画面自带字幕
DRAWN_BAND = 0.1      # 自己写字幕时字幕条的高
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


def stroked_text(rgb: np.ndarray) -> np.ndarray:
    """描边字的像素：亮（白字、黄字）而且旁边几个像素内有深色（描边、阴影）。天空、白衣服这种大片亮的不算。"""
    r, g, b = (rgb[..., i].astype(np.int16) for i in range(3))
    low = np.minimum(np.minimum(r, g), b)
    white = low > 200
    yellow = (r > 200) & (g > 170) & (b < 130)
    dark = np.maximum(np.maximum(r, g), b) < 90
    near_dark = cv2.dilate(dark.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
    return (white | yellow) & near_dark


def find_band(rgb: np.ndarray) -> Band | None:
    """这一帧里的字幕条：先找下面，没有再找上面。"""
    h, w = rgb.shape[:2]
    x0, x1 = int(w * (1 - CENTER) / 2), int(w * (1 + CENTER) / 2)
    rows = stroked_text(rgb[:, x0:x1]).sum(axis=1)
    lit = rows >= max(3, (x1 - x0) * ROW_MIN)
    for lo, hi in ((int(h * (1 - BOTTOM_ZONE)), h), (0, int(h * TOP_ZONE))):
        runs: list[list[int]] = []
        for y in range(lo, hi):
            if not lit[y]:
                continue
            if runs and y - runs[-1][1] <= h * GAP:
                runs[-1][1] = y
            else:
                runs.append([y, y])
        good = [(a, b) for a, b in runs if h * BAND_MIN <= b - a + 1 <= h * BAND_MAX]
        if good:
            a, b = max(good, key=lambda r: rows[r[0]:r[1] + 1].sum())
            return Band(a, b, float(rows[a:b + 1].sum()) / (h * w))
    return None


def best_frame(frames: list[np.ndarray]) -> tuple[np.ndarray, Band | None]:
    """一句话的几帧里挑字最清楚的那帧（描边字最多）；都没有字就取中间那帧。"""
    scored = [(f, find_band(f)) for f in frames]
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


def draw_subtitle(rgb: np.ndarray, text: str) -> np.ndarray:
    """画面里没有字幕：把台词写在下方正中，白字黑边。"""
    from PIL import Image, ImageDraw
    h, w = rgb.shape[:2]
    img = Image.fromarray(rgb)
    size = max(16, int(h * 0.05))
    f = font(size)
    d = ImageDraw.Draw(img)
    stroke = max(2, size // 12)
    box = d.textbbox((0, 0), text, font=f, stroke_width=stroke)
    tw, th = box[2] - box[0], box[3] - box[1]
    y = int(h * (1 - DRAWN_BAND / 2)) - th // 2 - box[1]
    d.text(((w - tw) // 2 - box[0], y), text, font=f, fill=(255, 255, 255), stroke_width=stroke, stroke_fill=(0, 0, 0))
    return np.asarray(img)


def stack(chosen: list[tuple[np.ndarray, Band | None]], lines: list[Line]) -> tuple[np.ndarray, bool]:
    """拼起来：第一句整张，后面的截同一条字幕条。回（图, 是不是画面自带的字幕）。"""
    img, burned, _ = stack_with_band(chosen, lines)
    return img, burned


def stack_with_band(chosen: list[tuple[np.ndarray, Band | None]], lines: list[Line]
                    ) -> tuple[np.ndarray, bool, tuple[int, int]]:
    """同 stack，再回字幕条的上下边（认字幕上的字用）。"""
    h = chosen[0][0].shape[0]
    bands = [b for _, b in chosen if b is not None]
    burned = len(bands) * 2 >= len(chosen) and sum(b.score for b in bands) / len(bands) >= ENOUGH
    if burned:
        pad = int(h * PAD)
        top = max(0, min(b.top for b in bands) - pad)
        bottom = min(h, max(b.bottom for b in bands) + pad + 1)
        frames = [f for f, _ in chosen]
    else:
        top, bottom = int(h * (1 - DRAWN_BAND)), h
        frames = [draw_subtitle(f, ln.text) for (f, _), ln in zip(chosen, lines, strict=True)]
    w = min(f.shape[1] for f in frames)
    parts = [frames[0][:, :w]] + [f[top:bottom, :w] for f in frames[1:]]
    return np.vstack(parts), burned, (top, bottom)


READ_PAD = 6  # 认字时字幕条上下只多留这么几个像素（留多了会把画面里的东西认成字）


def read_strips(chosen: list[tuple[np.ndarray, Band | None]], top: int, bottom: int) -> list[str]:
    """字幕条上写的字（文字稿是语音认的，常有错字；画面上的才是准的）。认不了字就都是空的。"""
    try:
        from cyber_worker.flow.vision.ocr import Ocr
        ocr = Ocr()
        out = []
        for f, band in chosen:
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


def times_in(line: Line) -> list[float]:
    span = max(0.0, line.end - line.start)
    return [line.start + span * p for p in PICKS] if span >= 0.3 else [line.start + span / 2]


def emit(**ev) -> None:
    print(EVENT + json.dumps(ev, ensure_ascii=False), flush=True)


def make(video: str, out: Path, lines: list[Line]) -> dict:
    chosen = []
    for i, ln in enumerate(lines):
        frames = grab(video, times_in(ln))
        if not frames:
            raise ValueError(f"{ln.start:.1f} 秒那里取不到画面")
        chosen.append(best_frame(frames))
        emit(progress={"pct": round((i + 1) / len(lines) * 90), "stage": "截画面"})
    img, burned, (top, bottom) = stack_with_band(chosen, lines)
    out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out), cv2.cvtColor(img, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 95])
    texts = read_strips(chosen, top, bottom) if burned else [ln.text for ln in lines]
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
