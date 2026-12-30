"""认聊天里的语音消息（voice note）：一个气泡里只写着时长（5s、5"、5秒、0:05），旁边画着波形、小喇叭或播放键。

认字会把波形认成「川…」「Ⅲ」，把旁边的「转文字」按钮当成人名。在分消息之前先把这些气泡挑出来，
气泡里的碎字换成一句「[语音 5 秒]」，挨着的按钮拿掉。只看样子，不认是哪个应用。
只写着时长、气泡里什么也没画的，是对方打的字（「5s」），不动。
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np

from cyber_worker.automation.vision.ocr import TextBox

_JUNK = r"[^\w\s]|[川Ⅲ丨Il1|三二]"  # 和时长认成一块的波形、喇叭
_LENGTH = re.compile(rf"^(?:{_JUNK}|\s)*?(?:(\d{{1,2}}):(\d\d)|(\d{{1,3}})\s*(?:[sS秒]|[\"”“″＂]|['’′‘]{{1,2}}))(?:{_JUNK}|\s)*$")
# 时长前面粘着几个字：可能是波形认成的
_GLUED = re.compile(r"^\D{1,6}?(\d{1,2}:\d\d|\d{1,3}\s*(?:[sS秒]|[\"”“″＂]|['’′‘]{1,2}))$")
_PLAIN = re.compile(r"^\d[\d:]*\s*(?:[sS秒]|[^\w\s]{1,2})?$")  # 只有时长，没有别的碎字
FLAT = 8            # 和气泡底色差不到这么多色阶：还是气泡
MARK = 30           # 差这么多：是画在气泡上的东西
TALL = 4.5          # 气泡最高是时长那几个字的几倍（再高就不是一条语音，是整块底板、图片）
SHORT = 1.3         # 最矮
EXTRA = 0.5         # 比字宽出这么多个字高：还画着别的
SURE = 0.9          # 气泡里别的字认得这么准、又有两个字以上：是一句话，不是波形
BARS = 5            # 波形至少有这么多根竖条
BAR_WIDE = 0.3      # 一根竖条最宽是字高的几倍
APART = 0.3         # 隔开这么多个字高：是两样东西（喇叭和时长）
PARTS = 4           # 一个语音气泡里最多几样东西
BUTTON = 6          # 气泡外面同一行、挨着的按钮最多几个字（「转文字」）
BUTTON_NEAR = 3.0   # 离气泡不超过几个字高


@dataclass(frozen=True)
class VoiceNote:
    """一条语音在画面里的位置（像素）和时长（秒）。"""

    x: int
    y: int
    w: int
    h: int
    seconds: int


def seconds_of(text: str) -> int | None:
    m = _LENGTH.match(text.strip())
    if m is None:
        return None
    n = int(m[1]) * 60 + int(m[2]) if m[1] else int(m[3])
    return n if n > 0 else None


def _bubble(crop: np.ndarray, b: TextBox) -> tuple[tuple[int, int, int, int], np.ndarray] | None:
    """时长写在哪块底色上：那一块的外框和底色；太高（写在整块底板上）、太矮的返回 None。"""
    h, w = crop.shape[:2]
    pad = max(2, int(b.h * 0.15))
    x0, y0 = max(0, int(b.x) - pad), max(0, int(b.y) - pad)
    around = crop[y0:min(h, int(b.y + b.h) + pad), x0:min(w, int(b.x + b.w) + pad)]
    if around.size == 0:
        return None
    ground = np.median(around.reshape(-1, around.shape[-1]), axis=0)
    top, bottom = max(0, int(b.y - TALL * b.h)), min(h, int(b.y + (TALL + 1) * b.h))
    flat = (np.abs(crop[top:bottom].astype(np.int16) - ground).max(axis=2) <= FLAT).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(flat, connectivity=4)
    inside = labels[y0 - top:y0 - top + around.shape[0], x0:x0 + around.shape[1]]
    ids = np.bincount(inside[inside > 0].ravel(), minlength=count) if (inside > 0).any() else None
    if ids is None:
        return None
    x, y, bw, bh, _ = (int(v) for v in stats[int(ids.argmax())])
    if not SHORT * b.h <= bh <= TALL * b.h or bw >= 0.95 * w:
        return None
    return (x, y + top, bw, bh), ground


def _drawn(crop: np.ndarray, rect: tuple[int, int, int, int], ground: np.ndarray, b: TextBox) -> bool:
    """气泡里除了时长，还画着东西（波形、喇叭、播放键）：画的总共比时长那几个字该有的宽。
    不能只看认字的框外面：认字常把喇叭一起圈进框里，却不写出来。"""
    x, y, w, h = rect
    area = np.abs(crop[y:y + h, x:x + w].astype(np.int16) - ground).max(axis=2) > MARK
    edge = max(2, h // 5)  # 圆角外面露出来的底板不算
    cols = np.flatnonzero(area[edge:-edge, edge:-edge].any(axis=0))
    text = sum(0.8 if "\u4e00" <= c <= "\u9fff" else 0.45 if c.isalnum() else 0.25 for c in b.text.strip()) * b.h
    return len(cols) > 0 and cols[-1] - cols[0] + 1 >= text + EXTRA * b.h


def _waveform(crop: np.ndarray, rect: tuple[int, int, int, int], ground: np.ndarray, line: float) -> bool:
    """气泡里画着波形：一排细竖条，上下都以同一条横线居中（汉字的笔画不会这样）。"""
    x, y, w, h = rect
    ink = (np.abs(crop[y:y + h, x:x + w].astype(np.int16) - ground).max(axis=2) > MARK).astype(np.uint8)
    count, _, stats, centers = cv2.connectedComponentsWithStats(ink, connectivity=8)
    bars = [float(centers[i][1]) for i in range(1, count)
            if stats[i][2] <= max(2, BAR_WIDE * line) and stats[i][3] >= stats[i][2] and stats[i][0] > 0]
    return sum(abs(c - float(np.median(bars))) <= max(1.0, 0.08 * line) for c in bars) >= BARS if bars else False


def _split(crop: np.ndarray, rect: tuple[int, int, int, int], ground: np.ndarray, line: float) -> list[tuple[int, int]]:
    """气泡里画着的东西按空隙分成几截（左右边，像素）：喇叭一截、时长一截。"""
    x, y, w, h = rect
    edge = max(2, h // 5)
    area = np.abs(crop[y + edge:y + h - edge, x + edge:x + w - edge].astype(np.int16) - ground).max(axis=2) > MARK
    parts: list[tuple[int, int]] = []
    for c in (int(c) + x + edge for c in np.flatnonzero(area.any(axis=0))):
        if parts and c - parts[-1][1] <= APART * line:
            parts[-1] = (parts[-1][0], c + 1)
        else:
            parts.append((c, c + 1))
    return parts


def recover(crop: np.ndarray, boxes: list[TextBox], avatars: list[tuple[int, int, int, int]], line: float,
            read_line: Callable[[np.ndarray], str]) -> list[TextBox]:
    """整屏认字会漏掉语音气泡里孤零零的「4"」：头像旁边的气泡里没认出字的，把喇叭和时长分开，单独认时长那一截。
    返回补上时长的字；气泡里只有一截的（打的字、一张小图）不管。"""
    out = list(boxes)
    for ax, ay, aw, ah in avatars:
        for x in (ax + aw + line, ax - 3 * line):  # 气泡在头像右边（对方）或左边（自己）
            seed = TextBox("", x, ay + ah / 2 - line / 2, 2 * line, line, 0)
            found = _bubble(crop, seed) if 0 <= x < crop.shape[1] - 2 * line else None
            if found is None:
                continue
            (bx, by, bw, bh), ground = found
            if any(bx <= b.x + b.w / 2 <= bx + bw and by <= b.y + b.h / 2 <= by + bh for b in out):
                continue
            parts = _split(crop, (bx, by, bw, bh), ground, line)
            if not 2 <= len(parts) <= PARTS:
                continue
            pad = int(0.3 * line)
            for left, right in parts:
                text = read_line(crop[by + 2:by + bh - 2, max(bx, left - pad):min(bx + bw, right + pad)]).strip()
                if _PLAIN.match(text) and seconds_of(text) is not None:
                    out.append(TextBox(text, left, by + (bh - line) / 2, right - left, line, 1.0))
                    break
    return out


def find(crop: np.ndarray, boxes: list[TextBox]) -> list[VoiceNote]:
    out: list[VoiceNote] = []
    for b in boxes:
        seconds, glued = seconds_of(b.text), None
        if seconds is None and (glued := _GLUED.match(b.text.strip())):
            seconds = seconds_of(glued[1])
        if seconds is None or any(n.x <= b.x + b.w / 2 <= n.x + n.w and n.y <= b.y + b.h / 2 <= n.y + n.h for n in out):
            continue
        found = _bubble(crop, b)
        if found is None:
            continue
        rect, ground = found
        if glued and not _waveform(crop, rect, ground, b.h):  # 真打的字：「等我5秒」
            continue
        x, y, w, h = rect
        others = [o for o in boxes if o is not b and x <= o.x + o.w / 2 <= x + w and y <= o.y + o.h / 2 <= y + h]
        if any(o.score >= SURE and seconds_of(o.text) is None and len(re.findall(r"[^\W\d_]", o.text)) >= 2 for o in others):
            continue
        if others or _PLAIN.match(b.text.strip()) is None or _drawn(crop, rect, ground, b):  # 波形认成的碎字也算画着东西
            out.append(VoiceNote(x, y, w, h, seconds))
    return out


def settle(crop: np.ndarray, boxes: list[TextBox]) -> tuple[np.ndarray, list[TextBox]]:
    """认出来的语音气泡：里面的碎字换成一句「[语音 5 秒]」，画着的波形抹平（不然会当成图片），挨着的按钮拿掉。
    返回（抹过的画面，换好的字）；没有语音的原样返回。"""
    notes = find(crop, boxes)
    if notes:
        crop = crop.copy()
    for n in notes:
        area = crop[n.y:n.y + n.h, n.x:n.x + n.w]
        area[:] = np.median(area.reshape(-1, area.shape[-1]), axis=0)
        line = float(np.median([b.h for b in boxes]))
        mid = n.y + n.h / 2

        def beside(b: TextBox, n: VoiceNote = n, line: float = line) -> bool:
            gap = max(b.x - (n.x + n.w), n.x - (b.x + b.w))
            return n.y <= b.y + b.h / 2 <= n.y + n.h and 0 <= gap <= BUTTON_NEAR * line and len(b.text.strip()) <= BUTTON

        boxes = [b for b in boxes if not (n.x <= b.x + b.w / 2 <= n.x + n.w and n.y <= b.y + b.h / 2 <= n.y + n.h)
                 and not beside(b)]
        inset = min(n.w / 4, line * 0.6)
        boxes.append(TextBox(f"[语音 {n.seconds} 秒]", n.x + inset, mid - line / 2, n.w - 2 * inset, line, 1.0))
    return crop, boxes
