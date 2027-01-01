"""照片按图里写的字找：拍的照片、截图名字多半是编号（IMG_4471），用户记得的是上面写了什么。

只在本机认字，只看最近的几张；认过的记住，同一张不认第二遍。
"""
from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

import cv2
import numpy as np

LOOK = 24        # 最多认最近的几张
SECONDS = 8.0    # 一共最多认这么久：用户在等
LONG_SIDE = 1600  # 长边缩到这么大：手机照片几千像素，认字用不着
_KEPT = 400
_read: dict[tuple[str, float], str] = {}


def _text(ocr: Callable[[np.ndarray], Iterable[Any]], path: Path) -> str:
    key = (str(path), path.stat().st_mtime)
    if key not in _read:
        img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
        if img is None:  # 打不开的格式（HEIC）
            return ""
        if (scale := LONG_SIDE / max(img.shape[:2])) < 1:
            img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        while len(_read) >= _KEPT:
            _read.pop(next(iter(_read)))
        _read[key] = "".join(b.text for b in ocr(img)).replace(" ", "").casefold()
    return _read[key]


def saying(ocr: Callable[[np.ndarray], Iterable[Any]] | None, words: Sequence[str], pictures: Iterable[Path]) -> list[Path]:
    """图上写着这些字的（对上的词多的在前）。"""
    if ocr is None or not words:
        return []
    until, got = time.monotonic() + SECONDS, []
    for p in list(pictures)[:LOOK]:
        if time.monotonic() > until:
            break
        try:
            text = _text(ocr, p)
        except (OSError, cv2.error):
            continue
        if hits := sum(w in text for w in words):
            got.append((hits, p))
    return [p for _, p in sorted(got, key=lambda x: -x[0])]
