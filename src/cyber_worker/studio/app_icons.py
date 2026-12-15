"""应用卡片的图标：内置图标表（只认完整的名字和别名，不猜）和图片整理（裁透明边、透明图标垫白底）。

找图标的先后在 Studio.app_icon：用户换的 → 程序自带 → 这张表 → 都没有就显示文字头像。
"""

from __future__ import annotations

import io
import json
import re
import sys
import unicodedata
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw

ICONS = Path(__file__).parent / "app_icons"
SIZE = 128
SOLID = 0.88  # 不透明的部分超过这个比例算「本身是个方块」（圆角方块约 0.95，圆形约 0.79），不用垫底
PAD = 0.12
MAX_BYTES = 5_000_000

BROWSERS = {"googlechrome", "chrome", "safari", "microsoftedge", "msedge", "edge", "firefox", "arc",
            "brave", "bravebrowser", "opera", "vivaldi", "360se", "360chrome", "qqbrowser", "ucbrowser"}


def this_system() -> str | None:
    """图标表里 os 字段的写法：两个系统同名的自带应用（「计算器」「地图」）按这个挑。"""
    return {"darwin": "mac", "win32": "windows"}.get(sys.platform)


def app_key(name: str) -> str:
    """比较用：全半角、大小写、空格都不算，程序的 .exe / .app 也不算。"""
    key = re.sub(r"\s+", "", unicodedata.normalize("NFKC", name or "")).casefold()
    return re.sub(r"\.(exe|app)$", "", key)


def is_browser(app: str) -> bool:
    """浏览器的图标不是这个应用的图标：小红书开在 Chrome 里，不能显示 Chrome。"""
    return app_key(app) in BROWSERS


@lru_cache(maxsize=1)
def _names() -> dict[str, tuple[dict, ...]]:
    table: dict[str, list[dict]] = {}
    for item in json.loads((ICONS / "catalog.json").read_text(encoding="utf-8")):
        for key in {app_key(n) for n in (item["name"], *item.get("aka", []))}:
            table.setdefault(key, []).append(item)
    out = {}
    for key, items in table.items():
        chosen = [i for i in items if i.get("hand")] or items  # 人工整理的优先，同一层重名就都留着，find 不猜
        out[key] = tuple(chosen)
    return out


def find(names: list[str], system: str | None = None) -> Path | None:
    """第一个对上的名字；没有图标（还在等干净的版本）或几个应用同名，都算没有。
    同名的是两个系统各自的自带应用时，取 system（默认本机）那个。"""
    system = system or this_system()
    table = _names()
    for name in names:
        hits = table.get(app_key(name), ())
        if len(hits) > 1:
            hits = tuple(i for i in hits if i.get("os") in (None, system))
        if len(hits) == 1 and hits[0].get("icon"):
            return ICONS / hits[0]["icon"]
    return None


def tidy(data: bytes) -> bytes:
    """整理成统一的方形 PNG。不是图片抛 ValueError。"""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as e:
        raise ValueError("不是图片") from e
    img = img.convert("RGBA")
    box = img.getchannel("A").point(lambda a: 255 if a > 16 else 0).getbbox()
    if box is None:
        raise ValueError("图片是全透明的")
    img = img.crop(box)  # 程序图标四周常带一圈透明边，不裁掉就显得小
    side = max(img.size)
    square = Image.new("RGBA", (side, side))
    square.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
    square = square.resize((SIZE, SIZE), Image.LANCZOS)
    alpha = square.getchannel("A").point(lambda a: 255 if a > 128 else 0)
    if sum(alpha.histogram()[255:]) / (SIZE * SIZE) < SOLID:
        square = _on_white(square)
    out = io.BytesIO()
    square.save(out, "PNG")
    return out.getvalue()


def _on_white(img: Image.Image) -> Image.Image:
    """形状不规则的透明图标：垫一块白底，不然黑色的图形在深色卡片上看不清。"""
    inner = round(SIZE * (1 - 2 * PAD))
    tile = Image.new("RGBA", (SIZE, SIZE))
    ImageDraw.Draw(tile).rectangle((0, 0, SIZE, SIZE), fill=(255, 255, 255, 255))
    small = img.resize((inner, inner), Image.LANCZOS)
    tile.alpha_composite(small, ((SIZE - inner) // 2, (SIZE - inner) // 2))
    return tile


@lru_cache(maxsize=512)
def _bundled(path: str, mtime: float) -> bytes:
    return tidy(Path(path).read_bytes())


def bundled(path: Path) -> bytes:
    return _bundled(str(path), path.stat().st_mtime)
