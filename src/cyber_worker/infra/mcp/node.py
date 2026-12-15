"""Node.js 运行时：用 npx 启动的 MCP 工具要它。电脑上有就用现成的，没有就第一次用到时自动下载。

从 nodejs.org 下最新的 LTS 官方版本（按 SHASUMS256.txt 校验），解到数据文件夹里自己的位置，不装进系统。
只有 npx / node / npm 这几个命令走这里。
"""
from __future__ import annotations

import json
import platform
import shutil
import sys
import tarfile
import threading
import urllib.request
from pathlib import Path

from cyber_worker.infra import fetch

DIST = "https://nodejs.org/dist/"
COMMANDS = ("npx", "node", "npm")
TIMEOUT = 30
_LOCK = threading.Lock()  # 几个工具同时连：只下一次


def platform_tag() -> tuple[str, str]:
    """(nodejs.org 上的系统-芯片名, 压缩包后缀)。"""
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    if sys.platform == "win32":
        return f"win-{arch}", "zip"
    return f"{'darwin' if sys.platform == 'darwin' else 'linux'}-{arch}", "tar.gz"


def bin_dir(home: Path) -> Path:
    """解好的 Node.js 里命令所在的文件夹（Windows 上就在顶层）。"""
    return home if sys.platform == "win32" else home / "bin"


def installed(root: Path) -> Path | None:
    """已经下好的那份：命令所在的文件夹；没有回 None。"""
    home = root.resolve() / "current"   # 完整路径：npm 装包时换到别的文件夹跑脚本，相对路径找不到 node
    exe = bin_dir(home) / ("node.exe" if sys.platform == "win32" else "node")
    return bin_dir(home) if exe.is_file() else None


def _get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=fetch.UA), timeout=TIMEOUT) as r:
        return r.read()


def latest_lts(get=_get) -> str:
    """最新 LTS 的版本号（如 v24.12.0）。"""
    for row in json.loads(get(DIST + "index.json")):
        if row.get("lts"):
            return str(row["version"])
    raise LookupError("nodejs.org 上没找到 LTS 版本")


def checksum(version: str, name: str, get=_get) -> str:
    for line in get(f"{DIST}{version}/SHASUMS256.txt").decode().splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == name:
            return parts[0]
    raise LookupError(f"官方校验表里没有 {name}")


def _untar(archive: Path, dest: Path) -> None:
    """tar.gz 里一个顶层文件夹，解成 dest（保留可执行权限和符号链接，路径不许跳出去）。"""
    tmp = dest.with_name(dest.name + ".unpacking")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with tarfile.open(archive) as t:
        t.extractall(tmp, filter="data")
    tops = list(tmp.iterdir())
    src = tops[0] if len(tops) == 1 and tops[0].is_dir() else tmp
    shutil.rmtree(dest, ignore_errors=True)
    src.replace(dest)
    shutil.rmtree(tmp, ignore_errors=True)


def ensure(root: Path, get=_get) -> Path:
    """有就回命令所在的文件夹，没有就下最新 LTS 解到 root/current。出错抛 OSError / LookupError。"""
    with _LOCK:
        if got := installed(root):
            return got
        version = latest_lts(get)
        tag, ext = platform_tag()
        name = f"node-{version}-{tag}.{ext}"
        archive = root / "downloads" / name
        fetch.download(f"{DIST}{version}/{name}", archive, sha256=checksum(version, name, get))
        home = root / "current"
        if ext == "zip":
            fetch.unpack(archive, home)
        else:
            _untar(archive, home)
        shutil.rmtree(root / "downloads", ignore_errors=True)
        got = installed(root)
        if got is None:
            raise OSError("Node.js 解压后没找到 node 程序")
        return got
