"""移动设备组件（设置 › 功能组件「移动设备」）：用数据线接着的手机 / 平板要的工具，一次装齐。

装的是 scrcpy 官方发布页的包（GitHub Releases，Genymobile/scrcpy）：投屏程序 scrcpy、它的设备端服务
scrcpy-server、adb 都在里面，按这台电脑的系统挑（Mac 按芯片，Windows 64 位），按发布页给的 SHA-256 校验。
装在 user_data/mobile 下；activate 把它放到 PATH 最前面并写明服务端在哪，投屏、触摸通道、推文件、读型号都用这一份。
和功能组件的模型架子（infra/models.Shelf）一个接口：status / start / cancel / remove / used。
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import sys
import threading
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

from cyber_worker.infra import fetch

REPO = "Genymobile/scrcpy"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
MARK = ".kit.json"  # 装好后留的记号：{"version", "sha256"}
SIZE_GUESS = 40_000_000  # 没读到发布页时按这么大报（解开后约 35–40 MB）


class KitUnavailable(RuntimeError):
    """没装好（没网、发布页上没有这台电脑能用的包、校验不对）；原因是给人看的一句话。"""


def asset_name(tag: str, system: str = sys.platform, machine: str = platform.machine()) -> str:
    """这台电脑该下哪个包：scrcpy-macos-aarch64-v5.1.tar.gz、scrcpy-win64-v5.1.zip……"""
    m = machine.lower()
    if system == "darwin":
        return f"scrcpy-macos-{'aarch64' if m in ('arm64', 'aarch64') else 'x86_64'}-{tag}.tar.gz"
    if system.startswith("win"):
        return f"scrcpy-{'winarm64' if m in ('arm64', 'aarch64') else 'win64'}-{tag}.zip"
    return f"scrcpy-linux-x86_64-{tag}.tar.gz"


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={**fetch.UA, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=fetch.TIMEOUT) as r:
        got = json.loads(r.read().decode("utf-8"))
    return got if isinstance(got, dict) else {}


class MobileKit:
    def __init__(self, root: Path, get_json: Callable[[str], dict] = _get_json,
                 download: Callable[..., Path] = fetch.download) -> None:
        self.root = Path(root)  # user_data/mobile
        self._get_json, self._download = get_json, download
        self._lock = threading.Lock()
        self._job: dict | None = None
        self._error = ""

    # ---------- 装好没有、用哪一份 ----------
    def mark(self) -> dict:
        try:
            got = json.loads((self.root / MARK).read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return got if isinstance(got, dict) else {}

    def ready(self) -> bool:
        return bool(self.mark().get("version")) and (self.root / self.exe("scrcpy")).exists()

    @staticmethod
    def exe(name: str) -> str:
        return f"{name}.exe" if sys.platform.startswith("win") else name

    def activate(self) -> bool:
        """装好了就让这一份最先被找到（本进程和它开的子进程）。"""
        if not self.ready():
            return False
        folder = str(self.root)
        parts = os.environ.get("PATH", "").split(os.pathsep)
        if parts[:1] != [folder]:
            os.environ["PATH"] = os.pathsep.join([folder, *[p for p in parts if p != folder]])
        server = self.root / "scrcpy-server"
        if server.exists():
            os.environ["SCRCPY_SERVER_PATH"] = str(server)
        return True

    def _deactivate(self) -> None:
        folder = str(self.root)
        os.environ["PATH"] = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if p != folder)
        if os.environ.get("SCRCPY_SERVER_PATH", "").startswith(folder):
            os.environ.pop("SCRCPY_SERVER_PATH", None)

    # ---------- 下载 ----------
    def _release(self) -> tuple[str, str, str, int]:
        """(版本, 下载地址, sha256, 大小)。"""
        try:
            rel = self._get_json(LATEST)
        except Exception as e:  # 没网、发布页限流：说清楚
            raise KitUnavailable(f"scrcpy 发布页没读到（{e}）：检查网络再试") from e
        tag = str(rel.get("tag_name") or "")
        want = asset_name(tag)
        asset = next((a for a in rel.get("assets") or [] if a.get("name") == want), None)
        digest = str((asset or {}).get("digest") or "")
        if not tag or asset is None or not digest.startswith("sha256:"):
            raise KitUnavailable(f"scrcpy 发布页上没有这台电脑能用的包（{want}）")
        return tag, str(asset["browser_download_url"]), digest.split(":", 1)[1], int(asset.get("size") or 0)

    def _install(self, job: dict) -> None:
        tag, url, sha256, size = self._release()
        job["total"] = size
        archive = self.root.with_name("mobile-downloads") / url.rsplit("/", 1)[-1]

        def tell(got: int) -> None:
            job["got"] = got
        self._download(url, archive, tell, job["stop"].is_set, sha256=sha256)
        fetch.unpack(archive, self.root)
        (self.root / MARK).write_text(json.dumps({"version": tag, "sha256": sha256}), "utf-8")
        shutil.rmtree(archive.parent, ignore_errors=True)
        self.activate()

    def start(self, keys=()) -> None:
        if self.ready():
            return
        with self._lock:
            if self._job:
                return
            job = self._job = {"got": 0, "total": 0, "began": time.monotonic(), "stop": threading.Event()}
            self._error = ""

        def work() -> None:
            try:
                self._install(job)
            except Exception as e:  # noqa: BLE001 —— 原因给页面看
                with self._lock:
                    self._error = "停下了" if job["stop"].is_set() else str(e) or "没装好，再试一次"
            finally:
                with self._lock:
                    self._job = None
        threading.Thread(target=work, daemon=True, name="mobile-kit").start()

    def cancel(self, keys=()) -> None:
        with self._lock:
            if self._job:
                self._job["stop"].set()

    def remove(self, keys=()) -> None:
        self.cancel()
        for _ in range(60):
            with self._lock:
                if not self._job:
                    break
            time.sleep(0.25)
        self._deactivate()
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.rmtree(self.root.with_name("mobile-downloads"), ignore_errors=True)
        with self._lock:
            self._error = ""

    # ---------- 页面看的 ----------
    def used(self) -> int:
        if not self.root.is_dir():
            return 0
        return sum(f.stat().st_size for f in self.root.rglob("*") if f.is_file() and not f.is_symlink())

    def status(self, keys=()) -> dict:
        """和模型架子一样：ok / go（got、total、eta）/ bad（error）/ no。"""
        if self.ready():
            return {"state": "ok", "size": self.used()}
        with self._lock:
            job = dict(self._job) if self._job else None
            error = self._error
        if job:
            got, total = job["got"], job["total"] or SIZE_GUESS
            spent = time.monotonic() - job["began"]
            eta = round(spent / got * (total - got)) if got and spent > 2 else None
            return {"state": "go", "size": total, "got": got, "total": total, "eta": eta}
        if error and error != "停下了":
            return {"state": "bad", "size": SIZE_GUESS, "error": error}
        return {"state": "no", "size": SIZE_GUESS}
