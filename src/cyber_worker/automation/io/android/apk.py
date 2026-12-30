"""读安装包（APK）里写着什么：包名、版本、开发者签名证书。只读文件，不解压、不运行。

签名看 APK Signing Block（v2 / v3）：在 zip 中央目录前面，只要能按位置读就行，远端的包不用整个下载。
"""
from __future__ import annotations

import hashlib
import struct
import zipfile
from collections.abc import Callable
from pathlib import Path

from cyber_worker.engine.app_install import Package

MAGIC = b"APK Sig Block 42"
SCHEMES = (0xF05368C0, 0x7109871A)  # v3、v2
TAIL = 66_000           # zip 结尾记录最远在这么多字节以内
BLOCK_MAX = 32_000_000  # 签名块不会比这大；大的是坏文件
MANIFEST, MANIFEST_MAX = "AndroidManifest.xml", 16_000_000
XML_STRINGS, XML_START = 0x0001, 0x0102  # 二进制 XML 的两种块：字符串表、标签开头
PARTS_MAX = 60          # 一个打包里最多几个安装包


class BadApk(ValueError):
    """不是安装包、坏了。消息给人看。"""


def _prefixed(data: bytes, at: int = 0) -> tuple[bytes, int]:
    size, = struct.unpack_from("<I", data, at)
    if at + 4 + size > len(data):
        raise BadApk("安装包的签名读不懂")
    return data[at + 4:at + 4 + size], at + 4 + size


def signer(read: Callable[[int, int], bytes], size: int) -> str:
    """read(从哪, 几个字节)。返回签名证书的 SHA-256；没有 v2 / v3 签名是空的。"""
    start = max(0, size - TAIL)
    tail = read(start, size - start)
    end = tail.rfind(b"PK\x05\x06")
    if end < 0 or end + 20 > len(tail):
        raise BadApk("这不是安装包，或者没下完整")
    directory, = struct.unpack_from("<I", tail, end + 16)
    if directory < 32:
        return ""
    foot = read(directory - 24, 24)
    if foot[8:] != MAGIC:
        return ""
    length, = struct.unpack_from("<Q", foot)
    if not 24 <= length <= min(BLOCK_MAX, directory - 8):
        raise BadApk("安装包的签名读不懂")
    block, at, found = read(directory - length - 8, length + 8), 8, {}
    try:
        while at < len(block) - 24:
            n, scheme = struct.unpack_from("<QI", block, at)
            if n < 4:
                break
            found[scheme] = block[at + 12:at + 8 + n]
            at += 8 + n
        value = next((found[s] for s in SCHEMES if s in found), None)
        if value is None:
            return ""
        signed, _ = _prefixed(_prefixed(_prefixed(value)[0])[0])
        _, at = _prefixed(signed)  # 摘要，跳过
        cert, _ = _prefixed(_prefixed(signed, at)[0])
    except struct.error:
        raise BadApk("安装包的签名读不懂") from None
    return hashlib.sha256(cert).hexdigest()


def _strings(chunk: bytes) -> list[str]:
    count, _styles, flags, start = struct.unpack_from("<IIII", chunk, 8)
    header, = struct.unpack_from("<H", chunk, 2)
    out = []
    for i in range(count):
        at = start + struct.unpack_from("<I", chunk, header + 4 * i)[0]
        if flags & 0x100:  # UTF-8：先是字符数，再是字节数，各占一或两个字节
            at += 2 if chunk[at] & 0x80 else 1
            n = chunk[at]
            at += 1
            if n & 0x80:
                n = (n & 0x7F) << 8 | chunk[at]
                at += 1
            out.append(chunk[at:at + n].decode("utf-8", "replace"))
        else:
            n, = struct.unpack_from("<H", chunk, at)
            at += 2
            if n & 0x8000:
                n = (n & 0x7FFF) << 16 | struct.unpack_from("<H", chunk, at)[0]
                at += 2
            out.append(chunk[at:at + 2 * n].decode("utf-16-le", "replace"))
    return out


def manifest(data: bytes) -> tuple[str, str, str]:
    """二进制的 AndroidManifest.xml → （包名, 版本, 分包名；基础包没有分包名）。"""
    try:
        at, names = struct.unpack_from("<H", data, 2)[0], []
        while at + 8 <= len(data):
            kind, _, size = struct.unpack_from("<HHI", data, at)
            if size < 8:
                break
            chunk = data[at:at + size]
            if kind == XML_STRINGS:
                names = _strings(chunk)
            elif kind == XML_START:
                first, step, count = struct.unpack_from("<HHH", chunk, 24)
                got = {}
                for i in range(count):
                    _ns, name, raw = struct.unpack_from("<III", chunk, 16 + first + step * i)
                    got[names[name]] = names[raw] if raw != 0xFFFFFFFF else ""
                if package := got.get("package"):
                    return package, got.get("versionName", ""), got.get("split", "")
                break
            at += size
    except (struct.error, IndexError):
        pass
    raise BadApk("读不出这个安装包是什么应用")


def inspect(path: Path) -> Package:
    size = path.stat().st_size
    try:
        package, version, _split = _manifest_of(path)
        with path.open("rb") as f:
            def read(at: int, n: int) -> bytes:
                f.seek(at)
                return f.read(n)
            return Package(package, version, signer(read, size), size)
    except (zipfile.BadZipFile, KeyError, OSError):
        raise BadApk("这不是安装包，或者没下完整") from None


def unbundle(path: Path, folder: Path) -> list[Path]:
    """.apk 就是它自己；.xapk / .apks / .apkm 里面装着好几个（基础包加按机型分的）：取到 folder 里，基础包排第一。"""
    try:
        with zipfile.ZipFile(path) as z:
            if MANIFEST in z.namelist():
                return [path]
            inside = [i for i in z.infolist() if i.filename.lower().endswith(".apk")]
            if not inside or len(inside) > PARTS_MAX:
                raise BadApk("这个文件里没有安装包")
            if any(i.filename.lower().endswith(".obb") for i in z.infolist()):
                raise BadApk("这个应用带着单独的数据包，这里装不了，换一个来源的")
            out = []
            for n, info in enumerate(inside):
                to = folder / f"part{n}.apk"  # 不用包里写的名字：可能带着路径
                with z.open(info) as src, to.open("wb") as dst:
                    while piece := src.read(1 << 20):
                        dst.write(piece)
                out.append(to)
    except (zipfile.BadZipFile, OSError):
        raise BadApk("这不是安装包，或者没下完整") from None
    return sorted(out, key=lambda p: bool(_manifest_of(p)[2]))  # 有 split 名字的是按机型分出来的，基础包没有


def _manifest_of(path: Path) -> tuple[str, str, str]:
    with zipfile.ZipFile(path) as z:
        info = z.getinfo(MANIFEST)
        if info.file_size > MANIFEST_MAX:
            raise BadApk("读不出这个安装包是什么应用")
        return manifest(z.read(info))
