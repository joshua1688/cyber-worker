"""压缩包（zip）：看里面有什么、读里面的一个文件、解开、打包。不管路径能不能碰（见 agent/tools/local_files）。"""
from __future__ import annotations

import tempfile
import zipfile
import zlib
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from cyber_worker.automation.documents import free_name

KINDS = (".zip",)
FILES_MAX = 5000
OPEN_MAX = 2 * 1024**3   # 解开最多写出这么多字节：防止很小的包解出几百 GB
PLAIN = (".txt", ".csv", ".md", ".json", ".html")
PLAIN_MAX, PLAIN_FILES = 256 * 1024, 30  # 找字时只翻小的文字文件，翻这么多份
JUNK = ("__MACOSX/", ".DS_Store", "Thumbs.db")
UTF8_NAMES = 0x800       # 名字是 UTF-8 的记号；没有它的多半是 Windows 中文系统打的包


def _name(info: zipfile.ZipInfo) -> str:
    if info.flag_bits & UTF8_NAMES:
        return info.filename
    try:
        return info.filename.encode("cp437").decode("gb18030")  # zipfile 按 cp437 解的，换回来
    except (UnicodeEncodeError, UnicodeDecodeError):
        return info.filename


@contextmanager
def _opened(path: Path) -> Iterator[tuple[zipfile.ZipFile, dict[str, zipfile.ZipInfo]]]:
    """打开的包，和里面的文件（名字 → 条目）。名字想跳到包外面去的不认。"""
    try:
        with zipfile.ZipFile(path) as box:
            inside = {}
            for info in box.infolist():
                name = _name(info).replace("\\", "/")
                parts = PurePosixPath(name).parts
                if not info.is_dir() and parts and ".." not in parts and not name.startswith("/") \
                        and not name.startswith(JUNK[0]) and parts[-1] not in JUNK:
                    inside[name] = info
            yield box, inside
    except zipfile.BadZipFile as e:
        raise ValueError(f"「{path.name}」打不开，压缩包可能坏了") from e
    except RuntimeError as e:  # 加了密码
        raise ValueError(f"「{path.name}」加了密码，打不开") from e


def listing(path: Path) -> list[tuple[str, int]]:
    with _opened(path) as (_box, inside):
        return [(n, i.file_size) for n, i in inside.items()]


def says(path: Path, words: Sequence[str]) -> bool:
    """包里的文件名、文字文件的内容里，这几个词是不是都有。打不开的当没有。"""
    left = [w.casefold() for w in words]
    try:
        with _opened(path) as (box, inside):
            names = " ".join(inside).casefold()
            left = [w for w in left if w not in names]
            plain = [i for n, i in inside.items() if n.lower().endswith(PLAIN) and i.file_size <= PLAIN_MAX]
            for info in plain[:PLAIN_FILES] if left else []:
                raw = box.read(info)
                text = (raw.decode("utf-8", "ignore") + raw.decode("gb18030", "ignore")).casefold()
                left = [w for w in left if w not in text]
    except (ValueError, OSError, RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error):
        return False
    return not left


def split(raw: str) -> tuple[Path, str] | None:
    """「…/资料.zip/水电/底数.txt」→ (包, 里面的名字)；不是包里的文件回 None。"""
    parts = Path(raw).expanduser().parts
    for i, part in enumerate(parts[:-1], 1):
        if part.lower().endswith(KINDS) and (box := Path(*parts[:i])).is_file():
            return box, "/".join(parts[i:])
    return None


@contextmanager
def member(path: Path, name: str) -> Iterator[Path]:
    """包里的一个文件，解到临时的地方给人读，读完就删。"""
    with _opened(path) as (box, inside), tempfile.TemporaryDirectory(prefix="unzip-") as room:
        if name not in inside:
            raise ValueError(f"「{path.name}」里没有「{name}」")
        if inside[name].file_size > OPEN_MAX:
            raise ValueError(f"「{name}」太大了")
        out = Path(room) / PurePosixPath(name).name
        out.write_bytes(box.read(inside[name]))
        yield out


def unpack(path: Path, folder: Path) -> tuple[Path, int]:
    """解到 folder 下面一个新文件夹里（包里本来就只有一个文件夹的，不再套一层）。返回（解到哪, 几个文件）。"""
    with _opened(path) as (box, inside):
        if len(inside) > FILES_MAX or sum(i.file_size for i in inside.values()) > OPEN_MAX:
            raise ValueError(f"「{path.name}」里的东西太多、太大，没解开")
        tops = {n.split("/", 1)[0] for n in inside}
        single = next(iter(tops)) if len(tops) == 1 and all("/" in n for n in inside) else ""
        room = free_name(folder / (single or path.stem))
        for name, info in inside.items():
            out = room / (name.split("/", 1)[1] if single else name)
            out.parent.mkdir(parents=True, exist_ok=True)
            with box.open(info) as src, out.open("xb") as f:
                while chunk := src.read(1 << 20):
                    f.write(chunk)
        return room, len(inside)


def pack(files: Sequence[Path], target: Path) -> Path:
    """几个文件、文件夹打成一个包；隐藏的不放。"""
    target = free_name(target)
    with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as box:
        for f in files:
            inner = [p for p in sorted(f.rglob("*")) if p.is_file()] if f.is_dir() else [f]
            for p in inner:
                name = p.relative_to(f.parent)
                if not any(part.startswith(".") for part in name.parts) and p != target:
                    box.write(p, name.as_posix())
    return target
