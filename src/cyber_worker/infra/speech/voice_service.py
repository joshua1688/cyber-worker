"""语音播报服务：第一次要念时开一个合成进程（tts_worker.py），闲一阵就关掉，内存还回去。

组件（设置 › 功能组件「语音播报」）= 模型 + 运行它的程序包，都在 user_data/models/voice 下；程序包第一次用时核对、解开。
同时只合成一句：念想法时，等的时候又来了更新的，旧的不念；对话里的一句接一句都念，被打断才不念。
"""
from __future__ import annotations

import base64
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import threading
import zipfile
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path

from cyber_worker.engine.ports.tts import Line, VoiceUnavailable
from cyber_worker.infra.speech.runtime_files import WHEELS

IDLE = 300.0   # 秒：这么久没念就关掉（占一两个 GB 内存）
RATE = 44100    # 边合成边给的采样率
STUCK = 60.0   # 秒：一句这么久还没好就是卡住了
KEY = "voice"
WORKER = Path(__file__).with_name("tts_worker.py")
AGAIN = "语音播报没念出来，再试一次；还不行就到 设置 › 功能组件 里删掉重新下载"


def supported() -> bool:
    """这台电脑跑得动吗：Apple 芯片、macOS 15 起。"""
    if sys.platform != "darwin" or platform.machine() != "arm64":
        return False
    return int(platform.mac_ver()[0].split(".")[0] or 0) >= 15


def unpack(folder: Path) -> Path:
    """程序包核对过再解开；解好的留着下次用。换了版本（清单变了）就重新解。"""
    lib, want = folder / "lib", hashlib.sha256("".join(w[3] for w in WHEELS).encode()).hexdigest()
    mark = lib / ".unpacked"
    if mark.is_file() and mark.read_text("utf-8") == want:
        return lib
    fresh = folder / "lib.new"
    shutil.rmtree(fresh, ignore_errors=True)
    for _, name, _, sha256 in WHEELS:
        wheel = folder / "runtime" / name
        if hashlib.sha256(wheel.read_bytes()).hexdigest() != sha256:
            wheel.unlink()  # 留着也用不了：删掉，功能组件那一行变回「下载」，只补这一个
            raise VoiceUnavailable("语音播报的文件下坏了：到 设置 › 功能组件 里再点一次下载")
        with zipfile.ZipFile(wheel) as z:
            z.extractall(fresh)
    (fresh / ".unpacked").write_text(want, "utf-8")
    shutil.rmtree(lib, ignore_errors=True)
    fresh.rename(lib)
    return lib


class VoiceService:
    def __init__(self, models_root: Path, idle: float = IDLE) -> None:
        self.folder, self.idle = Path(models_root) / KEY, idle
        self._lock = threading.Lock()    # 一次合成一句
        self._count = threading.Lock()
        self._latest = 0
        self._proc: subprocess.Popen[str] | None = None
        self._timer: threading.Timer | None = None

    def available(self) -> bool:
        from cyber_worker.infra import models
        return supported() and models.ready(self.folder.parent, KEY)

    def warm(self) -> None:
        """先把合成进程开好、模型读进来，再空跑一句：第一句不用多等一两秒。"""
        if self.available():
            for _ in self.stream(Line("嗯。", "灵江"), threading.Event()):
                pass

    def _rest(self) -> None:
        """从现在起闲够久就关。"""
        if self._timer is not None:
            self._timer.cancel()
        self._timer = threading.Timer(self.idle, self.close)
        self._timer.daemon = True
        self._timer.start()

    def say(self, lines: list[Line], stop: threading.Event | None = None) -> bytes | None:
        if not self.available():
            raise VoiceUnavailable("语音播报还没下载：到 设置 › 功能组件 里下载")
        mine = 0
        if stop is None:
            with self._count:
                self._latest += 1
                mine = self._latest
        with self._lock:
            if stop.is_set() if stop is not None else mine != self._latest:
                return None
            if self._timer is not None:
                self._timer.cancel()
            try:
                got = self._ask(self._running(), {"lines": [asdict(x) for x in lines]})
            finally:
                self._rest()
        if "wav" not in got:
            raise VoiceUnavailable(AGAIN)
        return base64.b64decode(got["wav"])

    def stream(self, line: Line, stop: threading.Event) -> Iterator[bytes]:
        """边合成边给（对话用）：一小块一小块的 16 位单声道声音，采样率是 RATE。stop 置位就不再往下合成。"""
        if not self.available():
            raise VoiceUnavailable("语音播报还没下载：到 设置 › 功能组件 里下载")
        with self._lock:
            if stop.is_set():
                return
            if self._timer is not None:
                self._timer.cancel()
            told = ended = False
            try:
                proc = self._running()
                got = self._ask(proc, {"line": asdict(line)})
                while "pcm" in got:
                    if stop.is_set():
                        if not told:  # 告诉它别合成了；已经在路上的几块读完丢掉，下一句才对得上
                            told = True
                            self._tell(proc, {"stop": True})
                    else:
                        yield base64.b64decode(got["pcm"])
                    got = self._read(proc)
                ended = bool(got.get("end"))
                if not ended:
                    raise VoiceUnavailable(AGAIN)
            finally:
                if not ended:
                    self._kill()  # 半路不要了、出错了：管道里还有没读的，重开一个最干净
                self._rest()

    def _running(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        lib = unpack(self.folder)
        self._proc = proc = subprocess.Popen(
            [sys.executable, "-I", str(WORKER), str(lib), str(self.folder)], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
        if not self._read(proc).get("ready"):
            self._kill()
            raise VoiceUnavailable(AGAIN)
        return proc

    def _ask(self, proc: subprocess.Popen[str], row: dict) -> dict:
        return self._read(proc) if self._tell(proc, row) else {}

    def _tell(self, proc: subprocess.Popen[str], row: dict) -> bool:
        assert proc.stdin is not None
        try:
            proc.stdin.write(json.dumps(row) + "\n")
            proc.stdin.flush()
        except OSError:
            self._kill()
            return False
        return True

    def _read(self, proc: subprocess.Popen[str]) -> dict:
        """等一行回答；卡住了就把它关掉，读到的是空。"""
        assert proc.stdout is not None
        guard = threading.Timer(STUCK, proc.kill)
        guard.daemon = True
        guard.start()
        try:
            line = proc.stdout.readline()
        finally:
            guard.cancel()
        try:
            return json.loads(line)
        except ValueError:
            self._kill()
            return {}

    def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            proc.kill()
            proc.wait()

    def close(self) -> None:
        with self._lock:
            self._kill()
