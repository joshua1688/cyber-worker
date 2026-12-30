"""资源包（resource packs）：不进代码仓库的大文件（表情包图片），按功能各打一个压缩包，
挂在仓库发布页（GitHub Releases）的一个固定标签下，用到时才下载、校验、解压到 user_data 里该放的地方。

发布页上一份 packs.json 列出每个包：{包名: {version, file, size, sha256}}。装好的包在目标文件夹里留一份
PACK_MARK（版本 + 校验值），版本对得上就不再下。打包、上传见 packaging/resources/build.py。
和功能组件的模型架子（infra/models.Shelf）一个接口：status / start / cancel / remove / used。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from cyber_worker.infra import fetch

log = logging.getLogger(__name__)
REPO = "joshua1688/cyber-worker"
TAG = "resources"  # 发布页上放资源包的标签（标成 prerelease，不会被检查更新当成新版本）
BASE = f"https://github.com/{REPO}/releases/download/{TAG}/"
INDEX = "packs.json"
PACK_MARK = ".pack.json"  # 装好的包在目标文件夹里留的记号：{"version", "sha256"}
INDEX_TTL = 600  # 秒：清单读过一次，这么久里不再读


class PackUnavailable(RuntimeError):
    """包没下下来（没网、发布页上没有、校验不对）；原因是给人看的一句话。"""


@dataclass(frozen=True)
class Pack:
    key: str
    title: str
    dest: str  # 解到 user_data 下哪个文件夹（整个文件夹归这个包）


PACKS = {p.key: p for p in (
    Pack("stickers", "表情包图片", "stickers"),
)}


def _get_json(url: str) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers=fetch.UA), timeout=fetch.TIMEOUT) as r:
        got = json.loads(r.read().decode("utf-8"))
    return got if isinstance(got, dict) else {}


class Packs:
    def __init__(self, root: Path, base: str = BASE, get_json: Callable[[str], dict] = _get_json,
                 download: Callable[..., Path] = fetch.download):
        self.root = Path(root)  # user_data
        self.base = base
        self._get_json, self._download = get_json, download
        self._lock = threading.Lock()
        self._index: tuple[float, dict] | None = None
        self._jobs: dict[str, dict] = {}
        self._errors: dict[str, str] = {}
        self._fetching = False

    # ---------- 清单和记号 ----------
    def folder(self, key: str) -> Path:
        return self.root / PACKS[key].dest

    def mark(self, key: str) -> dict:
        try:
            got = json.loads((self.folder(key) / PACK_MARK).read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return got if isinstance(got, dict) else {}

    def ready(self, key: str) -> bool:
        """装好了（有记号）。不联网：发布页上有新版本也先用这一份，重新下载时才换。"""
        return bool(self.mark(key).get("version"))

    def index(self) -> dict:
        with self._lock:
            if self._index and time.monotonic() - self._index[0] < INDEX_TTL:
                return self._index[1]
        try:
            got = self._get_json(self.base + INDEX)
        except Exception as e:  # 没网、发布页上还没有：说清楚
            raise PackUnavailable(f"资源包清单没读到（{e}）：检查网络再试") from e
        with self._lock:
            self._index = (time.monotonic(), got)
        return got

    def _entry(self, key: str) -> dict:
        got = self.index().get(key)
        if not isinstance(got, dict) or not got.get("file") or not got.get("sha256"):
            raise PackUnavailable(f"发布页上还没有「{PACKS[key].title}」")
        return got

    # ---------- 下载、解压 ----------
    def ensure(self, key: str, progress: Callable[[int, int], None] = lambda got, total: None,
               stop: Callable[[], bool] = lambda: False) -> Path:
        """装好这个包，回它的文件夹（已经装好就直接回）。"""
        if self.ready(key):
            return self.folder(key)
        e = self._entry(key)
        size = int(e.get("size") or 0)  # 压缩包本身多大（下载进度按它算）
        archive = self.root / "resources" / "downloads" / str(e["file"])
        try:
            self._download(self.base + str(e["file"]), archive, lambda got: progress(got, size), stop,
                           sha256=str(e["sha256"]))
        except fetch.Stopped:
            raise
        except Exception as err:
            raise PackUnavailable(f"「{PACKS[key].title}」没下下来：{err}") from err
        dest = self.folder(key)
        fetch.unpack(archive, dest)
        (dest / PACK_MARK).write_text(json.dumps({"version": e.get("version", ""), "sha256": e["sha256"]}), "utf-8")
        archive.unlink(missing_ok=True)
        return dest

    def start(self, keys) -> None:
        lack = [k for k in keys if not self.ready(k)]
        with self._lock:
            lack = [k for k in lack if k not in self._jobs]
            for k in lack:
                self._jobs[k] = {"got": 0, "total": 0, "began": time.monotonic(), "stop": threading.Event()}
                self._errors.pop(k, None)

        def work(key: str) -> None:
            job = self._jobs[key]

            def tell(got: int, total: int) -> None:
                job["got"], job["total"] = got, total
            try:
                self.ensure(key, tell, job["stop"].is_set)
            except Exception as e:  # noqa: BLE001 —— 原因记下，页面来问时说
                with self._lock:
                    self._errors[key] = "停下了" if job["stop"].is_set() else str(e)
            finally:
                with self._lock:
                    self._jobs.pop(key, None)
        for k in lack:
            threading.Thread(target=work, args=(k,), daemon=True, name=f"pack-{k}").start()

    def cancel(self, keys) -> None:
        with self._lock:
            for k in keys:
                if k in self._jobs:
                    self._jobs[k]["stop"].set()

    def remove(self, keys) -> None:
        self.cancel(keys)
        for k in keys:
            shutil.rmtree(self.folder(k), ignore_errors=True)

    def size(self, key: str) -> int:
        """包解开后占多少：装好的按实际，没装的按读过的清单。页面来问时不等网络：清单没读过就在后台读，这次先回 0。"""
        if self.ready(key):
            return sum(f.stat().st_size for f in self.folder(key).rglob("*") if f.is_file())
        with self._lock:
            cached = self._index[1] if self._index else None
            fetching, self._fetching = self._fetching, True
        if cached is None:
            if not fetching:
                threading.Thread(target=self._prefetch, daemon=True, name="pack-index").start()
            return 0
        e = cached.get(key)
        return int(e.get("unpacked") or e.get("size") or 0) if isinstance(e, dict) else 0

    def _prefetch(self) -> None:
        try:
            self.index()
        except PackUnavailable:
            pass
        finally:
            with self._lock:
                self._fetching = False

    def status(self, keys) -> dict:
        """和模型架子一样：ok / go（got、total、eta）/ bad（error）/ no。"""
        keys = list(keys)
        if all(self.ready(k) for k in keys):
            return {"state": "ok", "size": sum(self.size(k) for k in keys)}
        with self._lock:
            jobs = {k: dict(self._jobs[k]) for k in keys if k in self._jobs}
            error = next((self._errors[k] for k in keys if k in self._errors), "")
        size = sum(self.size(k) for k in keys)
        if jobs:
            got = sum(j["got"] for j in jobs.values())
            total = sum(j["total"] for j in jobs.values()) or size or 1
            spent = time.monotonic() - min(j["began"] for j in jobs.values())
            eta = round(spent / got * (total - got)) if got and spent > 2 else None
            return {"state": "go", "size": size, "got": got, "total": total, "eta": eta}
        if error and error != "停下了":
            return {"state": "bad", "size": size, "error": error}
        return {"state": "no", "size": size}

    def used(self) -> int:
        return sum(self.size(k) for k in PACKS if self.ready(k))


BUNDLED_ENV = "CW_BUNDLED"  # 安装包里带着的资源在哪（desktop.swift 启动工作室时给），里面的摆法和 user_data 一样
BUNDLED = ("stickers", "models/bge")  # 表情包图片、按意思挑图的模型
BUNDLED_MARK = "bundled.json"  # 哪几样放过了：用户在设置里删掉的，重启后不再放回来


def install_bundled(user_data: Path, source: str | None = None) -> list[str]:
    """第一次打开安装包里的应用：带着的资源放进 user_data，装好就能用，不用再下。返回这次放了哪几样。"""
    source = source or os.environ.get(BUNDLED_ENV)
    if not source:
        return []
    mark = user_data / BUNDLED_MARK
    try:
        done = list(json.loads(mark.read_text("utf-8")))
    except (OSError, ValueError):
        done = []
    placed = []
    for name in BUNDLED:
        src, dest = Path(source) / name, user_data / name
        if name in done or not src.is_dir():
            continue
        if not dest.exists():
            part = dest.with_name(dest.name + ".part")  # 放到一半被关掉：下次重来，不留半份
            try:
                shutil.rmtree(part, ignore_errors=True)
                shutil.copytree(src, part)
                part.rename(dest)
            except OSError as e:  # 磁盘满了之类：照常启动，用到时再下
                log.warning("bundled %s not placed: %s", name, e)
                shutil.rmtree(part, ignore_errors=True)
                continue
            placed.append(name)
        done.append(name)
    user_data.mkdir(parents=True, exist_ok=True)
    mark.write_text(json.dumps(done), "utf-8")
    return placed


def merge(a: dict, b: dict) -> dict:
    """一个功能要模型和资源包：两边的状态合成一行（都好才算好，有一边在下就是在下）。"""
    size = int(a.get("size") or 0) + int(b.get("size") or 0)
    states = (a.get("state"), b.get("state"))
    if states == ("ok", "ok"):
        return {"state": "ok", "size": size}
    if "go" in states:
        got = (a.get("got", a.get("size", 0) if a.get("state") == "ok" else 0)
               + b.get("got", b.get("size", 0) if b.get("state") == "ok" else 0))
        etas = [x.get("eta") for x in (a, b) if x.get("state") == "go"]
        eta = None if any(e is None for e in etas) else max(int(e or 0) for e in etas)
        return {"state": "go", "size": size, "got": got, "total": size or 1, "eta": eta}
    bad = next((x for x in (a, b) if x.get("state") == "bad"), None)
    if bad:
        return {"state": "bad", "size": size, "error": bad.get("error", "")}
    return {"state": "no", "size": size}
