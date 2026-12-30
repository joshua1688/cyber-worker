"""头像旁边画着的一大块是不是图片：按「和底板不是一个颜色、够高、里面没多少字」量，不靠边线。
深色界面里的深色截图边线是断的，细长的长截图又太窄，按边线找（read.find_images）都会漏掉。"""

from __future__ import annotations

import re

import cv2
import numpy as np

IMAGE = "[图片]"
VIDEO = "[视频]"
VIDEO_NAME = re.compile(r"\.(mp4|mov|m4v|mkv|avi|webm|flv|wmv|3gp)\b", re.I)
DIFFERENT = 3  # 和底板差这么多色阶以上：画着东西（深色截图和深色底板只差四五个色阶，底板本身是一片纯色）
REACH = 1.0  # 紧挨着头像：隔的空不超过这么多个头像宽
TALL = 3.0  # 这么多个头像高、字又占得少：是图片（文件卡片、一两行的气泡没这么高）
BLANK_TALL = 1.5  # 一个字都没有的，这么高就算（一个表情、一条语音没这么高）
TEXT_SHARE = 0.15  # 字占这么多以上的是气泡
DRAWN = 0.02  # 图片里至少这么多地方和它自己的底色不同
MANY_WORDS = 4  # 图里认出这么多段字以上，才按「大半认不准」判是不是一张小字截图
SMALL_TEXT = 0.45  # 字比这么多个头像高还矮：截图里印着的小字，认不准，不当成这张图上的字


def picture_beside(crop: np.ndarray, panel: np.ndarray, face: tuple, side: str, span: tuple[float, float],
                   texts: list[tuple], until: float | None = None) -> tuple | None:
    """face 头像旁边（side 是头像在哪边）的图片框；是气泡、没画东西是 None。span：这一栏的左右边界；until：下一个头像的上边，
    只量到那里。都是像素。"""
    fx, fy, fw, fh = face
    x0, x1 = (int(fx + fw) + 1, int(span[1])) if side == "left" else (int(span[0]), int(fx) - 1)
    top = max(0, int(fy - fh / 2))
    area = crop[top:None if until is None else max(top, int(until)), max(0, x0):max(0, x1)]
    if fh < 4 or area.shape[0] < 4 or area.shape[1] < 4:
        return None
    mask = (np.abs(area[:, :, :3].astype(np.int16) - panel[:3]).max(axis=2) > DIFFERENT).astype(np.uint8)
    k = max(3, int(fh * 0.12))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=4)
    for i in range(1, n):
        x, y, w, h, filled = (int(v) for v in stats[i])
        gap = x if side == "left" else area.shape[1] - (x + w)
        if gap > REACH * fw or y > 1.5 * fh or w < fw / 2 or w > 0.95 * (span[1] - span[0]) or filled < 0.6 * w * h:
            continue
        box = (max(0, x0) + x, top + y, w, h)
        inner = [t for t in texts if inside(t, box)]
        share = sum(t[2] * t[3] for t in inner) / (w * h)
        look = crop[box[1]:box[1] + h, box[0]:box[0] + w, :3].astype(np.int16)
        if (np.abs(look - np.median(look.reshape(-1, 3), axis=0)).max(axis=2) > 3 * DIFFERENT).mean() < DRAWN:
            continue  # 一整片纯色：空白的底框
        if h >= (TALL if inner else BLANK_TALL) * fh and share < TEXT_SHARE:
            return box
    return None


def legible(words: list, unsure: set[str], tall: float = 0) -> list[tuple[str, float]]:
    """图片里信得过的字和各自的高低：认不准的（unsure）、比 tall 还矮的不要。
    大半都认不准的是缩小了的截图、文档：碰巧认「准」的那几个也是乱码，一个都不要。"""
    sure = [w for w in words if w.text not in unsure]
    if len(words) >= MANY_WORDS and len(sure) * 2 < len(words):
        return []
    return [(w.text, w.y) for w in sure if w.h >= tall]


def caption(words: list[tuple[str, float]]) -> str:
    """一块图记成什么（words：里面的字和各自的高低）：图里写着视频文件名的是视频的封面，记成一个视频，
    只留文件名那行和它下面的（大小、状态），封面画面里印的字不要；别的是图片，字跟在后面。"""
    name = next((y for text, y in words if VIDEO_NAME.search(text)), None)
    kept = [text.strip() for text, y in words if name is None or y >= name - 2]
    return " ".join([IMAGE if name is None else VIDEO, *kept])


def outermost(faces: list, mid: float, near: float) -> list[tuple]:
    """两边各自最外侧那一列的方块（头像总在最外侧，行内的表情、图标在里面）：（方块, 哪边）。"""
    out = []
    for side in ("left", "right"):
        group = [a for a in faces if (a.x + a.w / 2 < mid) == (side == "left")]
        if group:
            edge = min(a.x for a in group) if side == "left" else max(a.x + a.w for a in group)
            out += [(a, side) for a in group if abs((a.x if side == "left" else a.x + a.w) - edge) <= near]
    return out


def inside(t: tuple, box: tuple) -> bool:
    """字的中心在框里。"""
    cx, cy = t[0] + t[2] / 2, t[1] + t[3] / 2
    return box[0] <= cx <= box[0] + box[2] and box[1] <= cy <= box[1] + box[3]
