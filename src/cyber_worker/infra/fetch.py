"""下载一个文件（多连接、断了接着下、校验）和解压（资源包、Node.js）。

和功能组件的模型同一套下载（automation/media/segmented）：下到 .part，下完按 SHA-1 / SHA-256 校验，对不上就删了重下。
压缩包里是一个顶层文件夹，解压到对应的位置；保留可执行权限和符号链接，先解到旁边的临时文件夹，整个好了才换上去。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import tarfile
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

TIMEOUT = 60
UA = {"User-Agent": "Mozilla/5.0"}


class Stopped(Exception):
    """叫停了：下好的部分留着，下次接着下。"""


def _open(req):
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def download(url: str, dst: Path, progress: Callable[[int], None] = lambda got: None,
             stop: Callable[[], bool] = lambda: False, sha1: str = "", sha256: str = "", md5: str = "") -> Path:
    """下到 dst（已经有、校验也对就不下）。progress(已下字节)。校验对不上抛 OSError。"""
    from cyber_worker.automation.media import segmented
    if dst.is_file() and _checks(dst, sha1, sha256, md5):
        progress(dst.stat().st_size)
        return dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(dst.name + ".part")
    try:
        if not segmented.download(url, part, UA, _open, progress=lambda got, *_: progress(got),
                                  timeout=TIMEOUT, stop=stop):
            _single(url, part, progress, stop)
    except segmented.Unsupported:  # 下到一半服务器不按范围给了：从头整个下
        segmented.forget(part)
        part.unlink(missing_ok=True)
        _single(url, part, progress, stop)
    except segmented.Stopped as e:
        raise Stopped from e
    if not _checks(part, sha1, sha256, md5):
        segmented.forget(part)
        part.unlink(missing_ok=True)
        raise OSError("下载的文件校验不对，可能没下完整：再试一次")
    segmented.forget(part)
    os.replace(part, dst)
    return dst


def _checks(path: Path, sha1: str, sha256: str, md5: str = "") -> bool:
    return ((not sha1 or digest(path, "sha1") == sha1.lower()) and (not sha256 or digest(path, "sha256") == sha256.lower())
            and (not md5 or digest(path, "md5") == md5.lower()))


def _single(url: str, part: Path, progress, stop) -> None:
    """服务器不支持分段：一条连接从头下。"""
    got = 0
    with _open(urllib.request.Request(url, headers=UA)) as r, open(part, "wb") as out:
        while chunk := r.read(1 << 20):
            if stop():
                raise Stopped
            out.write(chunk)
            got += len(chunk)
            progress(got)


def unpack(archive: Path, dest: Path) -> None:
    """把只有一个顶层文件夹的压缩包解成 dest（dest 原来有就整个换掉）。"""
    tmp = dest.with_name(dest.name + ".unpacking")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    if archive.name.endswith((".tar.gz", ".tgz", ".tar")):
        _untar(archive, tmp)
        _swap(tmp, dest)
        return
    with zipfile.ZipFile(archive) as z:
        tops = {n.split("/", 1)[0] for n in z.namelist() if n.strip("/")}
        strip = len(tops) == 1
        for info in z.infolist():
            name = info.filename.split("/", 1)[1] if strip and "/" in info.filename else info.filename
            if not name or name.endswith("/"):
                continue
            target = (tmp / name).resolve()
            if not str(target).startswith(str(tmp.resolve())):  # 压缩包里的路径不许跳出去
                raise OSError(f"压缩包里有不对的路径：{info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                os.symlink(z.read(info).decode("utf-8"), target)
                continue
            with z.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
            if mode & 0o111:
                os.chmod(target, (mode & 0o777) | stat.S_IRUSR | stat.S_IWUSR)
    shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(tmp, dest)


def _untar(archive: Path, tmp: Path) -> None:
    """tar 包（Mac、Linux 版的发布包）：只有一个顶层文件夹时去掉它；路径不许跳出去，链接只许指向包里。"""
    with tarfile.open(archive) as t:
        members = [m for m in t.getmembers() if _bare(m.name)]
        tops = {_bare(m.name).split("/", 1)[0] for m in members}
        strip = len(tops) == 1 and ".." not in tops and any("/" in _bare(m.name) for m in members)
        root = tmp.resolve()
        for m in members:
            name = _bare(m.name)
            name = name.split("/", 1)[1] if strip and "/" in name else ("" if strip else name)
            if not name:
                continue
            target = (tmp / name).resolve()
            if not str(target).startswith(str(root)):
                raise OSError(f"压缩包里有不对的路径：{m.name}")
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif m.issym():
                if not str((target.parent / m.linkname).resolve()).startswith(str(root)):
                    raise OSError(f"压缩包里有指向外面的链接：{m.name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(m.linkname, target)
            elif m.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                src = t.extractfile(m)
                assert src is not None
                with src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
                os.chmod(target, (m.mode & 0o777) | stat.S_IRUSR | stat.S_IWUSR)


def _bare(name: str) -> str:
    """去掉开头的「./」（tar 包常这样写），别的不动（「../」留着，好认出跳出去的路径）。"""
    while name.startswith("./"):
        name = name[2:]
    return name.rstrip("/")


def _swap(tmp: Path, dest: Path) -> None:
    shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(tmp, dest)
