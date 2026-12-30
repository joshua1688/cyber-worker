"""截图上几种检测模型认不出、又很要紧的小东西（灰掉的按钮、标题栏右边叠在照片上的白图标、贴着的图片）；
选图、选文件的勾选框见 pickers。

都在大约每点 2 像素的截图上看（scale = 截图像素 / 点），尺寸按点算。
"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence

import cv2
import numpy as np

Box = tuple[float, float, float, float]  # x、y、宽、高（点）

TITLE_NEAR = 3.0    # 标题栏的图标和返回箭头最多差这么高（点）
DIM = 60            # 按钮上的字和底色差不到这么多灰度：灰掉了
PILL = 8            # 按钮自己的底色和外面至少差这么多：有底的才是按钮
PIC_MIN = 48        # 图片的短边至少这么多点
PIC_WIDE = 0.8      # 比窗口宽的这么多还宽：是封面、整页的图，上面常叠着按钮
PIC_STEP = 25       # 和页面底色差这么多才算不是底色
PIC_COLOURS = 40    # 每色分 8 档，至少这么多种颜色
CORNER = 0.8        # 标题栏右边从窗口宽的这里开始
WHITE, BLACK = 246, 60
GLYPH_MIN, GLYPH_MAX = 8.0, 28.0  # 标题栏图标多大（点）
CLOCK = re.compile(r"\d{1,2}:\d{2}")
LENGTH = re.compile(r"(?:\d{1,2}:)?\d{1,2}:\d{2}")  # 视频格子角上写的时长
CORNER_TALL, CORNER_WIDE = 26.0, 64.0  # 时长写在格子的角上，占这么大一块（点）
CORNER_ZOOM = 3.5   # 一点放大到几个像素再认
CORNER_GAP, CORNER_COLS = 40, 4  # 拼成一张时每块隔开多远、一行几块
LENGTH_LOW = 0.7    # 时长写在格子靠下的这里
STATUS_TOP = 0.05   # 状态栏在画面最上面这么高以内


def length_on(texts: Sequence[tuple[str, Box]], tile: Box) -> str:
    """这一格角上、靠下写的视频时长；没看到是空的。"""
    x, y, w, h = tile
    for text, (tx, ty, tw, th) in texts:
        if x <= tx + tw / 2 <= x + w and y + LENGTH_LOW * h <= ty + th / 2 <= y + h and (m := LENGTH.search(text)):
            return m.group(0)
    return ""


def lengths_again(shot: np.ndarray, tiles: Sequence[Box], scale: float,
                  read: Callable[[np.ndarray], Sequence]) -> dict[int, str]:
    """整页认字时漏掉的时长：把这几格的四个角裁出来放大，拼成一张再认一遍。{第几格: 时长}。

    每个角放两份：原样的，和只留比周围亮的细笔画的（白字压在花的画面上，原样认不出）。
    """
    cells: list[tuple[int, np.ndarray]] = []
    size = max(3, int(5 * scale)) | 1  # 比笔画粗、比照片里的亮块细
    tall, zoom = int(CORNER_TALL * scale), CORNER_ZOOM / scale
    for n, (x, y, w, h) in enumerate(tiles):
        wide = int(min(w / 2, CORNER_WIDE) * scale)
        for left in (int(x * scale), int((x + w) * scale) - wide):
            for top in (int(y * scale), int((y + h) * scale) - tall):
                part = shot[max(0, top):top + tall, max(0, left):left + wide, :3]
                if min(part.shape[:2]) < tall // 2:
                    continue
                gray = cv2.cvtColor(part, cv2.COLOR_BGR2GRAY)
                ink = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size)))
                strokes = np.minimum(ink * (255.0 / max(1, int(ink.max()))), 255).astype(np.uint8)
                for look in (255 - gray, 255 - strokes):
                    cells.append((n, cv2.resize(look, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)))
    if not cells:
        return {}
    w, h = (max(c.shape[k] for _, c in cells) + CORNER_GAP for k in (1, 0))
    sheet = np.full((h * -(-len(cells) // CORNER_COLS), w * CORNER_COLS), 255, np.uint8)
    for i, (_, cell) in enumerate(cells):
        at_y, at_x = i // CORNER_COLS * h, i % CORNER_COLS * w
        sheet[at_y:at_y + cell.shape[0], at_x:at_x + cell.shape[1]] = cell
    out: dict[int, str] = {}
    for t in read(cv2.cvtColor(sheet, cv2.COLOR_GRAY2BGR)):
        i = int((t.y + t.h / 2) // h) * CORNER_COLS + int((t.x + t.w / 2) // w)
        if i < len(cells) and (m := LENGTH.search(t.text.replace("：", ":"))):
            out.setdefault(cells[i][0], m.group(0))
    return out


def dimmed(shot: np.ndarray, box: Box, scale: float) -> bool:
    """这个按钮是不是灰掉的：自己有一块底色，上面的字却和底色差不多。"""
    x0, y0, x1, y1 = (int(v * scale) for v in (box[0], box[1], box[0] + box[2], box[1] + box[3]))
    pad = max(2, int(3 * scale))
    H, W = shot.shape[:2]
    if x0 - pad < 0 or y0 - pad < 0 or x1 + pad >= W or y1 + pad >= H or x1 - x0 < 8 or y1 - y0 < 8:
        return False
    gray = cv2.cvtColor(shot[:, :, :3], cv2.COLOR_BGR2GRAY).astype(int)
    inner = gray[y0 + (y1 - y0) // 5:y1 - (y1 - y0) // 5, x0 + (x1 - x0) // 10:x1 - (x1 - x0) // 10]
    outer = np.concatenate([gray[y0 - pad, x0:x1], gray[y1 + pad, x0:x1]])
    ground = float(np.median(inner))
    flat = np.mean(np.abs(inner - ground) <= 4) >= 0.5 and float(outer.std()) < PILL  # 图里的字：底色花，不是按钮
    if not flat or abs(ground - float(np.median(outer))) < PILL:
        return False
    far = float(np.abs(inner - ground).max())
    return PILL < far < DIM


def pictures(shot: np.ndarray, scale: float) -> list[Box]:
    """页面上贴着的图片（缩略图、照片、贴图）：和页面底色不一样、四四方方、颜色花的一块。占满整个宽度的不算。"""
    small = cv2.resize(shot[:, :, :3], None, fx=1 / scale, fy=1 / scale, interpolation=cv2.INTER_AREA)
    ground = np.median(small.reshape(-1, 3), axis=0)
    mask = (np.abs(small.astype(int) - ground).max(axis=2) > PIC_STEP).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    out = []
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in stats[i])
        if min(w, h) < PIC_MIN or w > PIC_WIDE * small.shape[1] or area < 0.85 * w * h:
            continue
        colours = np.unique((small[y:y + h, x:x + w] // 32).reshape(-1, 3), axis=0)
        if len(colours) >= PIC_COLOURS:
            out.append((float(x), float(y), float(w), float(h)))
    return out


def corner_glyphs(shot: np.ndarray, scale: float, y: float) -> list[Box]:
    """标题栏右边的小图标（y = 左边返回箭头那一行的中线，点）：叠在照片上的白图标、浅底上的黑图标。"""
    half = GLYPH_MAX / 2
    x0, y0 = int(shot.shape[1] * CORNER), max(0, int((y - half) * scale))
    band = shot[y0:int((y + half) * scale), x0:, :3]
    if not band.size:
        return []
    out = []
    for mask in (band.min(axis=2) >= WHITE, band.max(axis=2) <= BLACK):
        n, _, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
        for i in range(1, n):
            bx, by, bw, bh, area = (int(v) for v in stats[i])
            w, h = bw / scale, bh / scale
            if not (GLYPH_MIN <= w <= GLYPH_MAX and GLYPH_MIN <= h <= GLYPH_MAX and 0.5 <= w / h <= 2 and area >= 0.4 * bw * bh):
                continue
            mid = (y0 + by + bh / 2) / scale
            if abs(mid - y) <= TITLE_NEAR and bx + bw < band.shape[1]:
                out.append(((x0 + bx) / scale, (y0 + by) / scale, w, h))
    return out


def status_line(texts: Sequence[tuple[str, Box]], height: float) -> float:
    """手机最上面那条状态栏（时间、电量、信号）的下沿（点）：认得出时间才算，没有是 0。"""
    for text, (_x, y, _w, h) in texts:
        if y + h <= height * STATUS_TOP and CLOCK.search(text):
            return y + h * 1.4
    return 0.0
