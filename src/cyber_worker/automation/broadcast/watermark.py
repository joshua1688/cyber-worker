"""品牌水印（右上角半透明字标，同视频平台的角标水印样式）：一次渲染成 RGBA，逐帧 alpha 混合。
字体是随程序带的 Nunito（SIL OFL 1.1，fonts/OFL.txt），Mac 和 Windows 画出来一样。"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import numpy as np

TEXT = "Cyber Worker"
OPACITY = 0.5  # 半透明，像嵌在画面里（视频平台角标水印一般 40%–60%）
FONT = Path(__file__).parent / "fonts" / "Nunito.ttf"
WEIGHT = "ExtraBold"
SIZE = 0.037  # 字号 / 画面高
RIGHT, TOP = 0.024, 0.036  # 离右边 / 上边：画面宽 / 高的比例
SHADOW = 0.45  # 阴影浓度（再乘 OPACITY）：亮画面上也看得见字


def _pad(size: int) -> int:
    """字四周留的边：要装得下模糊的阴影，否则阴影被切成一个方框。"""
    return max(4, size)


def _font(size: int):
    from PIL import ImageFont
    try:
        font = ImageFont.truetype(str(FONT), size)
        font.set_variation_by_name(WEIGHT)
        return font
    except (OSError, ValueError):
        return ImageFont.load_default()


@lru_cache(maxsize=8)
def render(frame_height: int) -> np.ndarray:
    """按画面高度渲染水印（RGBA，0–255）：白字 + 柔和的投影。"""
    from PIL import Image, ImageDraw, ImageFilter
    size = max(12, round(frame_height * SIZE))
    font = _font(size)
    pad = _pad(size)
    x0, y0, x1, y1 = font.getbbox(TEXT)
    W, H = x1 - x0 + pad * 2, y1 - y0 + pad * 2
    text = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(text).text((pad - x0, pad - y0), TEXT, font=font, fill=(255, 255, 255, 255))
    alpha = text.getchannel("A")
    # 投影：往下偏一点的窄阴影 + 一圈很淡的大阴影
    near = Image.new("L", (W, H), 0)
    near.paste(alpha.filter(ImageFilter.GaussianBlur(max(1, size / 14))), (0, max(1, size // 20)))
    wide = alpha.filter(ImageFilter.GaussianBlur(max(2, size / 3)))
    shade = np.maximum(np.asarray(near, np.float32) * SHADOW, np.asarray(wide, np.float32) * SHADOW * 0.5)
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shadow.putalpha(Image.fromarray(shade.clip(0, 255).astype(np.uint8)))
    return np.asarray(Image.alpha_composite(shadow, text))


def apply(rgb: np.ndarray, opacity: float = OPACITY) -> np.ndarray:
    """把水印混到画面右上角（返回新数组，原图不改）。"""
    h, w = rgb.shape[:2]
    mark = render(h)
    mh, mw = mark.shape[:2]
    pad = _pad(max(12, round(h * SIZE)))
    x0, y0 = w - mw - round(w * RIGHT) + pad, round(h * TOP) - pad
    # 阴影的留边可能伸出画面：只混画面里的那部分，字的位置不动
    cx0, cy0 = max(0, -x0), max(0, -y0)
    cx1, cy1 = min(mw, w - x0), min(mh, h - y0)
    if cx0 >= cx1 or cy0 >= cy1 or x0 + cx0 < 0:
        return rgb
    mark = mark[cy0:cy1, cx0:cx1]
    x0, y0 = x0 + cx0, y0 + cy0
    mh, mw = mark.shape[:2]
    out = rgb.copy()
    roi = out[y0:y0 + mh, x0:x0 + mw].astype(np.float32)
    a = mark[..., 3:4].astype(np.float32) / 255 * opacity
    roi = roi * (1 - a) + mark[..., :3].astype(np.float32) * a
    out[y0:y0 + mh, x0:x0 + mw] = roi.astype(np.uint8)
    return out


def placement(width: int, height: int) -> tuple[int, int]:
    """水印图（render(height)）左上角贴在画面的哪里：和 apply 一样（直播窗照这个画，和录像一模一样）。"""
    mark = render(height)
    pad = _pad(max(12, round(height * SIZE)))
    return width - mark.shape[1] - round(width * RIGHT) + pad, round(height * TOP) - pad


def png(height: int) -> bytes:
    """水印图（带透明的 PNG）：直播窗用同一张图。"""
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(render(height)).save(buf, "PNG")
    return buf.getvalue()
