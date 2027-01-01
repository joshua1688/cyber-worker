"""在用数据线接着的手机、平板上找文件，要用时拷一份到电脑。只读，不动手机上的东西。

手机自己走一遍存储（几千个文件一秒左右），聊天软件收的、社交软件存的都在里面。
找到的写成 phone://编号/sdcard/…，读的时候凭它拷过来。
"""
from __future__ import annotations

import hashlib
import re
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from cyber_worker.automation.file_wanted import KINDS, Wanted, received
from cyber_worker.automation.io.android.adb import Adb, AdbError, devices_named, find_adb

SCHEME = "phone://"
ROOT = "/sdcard/"
FIND_SEC = 20.0
PULL_SEC = 600.0
_PATH = re.compile(r"phone://([^/\s]+)(/sdcard/.+)")


@dataclass(frozen=True)
class PhoneFile:
    path: str     # phone://编号/sdcard/…
    device: str   # 哪一台（给用户看的叫法）
    when: float
    size: int


def _glob(word: str) -> str:
    return re.sub(r"([\\*?\[\]])", r"\\\1", word)


def command(want: Wanted) -> str:
    """在手机上跑的那一句：先按名字、来源、种类、时间筛，再报时间和大小。"""
    def any_of(tests: list[str]) -> str:
        return r"\( " + " -o ".join(tests) + r" \)"

    parts = [f"-iname {shlex.quote(f'*{_glob(w)}*')}" for w in want.words]
    if want.either and parts:
        parts = [any_of(parts)]
    parts += [any_of([f"-ipath {shlex.quote(f'*{_glob(x)}*')}" for x in g]) for g in want.places]
    if want.kind:
        parts.append(any_of([f"-iname {shlex.quote('*' + x)}" for x in KINDS[want.kind]]))
    if want.days:
        parts.append(any_of([f"-mtime -{want.days}", f"-ctime -{want.days}"]))
    return (f"find {ROOT} -type f -not -path '*/.*' -not -ipath '*/cache/*' {' '.join(parts)} "
            "-exec stat -c '%Y %s %n' {} + 2>/dev/null")


def parse(text: str, serial: str, device: str) -> list[PhoneFile]:
    out = []
    for line in text.splitlines():
        m = re.fullmatch(r"(\d+) (\d+) (/sdcard/.+)", line.strip("\r"))
        if m:
            out.append(PhoneFile(f"{SCHEME}{serial}{m[3]}", device, float(m[1]), int(m[2])))
    return out


class DeviceFiles:
    def __init__(self, keep: Path) -> None:
        self.keep = keep  # 拷过来的放这里

    def search(self, want: Wanted, allowed: Callable[[str], bool] = lambda _n: True) -> list[PhoneFile]:
        """接着的每一台都找，最近的在前。没接手机是空的。"""
        exe, out = find_adb(), []
        for serial, label in devices_named("") if exe is not None and want else []:
            assert exe is not None
            try:
                text = Adb(exe, serial).shell(command(want), timeout=FIND_SEC, check=False)
            except AdbError:
                continue
            out += [f for f in parse(text, serial, label) if allowed(PurePosixPath(f.path).name)
                    and received(f.path, f.size)]
        return sorted(out, key=lambda f: -f.when)

    def fetch(self, path: str) -> Path:
        """拷一份到电脑，回电脑上的路径。"""
        m = _PATH.fullmatch(path.strip())
        exe = find_adb()
        if m is None or ".." in PurePosixPath(m[2]).parts:
            raise AdbError("手机上的路径不对，照找到的那一行原样写")
        if exe is None or m[1] not in [s for s, _ in devices_named("")]:
            raise AdbError("那台手机没接着：请用户插上数据线再试")
        folder = self.keep / hashlib.sha256(path.encode()).hexdigest()[:10]
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / PurePosixPath(m[2]).name
        Adb(exe, m[1]).run("pull", m[2], str(target), timeout=PULL_SEC)
        return target
