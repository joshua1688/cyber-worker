"""图片库（截下来的图、导入的本机图片）：放在 user_data/captures/<日期>/，按内容哈希起名，同一张只存一次。

每张图旁边一个同名 .json 写出处（provenance）：从哪来（capture 截图 / web 网页原图 / file 本机文件）、在哪截的、
多大、什么时候；截图还可以带一张「在哪截的」原画面（框出截的那块）。show 卡片和图片查看器只认这里的相对路径。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import time
from pathlib import Path

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")
FILE_MAX = 30 << 20  # 导入本机图片最大 30 MB
SOURCES = ("capture", "web", "file", "chat", "mcp")  # chat：用户在聊天软件里发来的；mcp：外部服务（设置 › MCP）回的


class CaptureError(ValueError):
    """这张图存不了 / 找不到：一句说人话。"""


def _size(path: Path) -> tuple[int, int]:
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.size
    except Exception:  # noqa: BLE001 - 认不出大小不影响存
        return (0, 0)


def _put(root: Path, data: bytes, ext: str) -> Path:
    digest = hashlib.sha256(data).hexdigest()[:16]
    for old in root.glob(f"*/{digest}{ext}"):  # 同一张已经存过：用老的
        return old
    day = root / time.strftime("%Y-%m-%d")
    day.mkdir(parents=True, exist_ok=True)
    path = day / f"{digest}{ext}"
    tmp = path.with_suffix(ext + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)
    return path


def _read_meta(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(root: Path, data: bytes, ext: str, source: str, where: str = "", origin: bytes | None = None,
         box: list[float] | None = None, long: bool = False) -> str:
    """存一张图，回相对 root 的路径。origin：截图时的整张画面（「看是在哪截的」用）。
    box：截的那块在它上面的左、上、宽、高（0–1）。long：滚着截、一屏屏拼起来的。"""
    if source not in SOURCES:
        raise ValueError(f"source 只能是 {SOURCES}")
    ext = ext.lower() if ext.lower() in IMAGE_EXT else ".png"
    path = _put(root, data, ext)
    meta_path = path.with_suffix(".json")
    if not meta_path.exists():
        w, h = _size(path)
        meta = {"source": source, "where": where, "w": w, "h": h, "at": time.strftime("%Y-%m-%d %H:%M")}
        if long:
            meta["long"] = True
        if origin:
            meta["from"] = _put(root, origin, ".png").relative_to(root).as_posix()
            if box:
                meta["box"] = [round(float(x), 4) for x in box[:4]]
        meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    elif long:  # 同一张以前存过、出处里没记是长截图：补上
        if (old := _read_meta(meta_path)) and not old.get("long"):
            meta_path.write_text(json.dumps({**old, "long": True}, ensure_ascii=False), encoding="utf-8")
    return path.relative_to(root).as_posix()


def import_file(root: Path, file: str | Path) -> str:
    """把本机的一张图拷进图片库（卡片和查看器只读库里的图），回相对路径。"""
    path = Path(file).expanduser()
    if not path.is_file():
        raise CaptureError(f"找不到这个文件：{path}")
    if path.suffix.lower() not in IMAGE_EXT:
        raise CaptureError(f"{path.name} 不是图片（只认 {'/'.join(IMAGE_EXT)}）")
    if path.stat().st_size > FILE_MAX:
        raise CaptureError(f"{path.name} 太大（超过 {FILE_MAX >> 20} MB）")
    root.mkdir(parents=True, exist_ok=True)
    rel = save(root, path.read_bytes(), path.suffix, "file", where=str(path))
    return rel


def resolve(root: Path, rel: str) -> Path:
    """库里的一张图；跑到外面去的、不是图的、不在了的都抛 CaptureError。"""
    base = root.resolve()
    path = (base / rel).resolve()
    if not path.is_relative_to(base) or path == base or path.suffix.lower() not in IMAGE_EXT or not path.is_file():
        raise CaptureError("这张图不在了，可能已经删掉")
    return path


def meta(root: Path, rel: str) -> dict:
    """一张图的出处（没有就空）。"""
    try:
        return _read_meta(resolve(root, rel).with_suffix(".json"))
    except CaptureError:
        return {}


def downloads_dir() -> Path:
    """用户的「下载」文件夹（macOS / Windows 都是 主目录/Downloads）。"""
    return Path.home() / "Downloads"


def copy_to(path: Path, out: Path, stem: str) -> Path:
    """另存一份到 out（重名加 -2、-3）。"""
    out.mkdir(parents=True, exist_ok=True)
    dest = out / f"{stem}{path.suffix}"
    k = 2
    while dest.exists():
        dest = out / f"{stem}-{k}{path.suffix}"
        k += 1
    shutil.copyfile(path, dest)
    return dest
