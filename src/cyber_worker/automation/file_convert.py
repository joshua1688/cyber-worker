"""图片和 PDF 互相转、合并、挑页、改大小：原来的文件不动，另存新的。不管路径能不能碰（见 agent/tools/local_files）。"""
from __future__ import annotations

import io
import re
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from cyber_worker.automation import archives, picture_layout
from cyber_worker.automation.documents import free_name
from cyber_worker.automation.media import sound_file

if TYPE_CHECKING:
    from PIL.Image import Image

PICTURES = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".heic", ".heif")
TARGETS = (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".mp3", ".m4a", ".wav", ".zip")
PAGES_MAX = 200
PDF_SCALE = 150 / 72    # PDF 转图片按 150 dpi：打印、上传都够清楚
QUALITIES = (92, 85, 78, 70, 62, 54, 46, 38, 30)  # 压大小先降质量，从好到差试；低于 30 就糊得不能用了
SHRINK, SMALLEST = 0.85, 200  # 质量降到头还大：没指定宽高的再一点点缩小，最窄到这么多像素


def page_numbers(text: str, total: int) -> list[int]:
    """「3-5,8」→ 第几页（从 0 数）；空的就是全部。超出的、写反的抛 ValueError。"""
    if not text.strip():
        return list(range(total))
    out: list[int] = []
    for part in re.split(r"[,，、\s]+", text.strip()):
        m = re.fullmatch(r"(\d+)(?:[-–~到](\d+))?", part)
        if not m:
            raise ValueError(f"pages 要写成 3-5 或 1,3,8，看不懂「{part}」")
        a, b = int(m[1]), int(m[2] or m[1])
        if not 1 <= a <= b <= total:
            raise ValueError(f"一共 {total} 页，没有「{part}」")
        out += range(a - 1, b)
    return out


def know_heic(path: Path) -> None:
    """苹果手机的照片格式：Pillow 自己不认，用到时才装上。"""
    if path.suffix.lower() in (".heic", ".heif"):
        import pillow_heif
        pillow_heif.register_heif_opener()


def as_jpeg(path: Path) -> bytes:
    return picture_bytes(_picture(path), ".jpg")


def _picture(path: Path) -> Image:
    from PIL import Image, ImageOps
    know_heic(path)
    with Image.open(path) as im:
        im.load()
        return ImageOps.exif_transpose(im)  # 手机照片靠记号转方向：不先转正，存出来是躺着的


def _flat(im: Image) -> Image:
    """透明的地方垫白：JPG 和 PDF 没有透明，不垫会变黑。"""
    from PIL import Image
    if im.mode == "RGB":
        return im
    rgba = im.convert("RGBA")
    out = Image.new("RGB", im.size, "white")
    out.paste(rgba, mask=rgba.getchannel("A"))
    return out


def _sized(im: Image, width: int, height: int) -> Image:
    from PIL import Image
    if not width and not height:
        return im
    w = width or max(1, round(im.width * height / im.height))
    h = height or max(1, round(im.height * width / im.width))
    return im if (w, h) == im.size else im.resize((w, h), Image.Resampling.LANCZOS)


def _saved(im: Image, kind: str, quality: int) -> bytes:
    data = io.BytesIO()
    if kind == ".png":
        im.save(data, "PNG", optimize=True)
    else:
        im.save(data, "WEBP" if kind == ".webp" else "JPEG", quality=quality)
    return data.getvalue()


def picture_bytes(im: Image, kind: str, max_kb: float = 0, fixed: bool = False) -> bytes:
    """存成 kind。max_kb：不超过这么大，先降质量，不行再缩小（fixed：用户定了宽高，不缩）。做不到就给最小的那份。"""
    im = im if kind in (".png", ".webp") else _flat(im)
    steps = (QUALITIES[0],) if kind == ".png" or not max_kb else QUALITIES
    while True:
        for q in steps:
            data = _saved(im, kind, q)
            if not max_kb or len(data) <= max_kb * 1024:
                return data
        if fixed or min(im.size) * SHRINK < SMALLEST:
            return data
        im = _sized(im, round(im.width * SHRINK), 0)


def convert(files: Sequence[Path], target: Path, pages: str = "", width: int = 0, height: int = 0,
            max_kb: float = 0, columns: int = 0, mark: str = "") -> list[Path]:
    """files 按顺序合进 target（.pdf），或者转成 target 那种图片（一张图一个文件，几张就编号）。返回存好的文件。
    columns：几张图拼成一张，一行几张；mark：每张图铺满的水印。视频、录音做成声音文件，什么都能打包成 .zip。"""
    kind = target.suffix.lower()
    if kind == ".zip":
        return [archives.pack(files, target)]
    if kind in sound_file.CODECS:
        return [sound_file.save(f, free_name(target if len(files) == 1 else target.with_name(f"{f.stem}{target.suffix}")))
                for f in files]
    try:
        if kind == ".pdf" and not columns and not mark:
            return [_into_pdf(files, free_name(target), pages, width, height)]
        pictures = _pictures(files, pages)
    except (OSError, RuntimeError) as e:  # Pillow、pypdfium2 打不开时抛这两种
        raise ValueError("有文件打不开：坏了、加了密码，或者不是图片 / PDF") from e
    if columns:
        pictures = [picture_layout.board(pictures, columns)]
    if mark:
        pictures = [picture_layout.watermark(im, mark) for im in pictures]
    if kind == ".pdf":
        target = free_name(target)
        flat = [_flat(_sized(im, width, height)) for im in pictures]
        flat[0].save(target, "PDF", resolution=150, save_all=True, append_images=flat[1:])
        return [target]
    out = []
    for n, im in enumerate(pictures, 1):
        name = free_name(target if len(pictures) == 1 else target.with_name(f"{target.stem}-{n}{target.suffix}"))
        name.write_bytes(picture_bytes(_sized(im, width, height), kind, max_kb, bool(width or height)))
        out.append(name)
    return out


def _pictures(files: Sequence[Path], pages: str) -> list[Image]:
    import pypdfium2
    out: list[Image] = []
    for f in files:
        if f.suffix.lower() != ".pdf":
            out.append(_picture(f))
            continue
        with pypdfium2.PdfDocument(str(f)) as book:
            want = page_numbers(pages, len(book))
            if len(want) > PAGES_MAX:
                raise ValueError(f"一次最多转 {PAGES_MAX} 页，用 pages 分几次")
            out += [book[i].render(scale=PDF_SCALE).to_pil() for i in want]
    return out


def _into_pdf(files: Sequence[Path], target: Path, pages: str, width: int, height: int) -> Path:
    import pypdfium2
    with pypdfium2.PdfDocument.new() as book:
        for f in files:
            source: str | bytes = str(f)
            if f.suffix.lower() != ".pdf":
                data = io.BytesIO()
                _flat(_sized(_picture(f), width, height)).save(data, "PDF", resolution=150)
                source = data.getvalue()
            with pypdfium2.PdfDocument(source) as part:
                book.import_pages(part, page_numbers(pages if len(files) == 1 else "", len(part)))
        book.save(str(target))
    return target
