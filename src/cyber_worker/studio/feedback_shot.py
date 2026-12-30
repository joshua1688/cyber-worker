"""反馈带的截图：只抹要紧的隐私（手机号、证件号、卡号、真名、住址、二维码、证件照和个人照片），别的留着，开发者才看得懂停在哪。

有固定样子的由程序认，其余由本机的视觉模型对着画面挑。模型没查成、抹完还认得出，就整张抹。
"""
from __future__ import annotations

from collections.abc import Callable

import cv2
import numpy as np

from cyber_worker.automation.vision import mosaic, qr
from cyber_worker.engine import privacy, screen_privacy
from cyber_worker.engine.ports.llm import LLM

SMALL = 700  # 比这窄的图放大一倍再给模型看：手机画面上的小图才框得准
GROW = 0.15  # 模型框的常偏一点：四边各放宽这么多
PASSES = 3
Area = tuple[int, int, int, int]


def mask(shot: np.ndarray, read: Callable, llm: LLM | None) -> tuple[np.ndarray, bool]:
    """返回打好码的图、是不是整张抹的。抹不干净抛 mosaic.NotClean。"""
    done = _only_private(shot, read, llm) if llm is not None else None
    return (done, False) if done is not None else (mosaic.redact(shot, read, privacy.is_ui_word), True)


def _only_private(shot: np.ndarray, read: Callable, llm: LLM) -> np.ndarray | None:
    words = _words(shot, read)
    big = cv2.resize(shot, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC) if shot.shape[1] < SMALL else shot
    ok, png = cv2.imencode(".png", big)
    found = screen_privacy.find_private(llm, png.tobytes(), [w.text for w in words]) if ok else None
    if found is None:
        return None
    marked = found.lines | {i for i, w in enumerate(words) if screen_privacy.has_private(w.text)}
    texts = [words[i] for i in sorted(screen_privacy.spread([w.text for w in words], marked)) if i < len(words)]
    areas = [*(_wider(p, shot) for p in found.photos), *qr.find_all(shot)]
    said = {w.text.strip() for w in texts}
    for _ in range(PASSES):
        out = mosaic.hide(shot, texts, areas)
        left = [w for w in mosaic.readable(out, read)
                if screen_privacy.has_private(w.text) or (len(w.text.strip()) > 1 and w.text.strip() in said)]
        if not left:
            return out
        texts = [*texts, *left]
    return None


def _words(shot: np.ndarray, read: Callable) -> list:
    """认出的字；很淡的字拉开明暗再认一遍补上。"""
    out = [*read(shot)]
    for w in mosaic.readable(shot, read):
        cx, cy = w.x + w.w / 2, w.y + w.h / 2
        if not any(o.x <= cx <= o.x + o.w and o.y <= cy <= o.y + o.h for o in out):
            out.append(w)
    return out


def _wider(photo: tuple[float, float, float, float], shot: np.ndarray) -> Area:
    """0–1 的框 → 像素，四边放宽一圈。"""
    h, w = shot.shape[:2]
    x0, y0, x1, y1 = photo
    gx, gy = (x1 - x0) * GROW, (y1 - y0) * GROW
    return (max(0, int((x0 - gx) * w)), max(0, int((y0 - gy) * h)),
            min(w, int(np.ceil((x1 + gx) * w))), min(h, int(np.ceil((y1 + gy) * h))))
