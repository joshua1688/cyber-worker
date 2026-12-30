"""see_image：看图片库里的图（用户发来的图、截下来的图），一张或几张一起交给模型，照问的回答。"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from cyber_worker.automation.agent.registry import Turn, tool
from cyber_worker.automation.media import captures
from cyber_worker.engine import planner

SEEN = "看了图「"
ONE_SIDE, MANY_SIDE = 2048, 1024  # 交给模型的图长边最多多少像素：单张留大一点看得清小字，几张一起看缩小些才快


def fitted(data: bytes, side: int) -> bytes:
    """太大的图缩到长边 side；本来就小的、解不开的原样给。"""
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None or max(img.shape[:2]) <= side:
        return data
    k = side / max(img.shape[:2])
    small = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()


class SeeImageTools:
    """LiveRunner 的一部分：see 由工作室接上（模型看一张图，回答一段话）。"""
    see: Callable[[bytes | Sequence[bytes], str], str] | None = None
    capture_dir: Path | None = None
    _begin: Callable[..., Any]

    def _see_image(self, run, d) -> str:
        rels = [str(x) for x in d.args.get("captures") or ()]
        try:
            paths = [captures.resolve(Path(self.capture_dir or "user_data/captures"), rel) for rel in rels]
        except captures.CaptureError as e:
            return f"see_image 失败：{e}"
        if self.see is None:
            return "see_image 失败：没接上模型，看不了图。照实告诉用户现在看不了图片"
        self._begin(run, "看你发来的图" if len(paths) == 1 else f"一起看你发来的 {len(paths)} 张图", d.think)
        side = ONE_SIDE if len(paths) == 1 else MANY_SIDE
        images = [fitted(p.read_bytes(), side) for p in paths]
        said = self.see(images[0] if len(images) == 1 else images, str(d.args.get("ask") or ""))
        if not said:
            return "see_image 失败：模型没看出来（可能连不上模型，或者这个模型看不了图）。照实告诉用户"
        return f"{SEEN}{'、'.join(rels)}」：\n{planner.as_data(said)}"


@tool("see_image")
def _do_see_image(rt, c: Turn) -> None:
    c.done.append(rt._see_image(c.run, c.d))
