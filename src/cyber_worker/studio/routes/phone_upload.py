"""发给助手的图片和文件（手机上加号选，电脑上拖进来、粘贴、加号选）：图片进图片库，别的存进 user_data/phone_files，
回一句跟在话后面的附注。"""
from __future__ import annotations

import asyncio
import subprocess
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from cyber_worker.automation.media import captures
from cyber_worker.automation.media.video_fetch import safe_name
from cyber_worker.studio.routes.edit import studio

router = APIRouter(prefix="/api/assistant")

FOLDER = "phone_files"
IMAGE_MAX = 40 << 20
FILE_MAX = 4 << 30
CHUNK = 1 << 20
APPLE_IMAGE = (".heic", ".heif")  # iPhone 拍的照片：转成 JPEG，模型和浏览器才看得了


def _to_jpeg(src: Path) -> Path:
    dest = src.with_suffix(".jpg")
    try:
        subprocess.run(["/usr/bin/sips", "-s", "format", "jpeg", str(src), "--out", str(dest)],
                       check=True, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        dest.unlink(missing_ok=True)
        raise HTTPException(415, "这种照片打不开，换成 JPG 或 PNG 再发") from e
    return dest


@router.post("/attach")
async def attach(request: Request, name: str = ""):
    """正文就是文件内容。回 {image: 截图编号} 或 {file: 完整路径}。"""
    clean = safe_name(Path(name).stem) or "文件"
    ext = Path(name).suffix.lower()[:10]
    data = studio(request).user_data
    image = ext in (*captures.IMAGE_EXT, *APPLE_IMAGE)
    limit = IMAGE_MAX if image else FILE_MAX
    folder = data / FOLDER / time.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / f"{uuid.uuid4().hex}.part"
    size = 0
    try:
        with part.open("wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"「{name}」太大了，传不了")
                await asyncio.to_thread(f.write, chunk)
        if not size:
            raise HTTPException(400, f"「{name}」是空的")
        if ext in APPLE_IMAGE:
            jpeg = await asyncio.to_thread(_to_jpeg, part)
            part.unlink()
            part, ext = jpeg, ".jpg"
        if image:
            rel = await asyncio.to_thread(lambda: captures.save(data / "captures", part.read_bytes(), ext, "chat"))
            return {"image": rel}
        dest, k = folder / f"{clean}{ext}", 2
        while dest.exists():
            dest, k = folder / f"{clean}-{k}{ext}", k + 1
        part.replace(dest)
        return {"file": str(dest.resolve())}
    finally:
        part.unlink(missing_ok=True)
