"""画面里真正在变的那一块（motion region of interest）：录屏、小窗里放视频，背景一直不动，只有一块在变。

整幅一起比，那一块换了内容也只占一点点，切镜头、找画面都会当成没变。先在整段视频里均匀取一些相隔很近的画面对，
数每个小格有多少对在变，取变得最勤的一整块。整幅都在变的普通视频没有这样一块，返回 None，照旧看整幅。
"""
from __future__ import annotations

import io
from collections.abc import Sequence

import cv2
import numpy as np
from PIL import Image

Box = tuple[float, float, float, float]  # (左, 上, 宽, 高)，占整幅的比例

SIZE = (320, 180)      # 比较用的尺寸
PAIRS = 40             # 取多少对画面
PAIR_GAP = 0.5         # 一对画面相隔多少秒
CHANGED = 18           # 一个像素的灰度 / 颜色差多少算变了
BUSY = 0.12            # 一格在多少成的画面对里变过，算一直在变
JOIN = 13              # 相隔不到这么多像素的连成一块
SMALL, LARGE = 0.01, 0.5  # 那块占整幅的比例：太小是光标、时钟；太大就是普通视频，看整幅
STILL = 0.03           # 那块以外平均在变的比例超过这个：背景也在动，不是录屏
MARGIN = 0.12          # 给人和模型看时四周多带这么多（占那块的边长）


def times(duration: float) -> list[tuple[float, float]]:
    """取哪些画面对：均匀分布在整段里。"""
    if duration < 4 * PAIR_GAP:
        return []
    step = (duration - PAIR_GAP) / PAIRS
    return [(round((k + 0.5) * step, 3), round((k + 0.5) * step + PAIR_GAP, 3)) for k in range(PAIRS)]


def region(pairs: Sequence[tuple[np.ndarray, np.ndarray]]) -> Box | None:
    """pairs：一对对相隔很近的 RGB 画面（同一尺寸）。返回一直在变的那块，没有是 None。"""
    if len(pairs) < 4:
        return None
    w, h = SIZE
    busy = np.zeros((h, w), np.float32)
    for a, b in pairs:
        x, y = (cv2.resize(p, SIZE, interpolation=cv2.INTER_AREA).astype(np.int16) for p in (a, b))
        busy += np.abs(x - y).max(axis=2) > CHANGED
    busy /= len(pairs)
    mask = cv2.morphologyEx((busy > BUSY).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((JOIN, JOIN), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    if n < 2:
        return None
    left, top, bw, bh = (int(v) for v in stats[1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA])), :4])
    share = bw * bh / (w * h)
    outside = np.ones((h, w), bool)
    outside[top:top + bh, left:left + bw] = False
    if not SMALL <= share <= LARGE or float(busy[outside].mean()) > STILL:
        return None
    return left / w, top / h, bw / w, bh / h


def pixels(box: Box, width: int, height: int, margin: float = 0.0) -> tuple[int, int, int, int]:
    """(左, 上, 右, 下) 像素；margin：四周多带多少。"""
    x, y, w, h = box
    dx, dy = w * margin, h * margin
    return (max(0, round((x - dx) * width)), max(0, round((y - dy) * height)),
            min(width, round((x + w + dx) * width)), min(height, round((y + h + dy) * height)))


def crop(img: Image.Image, box: Box | None) -> Image.Image:
    """给模型看的样子：只留在变的那块，四周带一点。"""
    return img.crop(pixels(box, img.width, img.height, MARGIN)) if box else img


def crop_bytes(data: bytes, box: Box | None) -> bytes:
    if not box:
        return data
    buf = io.BytesIO()
    crop(Image.open(io.BytesIO(data)).convert("RGB"), box).save(buf, "JPEG", quality=88)
    return buf.getvalue()


def parse(raw) -> Box | None:
    """存在 brief.json 里、写在命令行上的那块；没有或写坏了是 None。"""
    try:
        got = [float(v) for v in (raw.split(",") if isinstance(raw, str) else raw or [])]
    except (TypeError, ValueError):
        return None
    return (got[0], got[1], got[2], got[3]) if len(got) == 4 and got[2] > 0 and got[3] > 0 else None
