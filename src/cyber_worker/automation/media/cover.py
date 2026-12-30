"""视频封面（poster frame）：挑一张有画面内容的图，跳过片头的黑屏、淡入和纯色帧。
只用 Pillow，不碰 PyAV：studio 进程里也能用。"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageStat

from cyber_worker.automation.media import library

DARK = 28    # 灰度平均亮度低于它算黑屏 / 还在淡入
FLAT = 14    # 灰度标准差低于它算一片纯色（片头底色、转场白屏）
SAMPLE = (64, 36)


def has_content(image: Image.Image) -> bool:
    """这张图看得出东西：不太暗，也不是一片纯色。"""
    stat = ImageStat.Stat(image.convert("L").resize(SAMPLE))
    return stat.mean[0] >= DARK and stat.stddev[0] >= FLAT


def first_with_content(paths: list[Path]) -> Path | None:
    """按顺序第一张有画面内容的图；都不行就第一张（总比没有封面强）。"""
    for p in paths:
        try:
            with Image.open(p) as im:
                if has_content(im):
                    return p
        except OSError:
            continue
    return next((p for p in paths if p.is_file()), None)


def shot_cover(brief_dir: Path) -> Path | None:
    """拆过分镜的视频：第一个有画面的分镜图（分镜图挑过清晰度，淡入的模糊帧不会被选上）。"""
    try:
        shots = json.loads((brief_dir / library.BRIEF).read_text(encoding="utf-8")).get("shots") or []
    except (OSError, ValueError):
        return None
    images = [brief_dir / library.SHOTS / Path(s.get("frame") or s["image"]).name  # 口播的分镜叠了台词：用没叠的那张
              for s in shots if s.get("image") and not s.get("repeat")]
    return first_with_content([p for p in images if p.is_file()])
