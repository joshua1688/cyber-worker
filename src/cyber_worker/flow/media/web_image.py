"""网页上一张图的原图：按图片地址下载（带来源页），认得出是图才算数。

data: 地址直接解码；blob: 等只在网页里有效的地址拿不到，回 None 让调用方退回截图。
"""
from __future__ import annotations

import base64
import io
import urllib.parse
import urllib.request

FETCH_MAX = 30 << 20   # 原图最大 30 MB
TIMEOUT = 15
AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
         "(KHTML, like Gecko) Version/18.0 Safari/605.1.15")
FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif"}


def _check(data: bytes) -> tuple[str, tuple[int, int]] | None:
    """是不是一张认得出的图：(后缀, 宽高)。"""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
        with Image.open(io.BytesIO(data)) as im:
            ext = FORMATS.get(str(im.format))
            return (ext, im.size) if ext else None
    except Exception:  # noqa: BLE001 - 认不出就不是图
        return None


def fetch(url: str, referer: str = "") -> tuple[bytes, str, tuple[int, int]] | None:
    """下载原图：(数据, 后缀, 宽高)；拿不到 / 不是图回 None。"""
    if url.startswith("data:image/"):
        head, _, body = url.partition(",")
        try:
            data = base64.b64decode(body) if ";base64" in head else urllib.parse.unquote_to_bytes(body)
        except ValueError:
            return None
    elif url.startswith(("http://", "https://")):
        headers = {"User-Agent": AGENT, "Accept": "image/avif,image/webp,image/png,image/*;q=0.8,*/*;q=0.5"}
        if referer.startswith(("http://", "https://")):
            headers["Referer"] = referer
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT) as r:
                data = r.read(FETCH_MAX + 1)
        except (OSError, ValueError):
            return None
        if len(data) > FETCH_MAX:
            return None
    else:
        return None
    got = _check(data)
    return (data, got[0], got[1]) if got else None
